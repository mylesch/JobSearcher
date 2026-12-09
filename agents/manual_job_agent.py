import logging

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langfuse import get_client
from langfuse.langchain import CallbackHandler
from pydantic import BaseModel

from db.repository import get_connection, normalize_job_url, record_sighting, upsert_job

load_dotenv()

logger = logging.getLogger(__name__)

_FETCH_TIMEOUT_SECONDS = 15
_MAX_PAGE_TEXT_CHARS = 8000
_USER_AGENT = "Mozilla/5.0 (compatible; JobSearcher/1.0)"

_EXTRACTION_SYSTEM_PROMPT = """You are given the visible text of a web page that is supposed to be a \
job posting. Extract:
- title: the job title
- company: the employer, if visible
- location: the job location, if visible
- overview: a short 2-3 sentence summary of the role

Use only the given text -- never invent a company, location, or detail that isn't actually \
present; leave company/location null if genuinely not visible. If the page clearly isn't a \
job posting at all, still do your best with whatever is there.
"""


class ManualJobExtraction(BaseModel):
    title: str
    company: str | None = None
    location: str | None = None
    overview: str


class UnfetchableUrl(Exception):
    pass


def _fetch_page_text(url: str) -> str:
    try:
        response = requests.get(url, timeout=_FETCH_TIMEOUT_SECONDS, headers={"User-Agent": _USER_AGENT})
        response.raise_for_status()
    except requests.RequestException as exc:
        raise UnfetchableUrl(f"Could not fetch {url}: {exc}") from exc

    soup = BeautifulSoup(response.text, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = " ".join(soup.get_text(separator=" ").split())
    if not text:
        raise UnfetchableUrl(f"No readable text found at {url}")
    return text[:_MAX_PAGE_TEXT_CHARS]


def _extract_job_fields(page_text: str) -> ManualJobExtraction:
    model = ChatAnthropic(model="claude-sonnet-5-5").with_structured_output(ManualJobExtraction)
    langfuse_handler = CallbackHandler()
    result: ManualJobExtraction = model.invoke(
        [
            {"role": "system", "content": _EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": page_text},
        ],
        config={"callbacks": [langfuse_handler]},
    )
    get_client().flush()
    return result


def add_job_from_url(url: str) -> tuple[str, bool]:
    """Fetches a job posting URL, extracts its fields, and persists it.

    Returns (job_id, was_inserted). Raises UnfetchableUrl if the page can't
    be fetched or has no readable text.
    """
    page_text = _fetch_page_text(url)
    extracted = _extract_job_fields(page_text)

    with get_connection() as conn:
        job_id, was_inserted = upsert_job(
            conn,
            dedupe_key=normalize_job_url(url),
            title=extracted.title,
            company=extracted.company,
            location=extracted.location,
            url=url,
            overview=extracted.overview,
            discovered_via="manual",
            raw_data=extracted.model_dump(mode="json"),
        )
        record_sighting(
            conn,
            job_id=job_id,
            channel="manual",
            source_ref=None,
            raw_payload=extracted.model_dump(mode="json"),
        )
        conn.commit()

    return job_id, was_inserted
