import logging

from agents.candidate_match_agent import run_candidate_match
from agents.job_extraction_agent import UnfetchableUrl, fetch_page_text, extract_fields_from_text, persist_extraction
from db.repository import get_connection, normalize_job_url, record_sighting, upsert_job

logger = logging.getLogger(__name__)

__all__ = ["UnfetchableUrl", "add_job_from_url"]


def add_job_from_url(url: str) -> tuple[str, bool]:
    """Fetches a job posting URL, extracts and persists it, and runs the
    Candidate Match Agent against it -- the Manual URL tab's whole
    pipeline (Job Matcher + Job Extraction Agent + Candidate Match Agent),
    synchronously, per docs/ui-design.md.

    Fetches the page itself first (same as before): if the page can't be
    read at all, nothing is persisted -- raises UnfetchableUrl. The page is
    only fetched once; its already-extracted fields seed the new job row
    directly rather than persisting a bare row and re-fetching.

    Returns (job_id, was_inserted).
    """
    page_text = fetch_page_text(url)
    extraction = extract_fields_from_text(page_text)

    with get_connection() as conn:
        job_id, was_inserted = upsert_job(
            conn,
            dedupe_key=normalize_job_url(url),
            title=extraction.title,
            company=extraction.company,
            location=extraction.location,
            url=url,
            overview=extraction.overview,
            discovered_via="manual",
            raw_data=extraction.model_dump(mode="json"),
        )
        record_sighting(
            conn,
            job_id=job_id,
            channel="manual",
            source_ref=None,
            raw_payload=extraction.model_dump(mode="json"),
        )
        conn.commit()

    persist_extraction(job_id, extraction, full_text=page_text)

    try:
        run_candidate_match(job_id)
    except Exception:
        # The job is already persisted and extracted -- a scoring failure
        # (e.g. a transient LLM error) shouldn't make the whole add fail;
        # match_score just stays null until a "Re-match" is tried later.
        logger.warning("Candidate Match Agent failed for manually-added job %s", job_id, exc_info=True)

    return job_id, was_inserted
