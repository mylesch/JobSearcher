import logging

import psycopg
from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from agents.candidate_analysis_agent import run_candidate_analysis_agent
from agents.email_job_agent import run_email_job_agent
from agents.research_agent import run_web_search_ingest
from db.repository import (
    finish_agent_run,
    get_connection,
    get_current_user,
    get_latest_agent_run,
    list_jobs_for_agent_run,
    start_agent_run,
    update_agent_run_progress,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/agent-runs", tags=["agent-runs"])

# Each runner takes the approved keyword-box contents (verbatim -- neither
# agent decides its own search terms), this run's id (so it can tag the
# job_sightings it produces for the Add Jobs results view), and an
# on_progress callback it can call as often as it likes with a short
# human-readable status string.
_RUNNERS = {
    "email_check": lambda keywords, agent_run_id, on_progress: run_email_job_agent(
        queries=keywords, agent_run_id=agent_run_id, on_progress=on_progress
    ),
    "web_search": lambda keywords, agent_run_id, on_progress: run_web_search_ingest(
        keywords=keywords, agent_run_id=agent_run_id, on_progress=on_progress
    ),
    "candidate_analysis": lambda keywords, agent_run_id, on_progress: run_candidate_analysis_agent(),
}

# run_types that take a keyword list; candidate_analysis doesn't.
_KEYWORD_RUN_TYPES = {"email_check", "web_search"}


class AgentRunCreate(BaseModel):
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


def _execute(run_id: str, run_type: str, keywords: list[str] | None) -> None:
    def on_progress(message: str) -> None:
        _report_progress(run_id, message)

    try:
        result = _RUNNERS[run_type](keywords, run_id, on_progress)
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
        try:
            run_id = start_agent_run(conn, user_id=user["id"], run_type=run_type, keywords=body.keywords)
        except psycopg.errors.UniqueViolation as exc:
            conn.rollback()
            raise HTTPException(
                status_code=409, detail=f"A {run_type} run is already in progress"
            ) from exc
        conn.commit()

    background_tasks.add_task(_execute, run_id, run_type, body.keywords)
    return {"id": run_id, "status": "running"}
