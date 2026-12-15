import logging
import re
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langfuse import get_client
from langfuse.langchain import CallbackHandler
from pydantic import BaseModel

from db.repository import get_connection, get_job_url, save_job_extraction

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


def persist_extraction(job_id: str, extraction: JobExtraction, *, full_text: str) -> None:
    """Writes an already-computed extraction to an already-persisted job
    row. Shared by run_job_extraction (which also does the fetch) and
    Manual URL add (which already fetched the page itself, before the job
    row even existed, so it calls this directly instead of fetching twice)."""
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
        )
        conn.commit()


def run_job_extraction(job_id: str) -> JobExtraction:
    """(Re-)fetches an already-persisted job's own URL and extracts/persists
    its structured fields -- the initial pull right after a job is first
    created, or a later on-demand "Re-pull". Raises UnfetchableUrl if the
    page can't be fetched; the job row is left as it was in that case."""
    with get_connection() as conn:
        url = get_job_url(conn, job_id=job_id)
    if not url:
        raise UnfetchableUrl(f"Job {job_id} has no URL to pull")

    page_text = fetch_page_text(url)
    extraction = extract_fields_from_text(page_text)
    persist_extraction(job_id, extraction, full_text=page_text)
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
