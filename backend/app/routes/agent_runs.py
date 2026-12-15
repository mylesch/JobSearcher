import logging

import psycopg
from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from agents.candidate_analysis_agent import run_candidate_analysis_agent
from agents.candidate_match_agent import run_candidate_match
from agents.email_job_agent import run_email_job_agent
from agents.job_extraction_agent import run_job_extraction
from agents.research_agent import run_web_search_ingest
from backend.app.routes.job_selection import JobSelection, resolve_job_ids
from db.repository import (
    finish_agent_run,
    get_connection,
    get_current_user,
    get_jobs_by_ids,
    get_latest_agent_run,
    list_jobs_for_agent_run,
    start_agent_run,
    update_agent_run_progress,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/agent-runs", tags=["agent-runs"])


def _run_bulk_repull(job_ids: list[str], on_progress) -> dict:
    """Bulk "Re-pull": re-fetches/re-extracts each selected job, then
    re-runs Candidate Match against the fresh content -- without this,
    match_score silently goes stale against content a Re-pull just
    replaced (see post_job_repull). A re-match failure doesn't count
    against refreshed/failed, which track extraction only; a re-match can
    still be retried separately via bulk "Re-match". Never lets one job's
    failure (bad URL, page gone) stop the rest -- same best-effort
    reasoning as run_extraction_and_match for a fresh batch."""
    refreshed = failed = 0
    total = len(job_ids)
    for i, job_id in enumerate(job_ids, start=1):
        on_progress(f"Re-pulling {i} of {total}...")
        try:
            run_job_extraction(job_id)
            refreshed += 1
        except Exception:
            logger.warning("Bulk re-pull failed for job %s", job_id, exc_info=True)
            failed += 1
            continue
        try:
            run_candidate_match(job_id)
        except Exception:
            logger.warning("Candidate Match Agent failed after bulk re-pull for job %s", job_id, exc_info=True)
    return {"refreshed": refreshed, "failed": failed}


def _run_bulk_rematch(job_ids: list[str], on_progress) -> dict:
    """Bulk "Re-match": re-runs the Candidate Match Agent on each selected
    job, no re-fetch. Same best-effort reasoning as _run_bulk_repull."""
    matched = failed = 0
    total = len(job_ids)
    for i, job_id in enumerate(job_ids, start=1):
        on_progress(f"Re-matching {i} of {total}...")
        try:
            run_candidate_match(job_id)
            matched += 1
        except Exception:
            logger.warning("Bulk re-match failed for job %s", job_id, exc_info=True)
            failed += 1
    return {"matched": matched, "failed": failed}


# Each runner takes this run's "payload" (the approved keyword-box contents
# for email_check/web_search, verbatim -- neither agent decides its own
# search terms -- or the resolved target job ids for job_repull/job_rematch),
# this run's id, and an on_progress callback it can call as often as it
# likes with a short human-readable status string.
_RUNNERS = {
    "email_check": lambda payload, agent_run_id, on_progress: run_email_job_agent(
        queries=payload, agent_run_id=agent_run_id, on_progress=on_progress
    ),
    "web_search": lambda payload, agent_run_id, on_progress: run_web_search_ingest(
        keywords=payload, agent_run_id=agent_run_id, on_progress=on_progress
    ),
    "candidate_analysis": lambda payload, agent_run_id, on_progress: run_candidate_analysis_agent(),
    "job_repull": lambda payload, agent_run_id, on_progress: _run_bulk_repull(payload, on_progress),
    "job_rematch": lambda payload, agent_run_id, on_progress: _run_bulk_rematch(payload, on_progress),
}

# run_types that take a keyword list; candidate_analysis and the bulk job_*
# run_types don't.
_KEYWORD_RUN_TYPES = {"email_check", "web_search"}

# run_types that take a job selection (id list or filter snapshot) instead
# of keywords, and whose results are read back by id rather than by
# job_sightings (they don't produce any -- no new "finding" happened).
_BULK_JOB_RUN_TYPES = {"job_repull", "job_rematch"}


class AgentRunCreate(JobSelection):
    keywords: list[str] | None = None


def _summarize(run_type: str, result: dict) -> dict:
    if run_type == "email_check":
        return {
            "new_jobs": result["inserted"],
            "updated_jobs": result["updated"],
            "emails_scanned": result["emails_scanned"],
        }
    if run_type == "web_search":
        return {"new_jobs": result["inserted"], "updated_jobs": result["updated"]}
    if run_type == "candidate_analysis":
        return {
            "email_keywords": result["email_keywords"],
            "web_search_keywords": result["web_search_keywords"],
        }
    if run_type == "job_repull":
        return {"refreshed": result["refreshed"], "failed": result["failed"]}
    if run_type == "job_rematch":
        return {"matched": result["matched"], "failed": result["failed"]}
    return {}


def _report_progress(run_id: str, message: str) -> None:
    """Called often (per query/keyword, per batch of emails) from inside the
    runner -- each call is its own short connection + commit so the Add
    Jobs page's poll sees it right away, not just at the end of the run."""
    try:
        with get_connection() as conn:
            update_agent_run_progress(conn, run_id=run_id, progress=message)
            conn.commit()
    except Exception:
        logger.warning("Failed to record progress for run %s", run_id, exc_info=True)


def _execute(run_id: str, run_type: str, payload) -> None:
    def on_progress(message: str) -> None:
        _report_progress(run_id, message)

    try:
        result = _RUNNERS[run_type](payload, run_id, on_progress)
        status, summary = "done", _summarize(run_type, result)
    except Exception as exc:
        logger.exception("Agent run %s (%s) failed", run_id, run_type)
        status, summary = "failed", {"error": str(exc)}

    with get_connection() as conn:
        finish_agent_run(conn, run_id=run_id, status=status, result_summary=summary)
        conn.commit()


@router.get("/{run_type}")
def get_agent_run(run_type: str) -> dict:
    with get_connection() as conn:
        user = get_current_user(conn)
        if user is None:
            raise HTTPException(status_code=404, detail="No user found; run db/init/02_seed.sql")
        run = get_latest_agent_run(conn, user_id=user["id"], run_type=run_type)
        if run is None:
            return {"status": "idle"}
        if run["status"] == "done" and run_type in _KEYWORD_RUN_TYPES:
            run["jobs"] = list_jobs_for_agent_run(conn, agent_run_id=run["id"])
        elif run["status"] == "done" and run_type in _BULK_JOB_RUN_TYPES:
            run["jobs"] = get_jobs_by_ids(conn, job_ids=run["target_job_ids"] or [])
    return run


@router.post("/{run_type}")
def post_agent_run(run_type: str, body: AgentRunCreate, background_tasks: BackgroundTasks) -> dict:
    if run_type not in _RUNNERS:
        raise HTTPException(status_code=400, detail=f"No agent trigger for run_type={run_type!r}")
    if run_type in _KEYWORD_RUN_TYPES and not body.keywords:
        raise HTTPException(status_code=400, detail="At least one keyword is required")

    with get_connection() as conn:
        user = get_current_user(conn)
        if user is None:
            raise HTTPException(status_code=404, detail="No user found; run db/init/02_seed.sql")

        payload = body.keywords
        target_job_ids = None
        if run_type in _BULK_JOB_RUN_TYPES:
            # Resolved once, here, from the selection (explicit ids, or a
            # filter snapshot) -- a later filter change on the Jobs page
            # doesn't reach back into this already-started run.
            target_job_ids = resolve_job_ids(conn, body)
            if not target_job_ids:
                raise HTTPException(status_code=400, detail="No jobs matched the selection")
            payload = target_job_ids

        try:
            run_id = start_agent_run(
                conn,
                user_id=user["id"],
                run_type=run_type,
                keywords=body.keywords if run_type in _KEYWORD_RUN_TYPES else None,
                target_job_ids=target_job_ids,
            )
        except psycopg.errors.UniqueViolation as exc:
            conn.rollback()
            raise HTTPException(
                status_code=409, detail=f"A {run_type} run is already in progress"
            ) from exc
        conn.commit()

    background_tasks.add_task(_execute, run_id, run_type, payload)
    return {"id": run_id, "status": "running"}
