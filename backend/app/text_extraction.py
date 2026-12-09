import io

import docx
from pypdf import PdfReader


class UnsupportedDocumentType(Exception):
    pass


def extract_text(*, file_bytes: bytes, mime_type: str, file_name: str) -> str:
    """Plain text for the Candidate Analysis Agent to read, from an uploaded file."""
    name = file_name.lower()

    if mime_type == "application/pdf" or name.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(file_bytes))
        return "\n\n".join(page.extract_text() or "" for page in reader.pages).strip()

    if (
        mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        or name.endswith(".docx")
    ):
        document = docx.Document(io.BytesIO(file_bytes))
        return "\n".join(p.text for p in document.paragraphs).strip()

    if mime_type == "text/plain" or name.endswith(".txt"):
        return file_bytes.decode("utf-8", errors="replace").strip()

    raise UnsupportedDocumentType(
        f"Unsupported file type ({mime_type or name}); upload a PDF, Word (.docx), or plain text file."
    )
