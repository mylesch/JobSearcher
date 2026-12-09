from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from db.repository import (
    get_candidate_document_file,
    get_connection,
    get_current_user,
    get_latest_recommendation,
    get_search_drafts,
    insert_candidate_document,
    list_candidate_documents,
    update_candidate_preferences,
    update_recommendation_searches,
    update_search_draft,
)

from ..text_extraction import UnsupportedDocumentType, extract_text

router = APIRouter(prefix="/api", tags=["candidate"])

# Structured inputs to the Candidate Analysis Agent -- location and
# employment_types get baked into its generated keyword phrasing, see
# agents/candidate_analysis_agent.py.
_EMPLOYMENT_TYPES = {"remote", "hybrid", "onsite"}

# Matches recommendation_keywords.channel (the keyword_channel enum).
_CHANNELS = {"email", "web_search"}


class PreferencesBody(BaseModel):
    instructions: str | None = None
    location: str | None = None
    employment_types: list[str] = []


class SearchesBody(BaseModel):
    email: list[str] = []
    web_search: list[str] = []


class SearchDraftBody(BaseModel):
    channel: str
    keywords: list[str] = []


def _require_current_user(conn) -> dict:
    user = get_current_user(conn)
    if user is None:
        raise HTTPException(status_code=404, detail="No user found; run db/init/02_seed.sql")
    return user


@router.get("/candidate-profile")
def get_candidate_profile() -> dict:
    with get_connection() as conn:
        user = _require_current_user(conn)
        documents = list_candidate_documents(conn, user_id=user["id"])
        recommendation = get_latest_recommendation(conn, user_id=user["id"])
        drafts = get_search_drafts(conn, user_id=user["id"])
    return {"user": user, "documents": documents, "recommendation": recommendation, "drafts": drafts}


@router.put("/candidate-profile/searches")
def put_searches(body: SearchesBody) -> dict:
    with get_connection() as conn:
        user = _require_current_user(conn)
        update_recommendation_searches(
            conn, user_id=user["id"], keywords={"email": body.email, "web_search": body.web_search}
        )
        conn.commit()
        recommendation = get_latest_recommendation(conn, user_id=user["id"])
    return recommendation


@router.patch("/candidate-profile/search-draft")
def patch_search_draft(body: SearchDraftBody) -> dict:
    if body.channel not in _CHANNELS:
        raise HTTPException(status_code=400, detail=f"Invalid channel: {body.channel!r}")

    with get_connection() as conn:
        user = _require_current_user(conn)
        update_search_draft(conn, user_id=user["id"], channel=body.channel, keywords=body.keywords)
        conn.commit()
    return {"status": "ok"}


@router.put("/candidate-profile/preferences")
def put_preferences(body: PreferencesBody) -> dict:
    invalid = set(body.employment_types) - _EMPLOYMENT_TYPES
    if invalid:
        raise HTTPException(status_code=400, detail=f"Invalid employment type(s): {sorted(invalid)}")

    with get_connection() as conn:
        user = _require_current_user(conn)
        update_candidate_preferences(
            conn,
            user_id=user["id"],
            instructions=body.instructions,
            location=body.location,
            employment_types=body.employment_types,
        )
        conn.commit()
    return {"status": "ok"}


@router.post("/candidate-documents")
async def upload_candidate_document(
    doc_type: str = Form(...),
    title: str | None = Form(None),
    file: UploadFile = File(...),
) -> dict:
    file_bytes = await file.read()
    try:
        content = extract_text(
            file_bytes=file_bytes,
            mime_type=file.content_type or "",
            file_name=file.filename or "",
        )
    except UnsupportedDocumentType as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with get_connection() as conn:
        user = _require_current_user(conn)
        document_id = insert_candidate_document(
            conn,
            user_id=user["id"],
            doc_type=doc_type,
            title=title,
            content=content,
            file_name=file.filename,
            mime_type=file.content_type,
            file_data=file_bytes,
        )
        conn.commit()
    return {"id": document_id}


@router.get("/candidate-documents/{document_id}/download")
def download_candidate_document(document_id: str) -> Response:
    with get_connection() as conn:
        document = get_candidate_document_file(conn, document_id=document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return Response(
        content=document["file_data"],
        media_type=document["mime_type"] or "application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{document["file_name"] or "document"}"'},
    )
