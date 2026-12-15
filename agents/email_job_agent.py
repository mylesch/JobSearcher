import logging
from collections.abc import Callable
from datetime import datetime
from email.utils import parsedate_to_datetime

from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langfuse import get_client
from langfuse.langchain import CallbackHandler
from pydantic import BaseModel

from agents.gmail_tools import DEFAULT_SEARCH_QUERIES, build_gmail_client, iter_job_posting_batches
from agents.job_extraction_agent import run_extraction_and_match
from db.repository import (
    get_connection,
    get_processed_email_ids,
    normalize_job_url,
    record_processed_emails,
    record_sighting,
    upsert_job,
)

load_dotenv()

logger = logging.getLogger(__name__)

# Deliberately not an agent: iter_job_posting_batches already decided which
# emails matter and which links in them are genuine job postings
# (deterministically -- see gmail_tools.py). All that's left is pulling
# structured fields out of context we already know is relevant, so a
# plain batched structured-output call does it -- no tool-calling loop,
# no model-chosen queries, nothing non-deterministic about which emails
# get looked at.
_EXTRACTION_SYSTEM_PROMPT = """You are given a numbered list of job posting links found in the \
user's email. For each one, extract:
- title: the job title
- company: the employer, if visible
- location: the job location, if visible
- summary: a short one or two sentence summary from the given context

Use only the text given for each item -- the email subject, sender, snippet, and the \
link's own anchor text. Never invent a company, location, or detail that isn't \
actually present; leave company/location null if genuinely not visible. Return \
exactly one entry per input index, in the same order, using that index.
"""

_EXTRACTION_BATCH_SIZE = 25


class ExtractedJobField(BaseModel):
    index: int
    title: str
    company: str | None = None
    location: str | None = None
    summary: str


class ExtractionBatch(BaseModel):
    jobs: list[ExtractedJobField]


class EmailJobHit(BaseModel):
    title: str
    company: str | None = None
    location: str | None = None
    url: str
    summary: str
    source_message_id: str | None = None
    source_dated_at: datetime | None = None


def _parse_email_date(raw_date: str) -> datetime | None:
    """The email's own `Date` header, distinct from when we (re-)found it."""
    if not raw_date:
        return None
    try:
        return parsedate_to_datetime(raw_date)
    except (TypeError, ValueError):
        logger.warning("Could not parse email Date header %r", raw_date)
        return None


def _extract_job_fields(
    candidates: list[dict], on_progress: Callable[[str], None] | None = None
) -> list[ExtractedJobField | None]:
    """Batched structured extraction over already-identified job link candidates.

    Returns one entry per candidate, in order; None where the model didn't
    return a usable entry for that index (the caller falls back to the
    link's own anchor text rather than dropping the hit).
    """
    if not candidates:
        return []

    # method="json_schema": see candidate_analysis_agent.py's comment on why
    # not the default "function_calling" on this model.
    model = ChatAnthropic(model="claude-sonnet-5-5").with_structured_output(
        ExtractionBatch, method="json_schema"
    )
    langfuse_handler = CallbackHandler()
    by_index: dict[int, ExtractedJobField] = {}
    total = len(candidates)

    for start in range(0, total, _EXTRACTION_BATCH_SIZE):
        batch = candidates[start : start + _EXTRACTION_BATCH_SIZE]
        items = "\n\n".join(
            f"[{i}] Email subject: {c['subject']!r}\n"
            f"Sender: {c['sender']!r}\n"
            f"Snippet: {c['snippet']!r}\n"
            f"Link text: {c['link_text']!r}"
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
            logger.warning("Extraction batch starting at %d failed; falling back to link text for it", start, exc_info=True)
            batch_result = None
        if batch_result is not None:
            for job in batch_result.jobs:
                if 0 <= job.index < len(batch):
                    by_index[start + job.index] = job
        if on_progress:
            on_progress(f"extracting details: {min(start + len(batch), total)} of {total} job link(s)...")

    get_client().flush()
    return [by_index.get(i) for i in range(len(candidates))]


def run_email_job_agent(
    queries: list[str] = DEFAULT_SEARCH_QUERIES,
    force_reprocess: bool = False,
    agent_run_id: str | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> dict:
    def report(message: str) -> None:
        if on_progress:
            on_progress(message)

    try:
        with get_connection() as conn:
            already_processed_ids = get_processed_email_ids(conn)
    except Exception:
        # Non-fatal: the Gmail label exclusion baked into every search query
        # is the primary dedup mechanism and doesn't depend on the DB. This
        # id set is defence in depth on top of that -- a DB hiccup here
        # (e.g. not yet migrated, container not up) shouldn't block the run
        # before it even starts.
        logger.warning("Could not load already-processed email ids from the DB; continuing without them", exc_info=True)
        already_processed_ids = set()

    client = build_gmail_client()

    all_hits: list[EmailJobHit] = []
    all_seen_message_ids: set[str] = set()
    inserted = 0
    updated = 0

    # One query's batch at a time, persisted (and labeled in Gmail) before
    # moving to the next -- see iter_job_posting_batches' docstring. A
    # crash or exhausted retry partway through a long query list only
    # costs the in-flight batch, not every earlier query's results too.
    for batch in iter_job_posting_batches(
        client,
        queries=queries,
        already_processed_ids=already_processed_ids,
        force_reprocess=force_reprocess,
        on_progress=report,
    ):
        all_seen_message_ids |= batch.seen_message_ids

        extracted = _extract_job_fields(
            batch.candidates,
            on_progress=lambda msg: report(f"Search {batch.query_index} of {batch.total_queries}: {msg}"),
        )

        batch_hits: list[EmailJobHit] = []
        for candidate, fields in zip(batch.candidates, extracted):
            if fields is not None:
                title, company, location, summary = fields.title, fields.company, fields.location, fields.summary
            else:
                title, company, location, summary = candidate["link_text"], None, None, candidate["snippet"]
            batch_hits.append(
                EmailJobHit(
                    title=title,
                    company=company,
                    location=location,
                    url=candidate["link_url"],
                    summary=summary,
                    source_message_id=candidate["message_id"],
                    source_dated_at=_parse_email_date(candidate.get("date", "")),
                )
            )

        if batch_hits or batch.seen_message_ids:
            report(f"Search {batch.query_index} of {batch.total_queries}: saving {len(batch_hits)} job(s)...")
            newly_inserted_ids = []
            with get_connection() as conn:
                for hit in batch_hits:
                    job_id, was_inserted = upsert_job(
                        conn,
                        dedupe_key=normalize_job_url(hit.url),
                        title=hit.title,
                        company=hit.company,
                        location=hit.location,
                        url=hit.url,
                        overview=hit.summary,
                        discovered_via="email",
                        raw_data=hit.model_dump(mode="json"),
                    )
                    record_sighting(
                        conn,
                        job_id=job_id,
                        agent_run_id=agent_run_id,
                        channel="email",
                        source_ref=hit.source_message_id,
                        raw_payload=hit.model_dump(mode="json"),
                        source_dated_at=hit.source_dated_at,
                    )
                    if was_inserted:
                        inserted += 1
                        newly_inserted_ids.append(job_id)
                    else:
                        updated += 1
                # Record every email examined in this batch, hit or not, so
                # it's never re-fetched/re-analyzed again even if the Gmail
                # label below fails to apply.
                record_processed_emails(conn, batch.seen_message_ids)
                conn.commit()

            # Only genuinely new jobs get the full page fetched and
            # matched -- a re-sighted job is never auto re-extracted/
            # re-matched, see docs/database-schema.md.
            if newly_inserted_ids:
                total_new = len(newly_inserted_ids)
                for i, job_id in enumerate(newly_inserted_ids, start=1):
                    report(
                        f"Search {batch.query_index} of {batch.total_queries}: "
                        f"analyzing {i} of {total_new} new job(s)..."
                    )
                    run_extraction_and_match(job_id)

            try:
                client.mark_processed(batch.seen_message_ids)
            except Exception:
                logger.warning(
                    "Failed to apply the processed label in Gmail for query %d of %d; DB tracking "
                    "still prevents re-processing, but future searches may re-fetch these messages "
                    "until the label is applied.",
                    batch.query_index,
                    batch.total_queries,
                    exc_info=True,
                )

        all_hits.extend(batch_hits)

    report("Done.")
    return {
        "hits": all_hits,
        "inserted": inserted,
        "updated": updated,
        "emails_scanned": len(all_seen_message_ids),
    }


if __name__ == "__main__":
    import sys

    force_reprocess = "--reprocess" in sys.argv[1:]
    summary = run_email_job_agent(force_reprocess=force_reprocess)

    print(
        f"Scanned {summary['emails_scanned']} new email(s), found {len(summary['hits'])} job hit(s) "
        f"-> {summary['inserted']} new, {summary['updated']} already known\n"
    )
    for hit in summary["hits"]:
        print(f"- {hit.title} @ {hit.company or 'unknown company'} ({hit.location or 'unknown location'})")
        print(f"  {hit.url}")
        print(f"  {hit.summary}\n")
