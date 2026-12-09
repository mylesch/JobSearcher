import logging

import psycopg
from fastapi import APIRouter, BackgroundTasks, HTTPException

from agents.email_job_agent import run_email_job_agent
from agents.research_agent import run_web_search_ingest
from db.repository import (
    finish_agent_run,
    get_connection,
    get_current_user,
    get_latest_agent_run,
    start_agent_run,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/agent-runs", tags=["agent-runs"])

_RUNNERS = {
    "email_check": run_email_job_agent,
    "web_search": run_web_search_ingest,
}


def _summarize(run_type: str, result: dict) -> dict:
    if run_type == "email_check":
        return {
            "new_jobs": result["inserted"],
            "updated_jobs": result["updated"],
            "emails_scanned": result["emails_scanned"],
        }
    if run_type == "web_search":
        return {"new_jobs": result["inserted"], "updated_jobs": result["updated"]}
    return {}


def _execute(run_id: str, run_type: str) -> None:
    try:
        result = _RUNNERS[run_type]()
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
    return run or {"status": "idle"}


@router.post("/{run_type}")
def post_agent_run(run_type: str, background_tasks: BackgroundTasks) -> dict:
    if run_type not in _RUNNERS:
        raise HTTPException(status_code=400, detail=f"No agent trigger for run_type={run_type!r}")

    with get_connection() as conn:
        user = get_current_user(conn)
        if user is None:
            raise HTTPException(status_code=404, detail="No user found; run db/init/02_seed.sql")
        try:
            run_id = start_agent_run(conn, user_id=user["id"], run_type=run_type)
        except psycopg.errors.UniqueViolation as exc:
            conn.rollback()
            raise HTTPException(
                status_code=409, detail=f"A {run_type} run is already in progress"
            ) from exc
        conn.commit()

    background_tasks.add_task(_execute, run_id, run_type)
    return {"id": run_id, "status": "running"}
