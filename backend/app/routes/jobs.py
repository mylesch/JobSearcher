import psycopg
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from agents.manual_job_agent import UnfetchableUrl, add_job_from_url
from db.repository import (
    get_connection,
    get_current_user,
    get_job_detail,
    insert_job_feedback,
    list_jobs,
    update_job_status,
)

router = APIRouter(prefix="/api", tags=["jobs"])


class StatusUpdate(BaseModel):
    status: str
    feedback_text: str | None = None


class FeedbackCreate(BaseModel):
    feedback: str
    rating: int | None = None


class ManualJobCreate(BaseModel):
    url: str


@router.get("/jobs")
def get_jobs(
    status: list[str] | None = Query(None),
    role_class: str | None = Query(None),
    min_match_score: float | None = Query(None),
    discovered_via: str | None = Query(None),
    search: str | None = Query(None),
    sort: str = Query("match_score", pattern="^(match_score|first_seen_at)$"),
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
                sort=sort,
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


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    with get_connection() as conn:
        job = get_job_detail(conn, job_id=job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.patch("/jobs/{job_id}/status")
def patch_job_status(job_id: str, body: StatusUpdate) -> dict:
    if body.status == "rejected" and not body.feedback_text:
        raise HTTPException(status_code=400, detail="A reason is required when rejecting a job")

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
