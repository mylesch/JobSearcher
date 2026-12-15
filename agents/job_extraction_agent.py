import difflib
import logging
import re
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_tavily import TavilySearch
from langfuse import get_client
from langfuse.langchain import CallbackHandler
from pydantic import BaseModel

from db.repository import (
    get_connection,
    get_job_fetch_context,
    mark_job_needs_manual_fetch,
    save_job_extraction,
)

load_dotenv()

logger = logging.getLogger(__name__)

_FETCH_TIMEOUT_SECONDS = 15
_MAX_PAGE_TEXT_CHARS = 12000
_USER_AGENT = "Mozilla/5.0 (compatible; JobSearcher/1.0)"

# A job URL that redirects to one of these (e.g. LinkedIn's /uas/login for
# an unauthenticated /jobs/view/ request) isn't the posting at all -- it's
# a login wall. Caught before the LLM ever sees it: without this, a
# required `title` field forces the model to describe the login page
# itself (e.g. "Unknown, page is a LinkedIn sign-in screen"), silently
# overwriting a perfectly good title the batch's own lightweight
# extraction already gave the job.
_LOGIN_WALL_PATH_MARKERS = ("login", "signin", "sign-in", "authwall", "checkpoint")

# LinkedIn's unauthenticated "guest" endpoint -- the same posting content a
# signed-out visitor's browser requests behind the public job search pages,
# without the /jobs/view/ page's own login-wall redirect. Tried as a
# fallback only once that redirect has already been hit, keyed off the
# numeric job id in the original URL. No session/cookies/proxy involved --
# if LinkedIn throttles this too, we just fall back to UnfetchableUrl as
# before, same as any other unreachable posting.
_LINKEDIN_JOB_ID_RE = re.compile(r"/jobs/view/(\d+)")
_LINKEDIN_GUEST_POSTING_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"

# Before even trying the above (LinkedIn's own pages), two tiers attempt to
# get the same posting from a source that doesn't bot-detect at all: the
# employer's own ATS board, then a Tavily web search. Both are best-effort
# and never raise -- any failure (network error, no matching slug, no
# matching title) just falls through to the next tier. Only applied to
# LinkedIn URLs; a non-LinkedIn posting is fetched directly as before, since
# that already works without this detour.
_GREENHOUSE_JOBS_URL = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
_LEVER_POSTINGS_URL = "https://api.lever.co/v0/postings/{slug}?mode=json"
_COMPANY_SUFFIX_RE = re.compile(r"\b(inc|ltd|llc|limited|corp|corporation|plc)\b\.?", re.IGNORECASE)
_TITLE_MATCH_RATIO = 0.6


def _is_linkedin_url(url: str) -> bool:
    return "linkedin.com" in urlsplit(url).netloc.lower()


def _slugify_variants(company: str) -> list[str]:
    """A couple of plausible guesses at a company's ATS board slug -- this
    is a heuristic, not a lookup: it only needs to be right often enough to
    be worth trying before the next tier."""
    cleaned = _COMPANY_SUFFIX_RE.sub("", company).strip().lower()
    words = re.findall(r"[a-z0-9]+", cleaned)
    if not words:
        return []
    hyphenated = "-".join(words)
    concatenated = "".join(words)
    variants = [hyphenated]
    if concatenated != hyphenated:
        variants.append(concatenated)
    return variants


def _titles_match(candidate: str, stored: str) -> bool:
    return difflib.SequenceMatcher(None, candidate.lower(), stored.lower()).ratio() > _TITLE_MATCH_RATIO


def _looks_like_job_posting(text: str, title: str) -> bool:
    """Loose signal that `text` is actually about this job, not a company's
    generic careers/search page that happens to rank for the same Tavily
    query: at least half of the title's distinctive (len > 2) words show up
    in it. Without this, a page like a recruiter's "0 jobs found" search
    results page still counts as a successful fetch -- it has readable
    text, it just isn't about this posting."""
    words = [w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 2]
    if not words:
        return True
    text_lower = text.lower()
    hits = sum(1 for w in words if w in text_lower)
    return hits >= max(1, (len(words) + 1) // 2)


def _fetch_greenhouse_posting(slug: str, title: str) -> tuple[str, str] | None:
    """Returns (text, the posting's own absolute_url) so the caller can
    record exactly which page the text came from -- not just that it came
    from Greenhouse."""
    try:
        response = requests.get(
            _GREENHOUSE_JOBS_URL.format(slug=slug),
            timeout=_FETCH_TIMEOUT_SECONDS,
            headers={"User-Agent": _USER_AGENT},
        )
        response.raise_for_status()
        jobs = response.json().get("jobs", [])
    except (requests.RequestException, ValueError):
        return None

    for job in jobs:
        if _titles_match(job.get("title", ""), title):
            content = job.get("content")
            if content:
                text = _page_text_from_html(content)
                if text:
                    return text, job.get("absolute_url", "")
    return None


def _fetch_lever_posting(slug: str, title: str) -> tuple[str, str] | None:
    """Returns (text, the posting's own hostedUrl/applyUrl)."""
    try:
        response = requests.get(
            _LEVER_POSTINGS_URL.format(slug=slug),
            timeout=_FETCH_TIMEOUT_SECONDS,
            headers={"User-Agent": _USER_AGENT},
        )
        response.raise_for_status()
        postings = response.json()
    except (requests.RequestException, ValueError):
        return None

    if not isinstance(postings, list):
        return None
    for posting in postings:
        if _titles_match(posting.get("text", ""), title):
            html = posting.get("descriptionBodyHtml") or posting.get("descriptionBody") or ""
            if html:
                text = _page_text_from_html(html)
                if text:
                    return text, posting.get("hostedUrl") or posting.get("applyUrl") or ""
    return None


def _fetch_via_ats(title: str, company: str | None) -> tuple[str, str, str] | None:
    """Tries to find this same posting on the employer's own ATS (no bot
    detection to fight) by guessing their board slug from the company name
    already on the job row. Best-effort: returns None on no match/error,
    never raises. Returns (text, source, the posting's own URL on that ATS)."""
    if not company:
        return None
    for slug in _slugify_variants(company):
        result = _fetch_greenhouse_posting(slug, title)
        if result:
            return result[0], "ats_greenhouse", result[1]
        result = _fetch_lever_posting(slug, title)
        if result:
            return result[0], "ats_lever", result[1]
    return None


def _fetch_via_tavily(title: str, company: str | None) -> tuple[str, str, str] | None:
    """Google-Jobs-style fallback: searches for the posting via Tavily
    (same call shape as agents/research_agent.py's web search) and prefers
    a non-LinkedIn result -- the original posting on the company's own site
    or a job board that doesn't bot-detect. Tries fetching that URL's full
    page; if the fetch itself fails, falls back to Tavily's own snippet
    text rather than nothing. Either way, discards a result that doesn't
    actually look like this job (see _looks_like_job_posting) rather than
    accepting a company's generic careers/search page as a "successful"
    fetch. Returns None only if no non-LinkedIn result passes that check.
    Returns (text, source, the result's own URL) -- that URL is what
    actually got read, which can matter a lot more than the "tavily_page"/
    "tavily_snippet" label alone (e.g. to notice it landed on a generic
    careers-search page rather than this specific posting)."""
    query = f'"{title}" {company or ""} job description'.strip()
    try:
        response = TavilySearch(max_results=5).invoke({"query": query})
    except Exception:
        logger.warning("Tavily search failed for %r", query, exc_info=True)
        return None

    results = response.get("results", []) if isinstance(response, dict) else response
    for result in results:
        url = result.get("url", "")
        if not url or "linkedin.com" in urlsplit(url).netloc.lower():
            continue
        try:
            page_response = requests.get(url, timeout=_FETCH_TIMEOUT_SECONDS, headers={"User-Agent": _USER_AGENT})
            page_response.raise_for_status()
            text = _page_text_from_html(page_response.text)
            if text and _looks_like_job_posting(text, title):
                return text[:_MAX_PAGE_TEXT_CHARS], "tavily_page", url
        except requests.RequestException:
            pass

        snippet = result.get("content")
        if snippet and _looks_like_job_posting(snippet, title):
            return snippet, "tavily_snippet", url
    return None


def _fetch_linkedin_tiered(url: str, title: str, company: str | None) -> tuple[str, str, str | None]:
    """ATS -> Tavily -> today's direct-fetch/guest-endpoint chain, in that
    order. Raises UnfetchableUrl (from fetch_page_text) only once every
    tier has failed. Returns (text, source, source_url) -- source_url is
    None for the final tier, since there jobs.url itself already answers
    "what was fetched"."""
    for tier in (lambda: _fetch_via_ats(title, company), lambda: _fetch_via_tavily(title, company)):
        result = tier()
        if result:
            return result
    return fetch_page_text(url), "linkedin_direct", None


# Candidate-independent: everything here comes from the posting itself, not
# from the candidate's docs/preferences -- that's the separate Candidate
# Match Agent's job. See docs/database-schema.md for why these are split.
_EXTRACTION_SYSTEM_PROMPT = """You are given the visible text of a web page that is supposed to be a \
job posting. Extract:
- title: the job title
- company: the employer, if visible (null if not)
- location: the job location, if visible (null if not)
- overview: a short 2-3 sentence summary of the role
- salary: the pay stated in the posting, written exactly as given (e.g. "£80,000 - £110,000", \
"$120k-$150k DOE", "£500/day"); null if the posting doesn't state one
- responsibilities: a prose paragraph describing the role's day-to-day duties, if the posting \
states them (null if not)
- requirements: a prose paragraph of the posting's stated requirements, if given (null if not)
- role_class: "internal" if this is a direct employer hiring for their own team, "vendor" if a \
staffing/recruitment agency is placing for a client, "consultant" if it's a contract/consulting \
engagement -- your best read from the text; null if genuinely unclear
- skills: a list of individual skills/qualifications mentioned in the posting, each tagged \
"required" or "nice_to_have" depending on how the posting itself frames it
- availability_status: "open" if this reads as an active, currently-accepting-applications \
vacancy; "closed" if the page says applications have closed, the role is filled, or the listing \
is explicitly expired/withdrawn; "unknown" if the text simply doesn't say either way
- availability_note: a short (under 20 words) quote or paraphrase backing your availability_status \
call; null when availability_status is "unknown" and there's nothing in the text to point to

Use only the given text -- never invent a company, location, or detail that isn't actually \
present. If the page clearly isn't a job posting at all, still do your best with whatever is there, \
and lean towards availability_status "unknown" rather than guessing.
"""


class ExtractedSkill(BaseModel):
    skill: str
    kind: str  # "required" | "nice_to_have"


class JobExtraction(BaseModel):
    title: str
    company: str | None = None
    location: str | None = None
    overview: str
    salary: str | None = None
    responsibilities: str | None = None
    requirements: str | None = None
    role_class: str | None = None
    skills: list[ExtractedSkill] = []
    availability_status: str = "unknown"
    availability_note: str | None = None


class UnfetchableUrl(Exception):
    pass


def _page_text_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return " ".join(soup.get_text(separator=" ").split())


def _fetch_linkedin_guest_posting(url: str) -> str | None:
    """Falls back to LinkedIn's guest job-posting endpoint after the main
    page has already redirected to a login wall. Returns None (never
    raises) on any failure -- job id not found in the URL, request error,
    or an empty/throttled response -- so the caller just raises the
    original UnfetchableUrl as if this fallback didn't exist."""
    match = _LINKEDIN_JOB_ID_RE.search(urlsplit(url).path)
    if not match:
        return None

    guest_url = _LINKEDIN_GUEST_POSTING_URL.format(job_id=match.group(1))
    try:
        response = requests.get(guest_url, timeout=_FETCH_TIMEOUT_SECONDS, headers={"User-Agent": _USER_AGENT})
        response.raise_for_status()
    except requests.RequestException:
        return None

    text = _page_text_from_html(response.text)
    return text[:_MAX_PAGE_TEXT_CHARS] if text else None


def fetch_page_text(url: str) -> str:
    try:
        response = requests.get(url, timeout=_FETCH_TIMEOUT_SECONDS, headers={"User-Agent": _USER_AGENT})
        response.raise_for_status()
    except requests.RequestException as exc:
        raise UnfetchableUrl(f"Could not fetch {url}: {exc}") from exc

    final_path = urlsplit(response.url).path.lower()
    if any(marker in final_path for marker in _LOGIN_WALL_PATH_MARKERS):
        guest_text = _fetch_linkedin_guest_posting(url)
        if guest_text:
            return guest_text
        raise UnfetchableUrl(
            f"{url} redirected to a login page ({response.url}) -- can't read it without signing in"
        )

    text = _page_text_from_html(response.text)
    if not text:
        raise UnfetchableUrl(f"No readable text found at {url}")
    return text[:_MAX_PAGE_TEXT_CHARS]


def extract_fields_from_text(page_text: str) -> JobExtraction:
    # method="json_schema": see candidate_analysis_agent.py's comment on why
    # not the default "function_calling" on this model.
    model = ChatAnthropic(model="claude-sonnet-5-5").with_structured_output(
        JobExtraction, method="json_schema"
    )
    langfuse_handler = CallbackHandler()
    result: JobExtraction = model.invoke(
        [
            {"role": "system", "content": _EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": page_text},
        ],
        config={"callbacks": [langfuse_handler]},
    )
    get_client().flush()
    return result


def fetch_and_extract(url: str) -> JobExtraction:
    """Fetches `url` and extracts its structured fields in one go. Raises
    UnfetchableUrl if the page can't be read -- callers decide whether that
    should abort (Manual URL add) or just be logged and skipped (a batch
    ingest run, where other hits in the same run shouldn't be lost)."""
    page_text = fetch_page_text(url)
    return extract_fields_from_text(page_text)


def persist_extraction(
    job_id: str,
    extraction: JobExtraction,
    *,
    full_text: str,
    source: str = "direct_fetch",
    source_url: str | None = None,
) -> None:
    """Writes an already-computed extraction to an already-persisted job
    row. Shared by run_job_extraction (which also does the fetch), Manual
    URL add (which already fetched the page itself, before the job row even
    existed, so it calls this directly instead of fetching twice), and
    run_manual_extraction (HTML submitted by the browser extension or the
    Job Detail paste-HTML fallback). `source` records which tier produced
    full_text and, via save_job_extraction, always resets the job's
    extraction_state back to 'ok'."""
    with get_connection() as conn:
        save_job_extraction(
            conn,
            job_id=job_id,
            title=extraction.title,
            company=extraction.company,
            location=extraction.location,
            overview=extraction.overview,
            salary=extraction.salary,
            responsibilities=extraction.responsibilities,
            requirements=extraction.requirements,
            role_class=extraction.role_class,
            availability_status=extraction.availability_status,
            availability_note=extraction.availability_note,
            full_text=full_text,
            skills=[s.model_dump() for s in extraction.skills],
            extraction_source=source,
            extraction_source_url=source_url,
        )
        conn.commit()


def run_job_extraction(job_id: str) -> JobExtraction:
    """(Re-)fetches an already-persisted job's own URL and extracts/persists
    its structured fields -- the initial pull right after a job is first
    created, or a later on-demand "Re-pull". For a LinkedIn URL, tries the
    ATS and Tavily fallback tiers ahead of today's direct-fetch/guest-
    endpoint chain (see _fetch_linkedin_tiered); any other URL is fetched
    directly, unchanged. Raises UnfetchableUrl if every tier fails -- the
    job is flagged needs_manual_fetch (surfaced on the Needs Manual Fetch
    page) before the exception propagates, so a failed Re-pull queues the
    job instead of just silently leaving it as it was."""
    with get_connection() as conn:
        ctx = get_job_fetch_context(conn, job_id=job_id)
    if not ctx or not ctx["url"]:
        raise UnfetchableUrl(f"Job {job_id} has no URL to pull")

    try:
        if _is_linkedin_url(ctx["url"]):
            page_text, source, source_url = _fetch_linkedin_tiered(ctx["url"], ctx["title"], ctx["company"])
        else:
            page_text, source, source_url = fetch_page_text(ctx["url"]), "direct_fetch", None
    except UnfetchableUrl as exc:
        with get_connection() as conn:
            mark_job_needs_manual_fetch(conn, job_id=job_id, note=str(exc))
            conn.commit()
        raise

    extraction = extract_fields_from_text(page_text)
    persist_extraction(job_id, extraction, full_text=page_text, source=source, source_url=source_url)
    return extraction


def run_manual_extraction(job_id: str, html: str, *, source: str) -> JobExtraction:
    """No fetch -- runs extraction on HTML already obtained elsewhere
    (the browser extension's capture of a LinkedIn job page, or HTML pasted
    into the Needs Manual Fetch fallback on Job Detail), persists it, and
    re-runs Candidate Match. `source` is "manual_extension" or
    "manual_paste". Raises UnfetchableUrl if the HTML has no readable text,
    e.g. an empty paste."""
    page_text = _page_text_from_html(html)
    if not page_text:
        raise UnfetchableUrl("Submitted HTML contained no readable text")

    extraction = extract_fields_from_text(page_text[:_MAX_PAGE_TEXT_CHARS])
    persist_extraction(job_id, extraction, full_text=page_text[:_MAX_PAGE_TEXT_CHARS], source=source)

    try:
        from agents.candidate_match_agent import run_candidate_match

        run_candidate_match(job_id)
    except Exception:
        logger.warning("Candidate Match Agent failed for manually-fetched job %s", job_id, exc_info=True)

    return extraction


def run_extraction_and_match(job_id: str) -> None:
    """Best-effort: runs Extraction then Match on a job right after Job
    Matcher first persists it from a batch (web/email) ingest run. Never
    raises -- logs and returns on either step's failure, so one bad URL in
    a batch of hits doesn't lose the rest of that run's results. The job
    stays at whatever snippet-level detail the batch's own extraction
    already gave it; a later bulk "Re-pull"/"Re-match" can retry it."""
    try:
        run_job_extraction(job_id)
    except UnfetchableUrl:
        logger.info(
            "Job Extraction Agent exhausted every tier for job %s; flagged needs_manual_fetch",
            job_id,
        )
        return
    except Exception:
        logger.warning(
            "Job Extraction Agent failed for job %s; leaving it at snippet-level detail",
            job_id,
            exc_info=True,
        )
        return

    try:
        from agents.candidate_match_agent import run_candidate_match

        run_candidate_match(job_id)
    except Exception:
        logger.warning("Candidate Match Agent failed for job %s", job_id, exc_info=True)


if __name__ == "__main__":
    import sys

    extraction = fetch_and_extract(sys.argv[1])
    print(extraction.model_dump_json(indent=2))
