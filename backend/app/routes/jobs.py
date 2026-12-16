import logging

import psycopg
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from agents.candidate_match_agent import run_candidate_match
from agents.job_extraction_agent import run_job_extraction, run_manual_extraction
from agents.manual_job_agent import UnfetchableUrl, add_job_from_url
from backend.app.routes.job_selection import JobSelection, resolve_job_ids
from db.repository import (
    bulk_bump_new_to_reviewed,
    bulk_insert_job_feedback,
    bulk_update_job_status,
    get_connection,
    get_current_user,
    get_job_detail,
    insert_job_feedback,
    list_jobs,
    resolve_job_id_by_linkedin_job_id,
    update_job_status,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["jobs"])


class StatusUpdate(BaseModel):
    status: str
    feedback_text: str | None = None


class BulkStatusUpdate(JobSelection):
    status: str


class BulkFeedbackCreate(JobSelection):
    feedback: str = ""
    rating: int | None = None


class FeedbackCreate(BaseModel):
    feedback: str
    rating: int | None = None


class ManualJobCreate(BaseModel):
    url: str


class ExtensionFetchSubmit(BaseModel):
    linkedin_job_id: str
    html: str


class ManualFetchSubmit(BaseModel):
    html: str


@router.get("/jobs")
def get_jobs(
    status: list[str] | None = Query(None),
    role_class: str | None = Query(None),
    min_match_score: float | None = Query(None),
    discovered_via: str | None = Query(None),
    search: str | None = Query(None),
    extraction_state: str | None = Query(None, pattern="^(ok|needs_manual_fetch)$"),
    sort_by: str = Query(
        "match_score",
        pattern="^(title|company|location|match_score|status|discovered_via|first_seen_at|current_rating)$",
    ),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    with get_connection() as conn:
        try:
            items, has_more, total = list_jobs(
                conn,
                statuses=status,
                role_class=role_class,
                min_match_score=min_match_score,
                discovered_via=discovered_via,
                search=search,
                extraction_state=extraction_state,
                sort_by=sort_by,
                sort_dir=sort_dir,
                limit=limit,
                offset=offset,
            )
        except psycopg.errors.InvalidTextRepresentation as exc:
            conn.rollback()
            raise HTTPException(status_code=400, detail="Invalid filter value") from exc
    return {"items": items, "has_more": has_more, "total": total}


@router.post("/jobs/manual")
def post_manual_job(body: ManualJobCreate) -> dict:
    try:
        job_id, _was_inserted = add_job_from_url(body.url)
    except UnfetchableUrl as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with get_connection() as conn:
        job = get_job_detail(conn, job_id=job_id)
    return job


@router.post("/jobs/manual-fetch")
def post_extension_fetch(body: ExtensionFetchSubmit) -> dict:
    """Entry point for the browser extension: it parses the numeric job id
    out of the current LinkedIn tab's URL and posts the page's HTML here,
    with no job_id of its own to go on. Resolves it against whichever
    needs_manual_fetch job has that id in its stored url."""
    with get_connection() as conn:
        job_id = resolve_job_id_by_linkedin_job_id(conn, linkedin_job_id=body.linkedin_job_id)
    if job_id is None:
        raise HTTPException(
            status_code=404, detail="No job awaiting manual fetch matches this LinkedIn job id"
        )
    try:
        run_manual_extraction(job_id, body.html, source="manual_extension")
    except UnfetchableUrl as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with get_connection() as conn:
        return get_job_detail(conn, job_id=job_id)


@router.post("/jobs/{job_id}/manual-fetch")
def post_manual_fetch(job_id: str, body: ManualFetchSubmit) -> dict:
    """Needs Manual Fetch page's paste-HTML fallback on Job Detail -- the
    job_id is already known (it's that job's own page), so no resolution
    needed, unlike the extension's entry point above."""
    with get_connection() as conn:
        if get_job_detail(conn, job_id=job_id) is None:
            raise HTTPException(status_code=404, detail="Job not found")
    try:
        run_manual_extraction(job_id, body.html, source="manual_paste")
    except UnfetchableUrl as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with get_connection() as conn:
        return get_job_detail(conn, job_id=job_id)


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    with get_connection() as conn:
        job = get_job_detail(conn, job_id=job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.patch("/jobs/{job_id}/status")
def patch_job_status(job_id: str, body: StatusUpdate) -> dict:
    # No reason is required for any status, including rejected -- feedback
    # is always a separate, optional action (feedback_text here is just a
    # convenience to attach one in the same call, not a requirement).
    with get_connection() as conn:
        try:
            updated = update_job_status(conn, job_id=job_id, status=body.status)
        except psycopg.errors.InvalidTextRepresentation as exc:
            conn.rollback()
            raise HTTPException(status_code=400, detail="Invalid status value") from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Job not found")

        if body.feedback_text:
            user = get_current_user(conn)
            if user is None:
                raise HTTPException(status_code=404, detail="No user found; run db/init/02_seed.sql")
            insert_job_feedback(conn, job_id=job_id, user_id=user["id"], feedback=body.feedback_text)

        conn.commit()
    return updated


@router.post("/jobs/{job_id}/feedback")
def post_job_feedback(job_id: str, body: FeedbackCreate) -> dict:
    with get_connection() as conn:
        user = get_current_user(conn)
        if user is None:
            raise HTTPException(status_code=404, detail="No user found; run db/init/02_seed.sql")
        feedback = insert_job_feedback(
            conn, job_id=job_id, user_id=user["id"], feedback=body.feedback, rating=body.rating
        )
        conn.commit()
    return feedback


@router.patch("/jobs/bulk-status")
def patch_jobs_bulk_status(body: BulkStatusUpdate) -> dict:
    """No reason required for any status, including rejected -- same as
    the single-job version above. Scope is either an explicit id list or
    a filter snapshot, resolved to ids here (see job_selection.py)."""
    with get_connection() as conn:
        job_ids = resolve_job_ids(conn, body)
        if not job_ids:
            return {"updated": 0}
        try:
            updated = bulk_update_job_status(conn, job_ids=job_ids, status=body.status)
        except psycopg.errors.InvalidTextRepresentation as exc:
            conn.rollback()
            raise HTTPException(status_code=400, detail="Invalid status value") from exc
        conn.commit()
    return {"updated": updated}


@router.post("/jobs/bulk-feedback")
def post_jobs_bulk_feedback(body: BulkFeedbackCreate) -> dict:
    """Bulk counterpart to POST /jobs/{id}/feedback -- the rating/feedback
    half of the bulk action bar's Save (see BulkActionBar), mirroring the
    single-job Save in Job Detail: one feedback row per selected job, then
    bump any of them still 'new' to 'reviewed'."""
    if not body.feedback and body.rating is None:
        raise HTTPException(status_code=400, detail="Provide feedback text or a rating")
    with get_connection() as conn:
        job_ids = resolve_job_ids(conn, body)
        if not job_ids:
            return {"updated": 0}
        user = get_current_user(conn)
        if user is None:
            raise HTTPException(status_code=404, detail="No user found; run db/init/02_seed.sql")
        updated = bulk_insert_job_feedback(
            conn, job_ids=job_ids, user_id=user["id"], feedback=body.feedback, rating=body.rating
        )
        bulk_bump_new_to_reviewed(conn, job_ids=job_ids)
        conn.commit()
    return {"updated": updated}


@router.post("/jobs/{job_id}/repull")
def post_job_repull(job_id: str) -> dict:
    """Single-job Re-pull: re-fetches and re-extracts this job's own URL,
    then re-runs the Candidate Match Agent against the fresh content,
    synchronously (no agent_runs row -- same pattern as Manual URL add).
    Re-matching here (not just left to a separate on-demand "Re-match") is
    what stops match_score/match_rationale going stale against content a
    Re-pull just replaced -- a real case seen with a job whose first
    extraction landed on a generic careers page: the low score it got then
    silently survived a later, successful Re-pull. A failed re-match here
    doesn't fail the Re-pull itself -- extraction succeeded either way, and
    an on-demand Re-match can still be retried separately. For several
    jobs at once, use POST /api/agent-runs/job_repull instead."""
    try:
        run_job_extraction(job_id)
    except UnfetchableUrl as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        run_candidate_match(job_id)
    except Exception:
        logger.warning("Candidate Match Agent failed after Re-pull for job %s", job_id, exc_info=True)

    with get_connection() as conn:
        job = get_job_detail(conn, job_id=job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/jobs/{job_id}/rematch")
def post_job_rematch(job_id: str) -> dict:
    """Single-job Re-match: re-runs the Candidate Match Agent on this job's
    already-extracted content, synchronously, no re-fetch. For several jobs
    at once, use POST /api/agent-runs/job_rematch instead."""
    try:
        run_candidate_match(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    with get_connection() as conn:
        job = get_job_detail(conn, job_id=job_id)
    return job
