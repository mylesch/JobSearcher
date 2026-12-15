from fastapi import HTTPException
from pydantic import BaseModel

from db.repository import list_job_ids


class JobFilterSpec(BaseModel):
    """Same filters as GET /api/jobs, for resolving a Jobs page "select all
    matching the current filters" bulk action -- see docs/ui-design.md."""

    status: list[str] | None = None
    role_class: str | None = None
    min_match_score: float | None = None
    discovered_via: str | None = None
    search: str | None = None
    extraction_state: str | None = None


class JobSelection(BaseModel):
    """Either an explicit id list (checkboxes picked individually) or a
    filter snapshot ("select all matching filters", including jobs not yet
    scrolled into view) -- exactly one of the two should be given."""

    job_ids: list[str] | None = None
    filters: JobFilterSpec | None = None


def resolve_job_ids(conn, selection: JobSelection) -> list[str]:
    if selection.job_ids:
        return selection.job_ids
    if selection.filters:
        f = selection.filters
        return list_job_ids(
            conn,
            statuses=f.status,
            role_class=f.role_class,
            min_match_score=f.min_match_score,
            discovered_via=f.discovered_via,
            search=f.search,
            extraction_state=f.extraction_state,
        )
    raise HTTPException(status_code=400, detail="Provide job_ids or filters")
