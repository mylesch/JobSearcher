from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from db.repository import (
    get_candidate_document_file,
    get_connection,
    get_current_user,
    get_latest_recommendation,
    insert_candidate_document,
    list_candidate_documents,
    update_analysis_instructions,
)

from ..text_extraction import UnsupportedDocumentType, extract_text

router = APIRouter(prefix="/api", tags=["candidate"])


class InstructionsBody(BaseModel):
    instructions: str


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
    return {"user": user, "documents": documents, "recommendation": recommendation}


@router.put("/candidate-profile/instructions")
def put_instructions(body: InstructionsBody) -> dict:
    with get_connection() as conn:
        user = _require_current_user(conn)
        update_analysis_instructions(conn, user_id=user["id"], instructions=body.instructions)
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
