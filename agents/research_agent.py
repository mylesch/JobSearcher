import logging
from collections.abc import Callable

from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_tavily import TavilySearch
from langfuse import get_client
from langfuse.langchain import CallbackHandler
from pydantic import BaseModel

from agents.job_extraction_agent import run_extraction_and_match
from agents.models import JobHit
from db.repository import get_connection, normalize_job_url, record_sighting, upsert_job

load_dotenv()

logger = logging.getLogger(__name__)

# Canned keywords used until the Candidate Analysis Agent exists (see
# CLAUDE.md "LATER PHASE" note) -- the same default as this module's own
# __main__.
DEFAULT_KEYWORDS = ["Solution Architect or Consultant jobs Oxford UK"]

_MAX_RESULTS_PER_KEYWORD = 5

# Deliberately not an agentic tool-calling loop: the keywords given here are
# already the approved search terms (the Candidate Analysis Agent's
# suggestions, as edited by the user on the Add Jobs page) -- there's no
# query decision left for a model to make. One verbatim web search per
# keyword, then a lightweight batched structured-output call pulls fields
# out of results we already know are relevant, same pattern as the Email
# Job Ingest Agent's extraction step.
_EXTRACTION_SYSTEM_PROMPT = """You are given web search results for a job-search query. For each \
result that is a genuine, current job vacancy posting (not a careers-advice article, salary \
guide, or generic company page), extract:
- title: the job title
- company: the employer, if visible
- location: the job location, if visible
- summary: a short one or two sentence summary from the given content

Use only the given text -- never invent a company, location, or detail that isn't actually \
present; leave company/location null if genuinely not visible. Omit the index of any result that \
clearly isn't a job posting. Return one entry per genuine posting, using that result's index.
"""

_EXTRACTION_BATCH_SIZE = 25


class ExtractedResult(BaseModel):
    index: int
    title: str
    company: str | None = None
    location: str | None = None
    summary: str


class ExtractionBatch(BaseModel):
    jobs: list[ExtractedResult]


def _search_keyword(keyword: str) -> list[dict]:
    """One verbatim web search for this keyword. Each result is a dict with
    at least `url`, `title`, and `content` (per langchain_tavily's TavilySearch)."""
    tool = TavilySearch(max_results=_MAX_RESULTS_PER_KEYWORD)
    try:
        response = tool.invoke({"query": keyword})
    except Exception:
        logger.warning("Web search failed for keyword %r", keyword, exc_info=True)
        return []
    results = response.get("results", []) if isinstance(response, dict) else response
    return results or []


def _extract_hits(candidates: list[dict]) -> list[JobHit]:
    if not candidates:
        return []

    # method="json_schema": see candidate_analysis_agent.py's comment on why
    # not the default "function_calling" on this model.
    model = ChatAnthropic(model="claude-sonnet-5-5").with_structured_output(
        ExtractionBatch, method="json_schema"
    )
    langfuse_handler = CallbackHandler()
    by_index: dict[int, ExtractedResult] = {}

    for start in range(0, len(candidates), _EXTRACTION_BATCH_SIZE):
        batch = candidates[start : start + _EXTRACTION_BATCH_SIZE]
        items = "\n\n".join(
            f"[{i}] Title: {c.get('title', '')!r}\n"
            f"URL: {c.get('url', '')!r}\n"
            f"Content: {c.get('content', '')!r}"
            for i, c in enumerate(batch)
        )
        try:
            batch_result: ExtractionBatch = model.invoke(
                [
                    {"role": "system", "content": _EXTRACTION_SYSTEM_PROMPT},
                    {"role": "user", "content": items},
                ],
                config={"callbacks": [langfuse_handler]},
            )
        except Exception:
            logger.warning("Extraction batch starting at %d failed; skipping it", start, exc_info=True)
            continue
        for job in batch_result.jobs:
            if 0 <= job.index < len(batch):
                by_index[start + job.index] = job

    get_client().flush()

    hits = []
    for i, candidate in enumerate(candidates):
        extracted = by_index.get(i)
        if extracted is None:
            continue
        hits.append(
            JobHit(
                title=extracted.title,
                company=extracted.company,
                location=extracted.location,
                url=candidate.get("url", ""),
                summary=extracted.summary,
            )
        )
    return hits


def run_web_search_ingest(
    keywords: list[str] = DEFAULT_KEYWORDS,
    agent_run_id: str | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> dict:
    """Runs one web search per approved keyword, verbatim, and persists what it finds.

    No agent decides its own queries any more -- the Candidate Analysis
    Agent's search keyword recommendations, as edited and approved by the
    user on the Add Jobs page, are searched exactly as given. Gmail isn't
    touched here -- that's the separate "Check Emails" trigger
    (agents/email_job_agent.py).

    Commits one keyword's hits at a time rather than once at the very end,
    same reasoning as the Email Job Ingest Agent: a crash or exhausted
    retry partway through a long keyword list only costs the in-flight
    keyword, not every earlier one's results too.
    """

    def report(message: str) -> None:
        if on_progress:
            on_progress(message)

    total = len(keywords)
    seen_urls: set[str] = set()
    all_hits: list[JobHit] = []
    inserted = 0
    updated = 0

    for i, keyword in enumerate(keywords, start=1):
        report(f"Searching web (search {i} of {total})...")
        candidates = []
        for result in _search_keyword(keyword):
            url = result.get("url")
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            candidates.append(result)

        if candidates:
            report(f"Search {i} of {total}: extracting details for {len(candidates)} result(s)...")
        hits = _extract_hits(candidates)

        if hits:
            report(f"Search {i} of {total}: saving {len(hits)} job(s)...")
            newly_inserted_ids = []
            with get_connection() as conn:
                for hit in hits:
                    job_id, was_inserted = upsert_job(
                        conn,
                        dedupe_key=normalize_job_url(hit.url),
                        title=hit.title,
                        company=hit.company,
                        location=hit.location,
                        url=hit.url,
                        overview=hit.summary,
                        discovered_via="web_search",
                        raw_data=hit.model_dump(mode="json"),
                    )
                    record_sighting(
                        conn,
                        job_id=job_id,
                        agent_run_id=agent_run_id,
                        channel="web_search",
                        source_ref=hit.url,
                        raw_payload=hit.model_dump(mode="json"),
                    )
                    if was_inserted:
                        inserted += 1
                        newly_inserted_ids.append(job_id)
                    else:
                        updated += 1
                conn.commit()

            # Only genuinely new jobs get the full page fetched and
            # matched -- a re-sighted job is never auto re-extracted/
            # re-matched, see docs/database-schema.md.
            if newly_inserted_ids:
                total_new = len(newly_inserted_ids)
                for j, job_id in enumerate(newly_inserted_ids, start=1):
                    report(f"Search {i} of {total}: analyzing {j} of {total_new} new job(s)...")
                    run_extraction_and_match(job_id)

        all_hits.extend(hits)

    report("Done.")
    return {"hits": all_hits, "inserted": inserted, "updated": updated}


if __name__ == "__main__":
    result = run_web_search_ingest()

    print(f"Found {len(result['hits'])} job hit(s) for keywords: {DEFAULT_KEYWORDS}\n")
    for hit in result["hits"]:
        print(f"- {hit.title} @ {hit.company or 'unknown company'} ({hit.location or 'unknown location'})")
        print(f"  {hit.url}")
        print(f"  {hit.summary}\n")
