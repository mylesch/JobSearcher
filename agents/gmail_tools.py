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
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import build as build_api_resource
from googleapiclient.errors import HttpError
from langchain_core.tools import tool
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
# exhaustive inbox scan (see search_job_postings). Seeded from the queries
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
# archived thread.
DEFAULT_SEARCH_QUERIES = [
    "from:linkedin.com in:inbox",
    'subject:(job alert OR "jobs for you" OR "new jobs" OR "job recommendations" OR "job recommendation") in:inbox',
    "(hiring OR vacancy OR opportunity OR recruiter) in:inbox",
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
# limit 'Units per minute per user'"). search_job_postings' exhaustive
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
    return get_google_credentials(
        scopes=GMAIL_SCOPES,
        token_file=os.getenv("GMAIL_TOKEN_PATH", "token.json"),
        client_secrets_file=os.getenv("GMAIL_CREDENTIALS_PATH", "credentials.json"),
    )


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
class GmailJobTools:
    tools: list
    # Every message id the search tool actually fetched this run, hit or
    # not -- the caller persists these (DB + Gmail label) so future runs
    # don't re-fetch/re-analyze the same emails. Mutated in place by the
    # tool as it runs, so read it only after the agent has finished.
    seen_message_ids: set[str] = field(default_factory=set)
    mark_processed: Callable[[Iterable[str]], None] = lambda message_ids: None


def build_gmail_job_tools(already_processed_ids: set[str] | None = None) -> GmailJobTools:
    """LLM-callable Gmail search tool for ad hoc, judgment-based use (e.g. the Research Agent).

    Built instead of using langchain_google_community's GmailSearch/
    GmailGetMessage tools because those only read the text/plain part of a
    message and strip all HTML (including href attributes) from whatever
    they do read -- which silently loses every link in HTML-only marketing
    emails (e.g. LinkedIn Job Alerts), the exact emails this is for.

    For the Email Job Ingest Agent's exhaustive, repeatable full-inbox
    scan, use search_job_postings instead -- it runs a fixed query list to
    exhaustion and classifies links deterministically rather than leaving
    query choice and "is this a job link" to an LLM's judgment each run.

    already_processed_ids, if given, is a set of Gmail message ids to skip
    even if they come back from a search (defence in depth alongside the
    label-based exclusion baked into every query below -- covers messages
    seen before the label existed, or a label that failed to apply).
    """
    client = _GmailClient(_credentials_to_info(build_gmail_credentials()))
    seen_message_ids: set[str] = set()
    skip_ids = already_processed_ids or set()

    @tool
    def search_job_emails(query: str, max_results: int = 15) -> list[dict]:
        """Search Gmail and return matching emails with their metadata and every hyperlink found in the email body.

        The input must be a valid Gmail search query (e.g. 'from:linkedin.com subject:"job alert"').
        Each result has: id, threadId, subject, sender, date, snippet, and
        links (a list of {text, url} pairs taken from the email's HTML body).
        Use the links to find actual job posting URLs -- they are not
        visible in the snippet or subject alone. Emails already processed
        in a previous run are excluded automatically; you don't need to
        filter for that yourself. Only returns the first page of results.
        """
        full_query = f"{query} -label:{PROCESSED_LABEL_NAME}"
        response = client.list_message_ids_page(full_query, max_results=max_results)
        results = []
        for message in response.get("messages", []):
            message_id = message["id"]
            if message_id in skip_ids:
                continue
            try:
                full = client.get_full_message(message_id)
            except Exception as exc:
                logger.warning("Giving up on message %s after retries: %s", message_id, exc)
                continue
            seen_message_ids.add(message_id)
            headers = {
                h["name"].lower(): h["value"]
                for h in full.get("payload", {}).get("headers", [])
            }
            mime_type, body = _find_body(full.get("payload", {}))
            links = _extract_links(body) if mime_type == "text/html" else []
            results.append(
                {
                    "id": full["id"],
                    "threadId": full.get("threadId"),
                    "subject": headers.get("subject", ""),
                    "sender": headers.get("from", ""),
                    "date": headers.get("date", ""),
                    "snippet": full.get("snippet", ""),
                    "links": links,
                }
            )
        return results

    return GmailJobTools(tools=[search_job_emails], seen_message_ids=seen_message_ids, mark_processed=client.mark_processed)


@dataclass
class GmailSearchResult:
    # One entry per genuine job posting link found (is_job_posting_link),
    # not one per email -- a digest email with several real job links
    # contributes several entries. Each has message_id, subject, sender,
    # date, snippet, link_text, link_url.
    candidates: list[dict]
    seen_message_ids: set[str] = field(default_factory=set)
    mark_processed: Callable[[Iterable[str]], None] = lambda message_ids: None


def search_job_postings(
    queries: list[str] = DEFAULT_SEARCH_QUERIES,
    already_processed_ids: set[str] | None = None,
    page_limit: int = 20,
    force_reprocess: bool = False,
) -> GmailSearchResult:
    """Deterministically scan the whole inbox for genuine job posting links.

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
    re-running `queries`: those are deliberately `in:inbox`-scoped (see
    DEFAULT_SEARCH_QUERIES), and most labeled mail gets archived out of the
    inbox long before a reprocess run -- re-running the normal queries here
    would silently skip all of it. Not for routine runs: it defeats the
    dedup this module exists to provide, re-doing (and re-billing the LLM
    extraction step for) work already done.
    """
    client = _GmailClient(_credentials_to_info(build_gmail_credentials()))
    skip_ids = set() if force_reprocess else (already_processed_ids or set())

    if force_reprocess:
        search_queries = [f"label:{PROCESSED_LABEL_NAME}"]
    else:
        search_queries = [f"{query} -label:{PROCESSED_LABEL_NAME}" for query in queries]

    message_ids: list[str] = []
    seen_in_search: set[str] = set()
    for full_query in search_queries:
        for message_id in client.list_all_message_ids(full_query, page_limit=page_limit):
            if message_id not in seen_in_search:
                seen_in_search.add(message_id)
                message_ids.append(message_id)

    seen_message_ids: set[str] = set()
    candidates: list[dict] = []
    for message_id in message_ids:
        if message_id in skip_ids:
            continue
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

    return GmailSearchResult(candidates=candidates, seen_message_ids=seen_message_ids, mark_processed=client.mark_processed)
