import base64
import logging
import multiprocessing as mp
import os
import re
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor, TimeoutError as FutureTimeoutError
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httplib2
from bs4 import BeautifulSoup
from google.auth.exceptions import RefreshError
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import build as build_api_resource
from googleapiclient.errors import HttpError
from langchain_google_community.gmail.utils import get_google_credentials

# "spawn", not the Linux default "fork": each worker starts a clean
# interpreter rather than inheriting the parent's memory, which matters
# here because the whole point of the worker is to isolate Gmail API calls
# from a native-level crash (see _execute_gmail_call).
_MP_CONTEXT = mp.get_context("spawn")

logger = logging.getLogger(__name__)

# gmail.modify (not .readonly) is required so the agent can label emails it
# has already looked at -- that label is what lets future runs exclude them
# from search results server-side instead of re-fetching and re-analyzing
# the same inbox history every run. Changing this scope invalidates any
# cached token.json from before this change; delete it and re-run to
# re-consent.
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]

# Flat (no "/") so it can be dropped straight into a Gmail search query as
# `-label:<name>` without worrying about how nested labels get rendered
# there.
PROCESSED_LABEL_NAME = "JobSearcher-Processed"

# The fixed query list for the Email Job Ingest Agent's deterministic,
# exhaustive inbox scan (see iter_job_posting_batches). Seeded from the queries
# an earlier agentic run actually used -- which turned out to be exactly
# the three examples given in that agent's old prompt, verbatim, not
# anything the model chose itself. from:linkedin.com is doing almost all
# the real work: an audit of real inbox data found LinkedIn alert/digest
# emails use wildly inconsistent subject lines (e.g. "Lead Solution
# Architect at OpenText" vs "You may be a fit for Haystack's Director of
# AI Engineering role"), so a subject-keyword query structurally can't
# catch all of them -- only filtering by sender does. The other two are
# a best-effort net for non-LinkedIn senders that don't share that sender
# domain; multi-word phrases are quoted because Gmail's search parses an
# unquoted phrase inside subject:(...) as separately ANDed words, not a
# phrase.
#
# in:inbox matters a lot here and is not optional: Gmail search defaults
# to All Mail, not just the inbox. On this account from:linkedin.com alone
# matches ~11,000 messages (the user's entire LinkedIn mail history, most
# long since archived) and the generic recruiter/hiring query matches
# ~6,400 -- both collapse to single digits with in:inbox. Fetching the
# unrestricted set is what blew Gmail's per-minute quota the first time
# this ran with real pagination; it was also never what we wanted; a
# genuinely new job alert shows up in the inbox, not in a years-old
# archived thread. iter_job_posting_batches appends in:inbox to every query
# itself (not left to the query text), since these three are no longer
# the only queries it ever runs -- user-/agent-supplied keywords from the
# Add Jobs page go through the same function with no guarantee they
# think to scope themselves.
DEFAULT_SEARCH_QUERIES = [
    "from:linkedin.com",
    'subject:(job alert OR "jobs for you" OR "new jobs" OR "job recommendations" OR "job recommendation")',
    "(hiring OR vacancy OR opportunity OR recruiter)",
]

# Deterministic "is this actually a job posting link, not nav/social/
# unsubscribe" check, replacing an LLM's judgment call for the Email Job
# Ingest Agent's exhaustive scan. Only the LinkedIn pattern is validated
# against real data -- every hit across the spreadsheet audit and every
# live test run so far has been exactly this shape. The rest are an
# untested, best-effort extension for other job boards; if a real source
# turns out not to match any of these, hits from it will silently be
# zero, not wrong, until a pattern is added for it.
_JOB_LINK_PATH_PATTERNS = [
    re.compile(r"/jobs?/view/\d+", re.I),  # LinkedIn -- confirmed against real data
    re.compile(r"/viewjob", re.I),  # Indeed-style -- untested
    re.compile(r"/vacanc(y|ies)\b", re.I),  # generic UK job-board phrasing -- untested
]


def is_job_posting_link(url: str) -> bool:
    path = urlsplit(url).path
    return any(pattern.search(path) for pattern in _JOB_LINK_PATH_PATTERNS)


_MAX_LINKS_PER_EMAIL = 60
# WSL2's virtual NIC has a known issue corrupting long-lived HTTPS
# connections under exactly this tool's access pattern (many sequential
# Gmail API calls) -- observed as everything from a catchable
# ssl.SSLError: RECORD_LAYER_FAILURE up to native heap corruption
# (malloc/free assertions, segfaults) deep in OpenSSL/httplib2 that no
# amount of Python-level try/except can catch, because it kills the whole
# process outright. That's why every Gmail API call runs in a throwaway
# worker process (see _execute_gmail_call / _call below) rather than
# in-process: a crash there only takes down that worker, which _call
# detects as a BrokenProcessPool and retries on a fresh one. A per-request
# socket timeout is set for the same underlying flakiness: a connection
# that stalls instead of erroring would otherwise hang the retry loop
# indefinitely rather than triggering a retry.
_REQUEST_TIMEOUT_SECONDS = 30
_RETRY_ATTEMPTS = 3
_RETRY_BACKOFF_SECONDS = 1.5

# Gmail enforces a per-user quota over a rolling ~60s-ish window (observed
# as HttpError 403 "Quota exceeded for quota metric 'Total Query Cost' and
# limit 'Units per minute per user'"). iter_job_posting_batches' exhaustive
# pagination can surface a large historical backlog (every never-labeled
# email the fixed queries ever matched, not just the last 15), so this is
# a real, expected condition on an inbox with a long tail, not a bug to
# just paper over with the same short backoff used for a crashed worker:
# a handful of seconds doesn't come close to letting a per-minute window
# clear. Retrying this specific error gets its own longer backoff and its
# own retry budget (separate from attempts/_RETRY_ATTEMPTS, which is for
# worker crashes) so waiting out the quota window doesn't eat into that.
_RATE_LIMIT_BACKOFF_SECONDS = 65
_RATE_LIMIT_MAX_RETRIES = 5
# A small pause after every call, success or failure, to self-throttle
# call rate proactively rather than only reacting after the quota's
# already blown for the window.
_CALL_PACING_SECONDS = 0.25


def _is_rate_limit_error(exc: Exception) -> bool:
    if not isinstance(exc, HttpError):
        return False
    status = getattr(exc.resp, "status", None)
    return status in (403, 429) and "rateLimitExceeded" in str(exc)


def _build_gmail_resource(credentials):
    authorized_http = AuthorizedHttp(credentials, http=httplib2.Http(timeout=_REQUEST_TIMEOUT_SECONDS))
    return build_api_resource("gmail", "v1", http=authorized_http, cache_discovery=False)


def _credentials_to_info(credentials) -> dict:
    """Plain, picklable snapshot of an OAuth Credentials object for handing to a worker process."""
    return {
        "token": credentials.token,
        "refresh_token": credentials.refresh_token,
        "token_uri": credentials.token_uri,
        "client_id": credentials.client_id,
        "client_secret": credentials.client_secret,
        "scopes": credentials.scopes,
    }


def _execute_gmail_call(creds_info: dict, method_path: list[str], kwargs: dict):
    """Run one Gmail API call in this (throwaway) worker process.

    This is a module-level function, not a closure, because it must be
    picklable to hand to a spawned worker process. It exists to isolate
    the agent process from a native crash (segfault / heap corruption)
    that this environment's flaky WSL2 virtual NIC has been observed to
    trigger deep in OpenSSL/httplib2 on an intermittent SSL failure: such
    a crash here only kills this worker process. The parent sees a normal,
    catchable BrokenProcessPool and retries on a fresh worker, instead of
    the whole agent run dying with it. method_path is a chain of Gmail API
    Resource accessors (e.g. ["users", "messages", "list"]) where every
    step but the last is called with no arguments and the last is called
    with kwargs, then .execute()'d.
    """
    from google.oauth2.credentials import Credentials

    credentials = Credentials(
        token=creds_info["token"],
        refresh_token=creds_info["refresh_token"],
        token_uri=creds_info["token_uri"],
        client_id=creds_info["client_id"],
        client_secret=creds_info["client_secret"],
        scopes=creds_info["scopes"],
    )
    gmail = _build_gmail_resource(credentials)
    target = gmail
    for name in method_path[:-1]:
        target = getattr(target, name)()
    return getattr(target, method_path[-1])(**kwargs).execute()


def _decode_part(data: str) -> str:
    return base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", errors="replace")


def _find_body(payload: dict) -> tuple[str, str]:
    """Return (mime_type, decoded_text), preferring text/html over text/plain.

    HTML is preferred because the links we actually care about (e.g. a job
    posting URL in a LinkedIn alert) live in <a href> attributes, which a
    plain-text/visible-text extraction throws away.
    """
    candidates: dict[str, str] = {}

    def walk(part: dict) -> None:
        mime_type = part.get("mimeType", "")
        body = part.get("body", {})
        if mime_type in ("text/html", "text/plain") and body.get("data"):
            candidates.setdefault(mime_type, _decode_part(body["data"]))
        for sub_part in part.get("parts", []) or []:
            walk(sub_part)

    walk(payload)
    if "text/html" in candidates:
        return "text/html", candidates["text/html"]
    if "text/plain" in candidates:
        return "text/plain", candidates["text/plain"]
    return "", ""


def _extract_links(html: str, limit: int = _MAX_LINKS_PER_EMAIL) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    links = []
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href.startswith("http") or href in seen:
            continue
        text = anchor.get_text(" ", strip=True)
        if not text:
            continue
        seen.add(href)
        links.append({"text": text[:200], "url": href})
        if len(links) >= limit:
            break
    return links


def build_gmail_credentials():
    token_file = os.getenv("GMAIL_TOKEN_PATH", "token.json")
    try:
        return get_google_credentials(
            scopes=GMAIL_SCOPES,
            token_file=token_file,
            client_secrets_file=os.getenv("GMAIL_CREDENTIALS_PATH", "credentials.json"),
        )
    except RefreshError as exc:
        # get_google_credentials only calls creds.refresh(), never the
        # interactive re-consent flow, once a token_file already exists --
        # so a revoked/expired refresh token (e.g. a Google Cloud OAuth
        # client still in "Testing" status, where grants expire after 7
        # days) surfaces as this raw, unattributed Google error instead of
        # pointing at the file or explaining the fix. Name both here so it
        # doesn't have to be re-diagnosed next time.
        raise RuntimeError(
            f"Gmail authorization in {token_file!r} has expired or been revoked "
            f"({exc}). Run `python scripts/gmail_reauth.py` on your host machine "
            "(not in Docker -- it needs to open a browser) to re-consent and "
            "regenerate it."
        ) from exc


def build_gmail_client() -> "_GmailClient":
    """The one resilient client a caller needs for both iter_job_posting_batches
    and client.mark_processed -- built once so a caller that persists each
    batch as it arrives can label it processed in Gmail right away too."""
    return _GmailClient(_credentials_to_info(build_gmail_credentials()))


class _GmailClient:
    """Resilient Gmail API access shared by both the agent-callable tool and the deterministic search.

    Every call runs in a throwaway worker process (see _execute_gmail_call)
    and is retried on a fresh one if the worker dies or returns something
    malformed -- see _call's docstring for why.
    """

    def __init__(self, creds_info: dict):
        self._creds_info = creds_info
        self._executor = self._new_executor()
        self._label_id: str | None = None

    @staticmethod
    def _new_executor() -> ProcessPoolExecutor:
        return ProcessPoolExecutor(max_workers=1, mp_context=_MP_CONTEXT)

    def call(self, method_path: list[str], kwargs: dict, attempts: int = _RETRY_ATTEMPTS, validate=None):
        """Run one Gmail API call in the worker process, retrying on a fresh one if needed.

        If given, validate(result) must return a truthy value for the
        result to be accepted. This environment's flaky connection has
        been observed to occasionally return a truncated-but-parseable
        response without raising -- e.g. a message body missing "id" --
        so a non-exception result can't always be trusted as-is; treating
        a failed validation the same as a raised exception gives it a real
        retry instead of letting bad data through.
        """
        last_exc: Exception | None = None
        rate_limit_retries = 0
        attempt = 1
        while attempt <= attempts:
            try:
                future = self._executor.submit(_execute_gmail_call, self._creds_info, method_path, kwargs)
                result = future.result(timeout=_REQUEST_TIMEOUT_SECONDS + 10)
                if validate is not None and not validate(result):
                    raise ValueError(f"Malformed Gmail API response: {result!r}")
                time.sleep(_CALL_PACING_SECONDS)
                return result
            except Exception as exc:
                last_exc = exc
                time.sleep(_CALL_PACING_SECONDS)
                if _is_rate_limit_error(exc) and rate_limit_retries < _RATE_LIMIT_MAX_RETRIES:
                    # A per-minute quota window, not a crashed worker or a
                    # one-off glitch -- doesn't consume `attempt`'s budget,
                    # and needs a backoff long enough to actually clear.
                    rate_limit_retries += 1
                    logger.warning(
                        "Gmail rate limit hit (retry %d/%d); backing off %ds",
                        rate_limit_retries,
                        _RATE_LIMIT_MAX_RETRIES,
                        _RATE_LIMIT_BACKOFF_SECONDS,
                    )
                    time.sleep(_RATE_LIMIT_BACKOFF_SECONDS)
                    continue
                logger.warning("Gmail API call failed (attempt %d/%d): %s", attempt, attempts, exc)
                if isinstance(exc, (BrokenProcessPool, FutureTimeoutError)):
                    # The worker died (or is stuck) mid-call -- discard it
                    # and start the next attempt on a clean one rather than
                    # reusing a pool that's broken or a worker that may
                    # still be wedged.
                    try:
                        self._executor.shutdown(wait=False, cancel_futures=True)
                    except Exception:
                        pass
                    self._executor = self._new_executor()
                attempt += 1
                if attempt <= attempts:
                    time.sleep(_RETRY_BACKOFF_SECONDS * attempt)
        raise last_exc

    def get_label_id(self) -> str:
        if self._label_id is not None:
            return self._label_id
        existing = self.call(["users", "labels", "list"], {"userId": "me"})
        for label in existing.get("labels", []):
            if label["name"] == PROCESSED_LABEL_NAME:
                self._label_id = label["id"]
                return self._label_id
        created = self.call(
            ["users", "labels", "create"],
            {
                "userId": "me",
                "body": {
                    "name": PROCESSED_LABEL_NAME,
                    "labelListVisibility": "labelShow",
                    "messageListVisibility": "show",
                },
            },
            validate=lambda result: "id" in result,
        )
        self._label_id = created["id"]
        return self._label_id

    def list_message_ids_page(self, query: str, max_results: int, page_token: str | None = None) -> dict:
        kwargs = {"userId": "me", "q": query, "maxResults": max_results}
        if page_token:
            kwargs["pageToken"] = page_token
        return self.call(["users", "messages", "list"], kwargs)

    def list_all_message_ids(self, query: str, page_limit: int = 20) -> list[str]:
        """Follow nextPageToken to exhaustion (up to page_limit*500 messages), not just the first page."""
        ids: list[str] = []
        page_token = None
        for _ in range(page_limit):
            response = self.list_message_ids_page(query, max_results=500, page_token=page_token)
            ids.extend(message["id"] for message in response.get("messages", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                break
        else:
            logger.warning(
                "Hit the %d-page safety cap (500/page) for query %r -- there may be more unfetched results",
                page_limit,
                query,
            )
        return ids

    def get_full_message(self, message_id: str) -> dict:
        return self.call(
            ["users", "messages", "get"],
            {"userId": "me", "id": message_id, "format": "full"},
            validate=lambda result: "id" in result and "payload" in result,
        )

    def mark_processed(self, message_ids: Iterable[str]) -> None:
        """Apply the processed label to every given message id, so future searches exclude them."""
        ids = list(dict.fromkeys(mid for mid in message_ids if mid))
        if not ids:
            return
        label_id = self.get_label_id()
        batch_size = 1000  # Gmail API's batchModify limit
        for i in range(0, len(ids), batch_size):
            chunk = ids[i : i + batch_size]
            self.call(
                ["users", "messages", "batchModify"],
                {"userId": "me", "body": {"ids": chunk, "addLabelIds": [label_id]}},
            )


@dataclass
class GmailQueryBatch:
    # One entry per genuine job posting link found (is_job_posting_link) in
    # messages matched by this one query, not one per email -- a digest
    # email with several real job links contributes several entries. Each
    # has message_id, subject, sender, date, snippet, link_text, link_url.
    query_index: int
    total_queries: int
    query: str
    candidates: list[dict]
    seen_message_ids: set[str] = field(default_factory=set)


def iter_job_posting_batches(
    client: "_GmailClient",
    queries: list[str] = DEFAULT_SEARCH_QUERIES,
    already_processed_ids: set[str] | None = None,
    page_limit: int = 20,
    force_reprocess: bool = False,
    on_progress: Callable[[str], None] | None = None,
) -> Iterable[GmailQueryBatch]:
    """Deterministically scan the whole inbox for genuine job posting links,
    yielding one batch per query as soon as it's done rather than
    collecting every query's results before returning anything.

    This lets a caller (see agents/email_job_agent.py) persist each query's
    hits -- and update agent_runs.progress -- right away: a crash or
    exhausted retry partway through only loses the in-flight query's batch,
    not every earlier query's results too. The caller owns `client` (built
    via build_gmail_credentials + _GmailClient) so it can call
    client.mark_processed itself once a batch is safely committed.

    The Email Job Ingest Agent's dedicated full-inbox scan: a fixed query
    list run to exhaustion (every page, not just the first), with links
    classified by is_job_posting_link rather than an LLM's judgment --
    predictable, auditable coverage instead of a model deciding what and
    how much to search each run.

    force_reprocess, for one-off use only, re-fetches and re-classifies
    every message this pipeline has ever labeled as processed, ignoring
    already_processed_ids too -- e.g. to re-validate messages an earlier,
    less reliable version of this pipeline already labeled. It queries by
    the processed label itself (`label:<PROCESSED_LABEL_NAME>`) rather than
    re-running `queries` scoped to in:inbox (see below): most labeled mail
    gets archived out of the inbox long before a reprocess run -- re-running
    the normal, inbox-scoped queries here would silently skip all of it.
    Not for routine runs: it defeats the dedup this module exists to
    provide, re-doing (and re-billing the LLM extraction step for) work
    already done.

    Every query in `queries` is run scoped to in:inbox regardless of its own
    text -- see the comment on DEFAULT_SEARCH_QUERIES for why that matters.
    This applies even to keywords typed by a user or generated by the
    Candidate Analysis Agent (via the Add Jobs page), since neither is
    guaranteed to think to scope itself and the consequence of not scoping
    is a full-mailbox scan, not just a worse result.
    """
    skip_ids = set() if force_reprocess else (already_processed_ids or set())

    if force_reprocess:
        search_queries = [f"label:{PROCESSED_LABEL_NAME}"]
    else:
        search_queries = [f"{query} in:inbox -label:{PROCESSED_LABEL_NAME}" for query in queries]

    total = len(search_queries)
    # A message matched by more than one of this run's queries is only
    # fetched/classified once -- but still belongs to whichever query's
    # batch found it first, since batches are what gets committed.
    seen_across_queries: set[str] = set()

    for q_index, full_query in enumerate(search_queries, start=1):
        if on_progress:
            on_progress(f"Searching Gmail (search {q_index} of {total})...")

        message_ids = [
            mid
            for mid in client.list_all_message_ids(full_query, page_limit=page_limit)
            if mid not in seen_across_queries
        ]
        seen_across_queries.update(message_ids)

        seen_message_ids: set[str] = set()
        candidates: list[dict] = []
        total_ids = len(message_ids)
        for i, message_id in enumerate(message_ids, start=1):
            if message_id in skip_ids:
                # Already processed (jobs persisted) in an earlier run, but
                # the query's own -label: exclusion didn't catch it -- the
                # Gmail label never got applied that time (e.g. the backend
                # process was killed/reloaded between record_processed_emails'
                # commit and mark_processed succeeding). Still mark it seen
                # so mark_processed retries just the label below -- no need
                # to re-fetch or re-extract, that part already succeeded.
                seen_message_ids.add(message_id)
                continue
            if on_progress and total_ids and (i == 1 or i % 5 == 0 or i == total_ids):
                on_progress(f"Search {q_index} of {total}: fetched {i} of {total_ids} email(s)...")
            try:
                full = client.get_full_message(message_id)
            except Exception as exc:
                logger.warning("Giving up on message %s after retries: %s", message_id, exc)
                continue
            seen_message_ids.add(message_id)
            headers = {h["name"].lower(): h["value"] for h in full.get("payload", {}).get("headers", [])}
            mime_type, body = _find_body(full.get("payload", {}))
            links = _extract_links(body) if mime_type == "text/html" else []
            for link in links:
                if not is_job_posting_link(link["url"]):
                    continue
                candidates.append(
                    {
                        "message_id": message_id,
                        "subject": headers.get("subject", ""),
                        "sender": headers.get("from", ""),
                        "date": headers.get("date", ""),
                        "snippet": full.get("snippet", ""),
                        "link_text": link["text"],
                        "link_url": link["url"],
                    }
                )

        yield GmailQueryBatch(
            query_index=q_index,
            total_queries=total,
            query=full_query,
            candidates=candidates,
            seen_message_ids=seen_message_ids,
        )
