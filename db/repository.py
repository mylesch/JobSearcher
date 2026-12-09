import os
import re
from collections.abc import Iterable
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg.types.json import Json

# Query params that are purely tracking noise added by email/link-wrapping
# services (not part of a posting's identity) -- stripped so the same job
# linked from different emails still dedupes to one row. Anything else
# (e.g. Indeed's `jk`, a job board's own id param) is left alone, since it
# may be the actual identifier.
#
# This generic strip-list isn't enough for LinkedIn on its own: its emails
# add a per-send unique token (`otpToken`) to every job link, so two emails
# linking the exact same job never produce the same query string no matter
# what's stripped. LinkedIn job URLs are canonicalized by job id instead
# (see _canonicalize_linkedin_job_url below); this list is the fallback for
# everything else (and still strips what it can off LinkedIn URLs that
# don't match that pattern, as defence in depth).
_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_content",
    "utm_term",
    "trk",
    "trackingid",
    "refid",
    "midtoken",
    "midsig",
    "trk_email",
    "trkemail",
    "lipi",
    "originalsubdomain",
    "eid",
    "otptoken",
}

_LINKEDIN_JOB_ID_RE = re.compile(r"/jobs/view/(\d+)")


def _canonicalize_linkedin_job_url(parts: SplitResult) -> str | None:
    if "linkedin.com" not in parts.netloc.lower():
        return None
    match = _LINKEDIN_JOB_ID_RE.search(parts.path)
    if not match:
        return None
    return f"https://www.linkedin.com/jobs/view/{match.group(1)}/"


def normalize_job_url(url: str) -> str:
    """Canonicalize a posting URL for use as jobs.dedupe_key."""
    parts = urlsplit(url.strip())

    linkedin_url = _canonicalize_linkedin_job_url(parts)
    if linkedin_url:
        return linkedin_url

    kept_query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMS
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept_query), ""))


def get_connection() -> psycopg.Connection:
    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5433")),
        dbname=os.getenv("POSTGRES_DB", "jobsearcher"),
        user=os.getenv("POSTGRES_USER", "jobsearcher"),
        password=os.getenv("POSTGRES_PASSWORD"),
    )


def upsert_job(
    conn: psycopg.Connection,
    *,
    dedupe_key: str,
    title: str,
    company: str | None,
    location: str | None,
    url: str,
    overview: str | None,
    discovered_via: str,
    raw_data: dict,
    recommendation_id: str | None = None,
) -> tuple[str, bool]:
    """Insert a job, or touch it if dedupe_key already exists. Returns (job_id, was_inserted)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO jobs (
                recommendation_id, dedupe_key, title, company, location, url,
                overview, discovered_via, raw_data
            )
            VALUES (%(recommendation_id)s, %(dedupe_key)s, %(title)s, %(company)s, %(location)s, %(url)s,
                    %(overview)s, %(discovered_via)s, %(raw_data)s)
            ON CONFLICT (dedupe_key) DO UPDATE SET
                last_seen_at = now(),
                title = EXCLUDED.title,
                company = COALESCE(EXCLUDED.company, jobs.company),
                location = COALESCE(EXCLUDED.location, jobs.location),
                overview = COALESCE(EXCLUDED.overview, jobs.overview)
            RETURNING id, (xmax = 0) AS inserted
            """,
            {
                "recommendation_id": recommendation_id,
                "dedupe_key": dedupe_key,
                "title": title,
                "company": company,
                "location": location,
                "url": url,
                "overview": overview,
                "discovered_via": discovered_via,
                "raw_data": Json(raw_data),
            },
        )
        job_id, inserted = cur.fetchone()
    return str(job_id), inserted


def get_processed_email_ids(conn: psycopg.Connection) -> set[str]:
    """Every Gmail message id the email agent has already looked at, hit or not."""
    with conn.cursor() as cur:
        cur.execute("SELECT message_id FROM processed_emails")
        return {row[0] for row in cur.fetchall()}


def record_processed_emails(conn: psycopg.Connection, message_ids: Iterable[str]) -> None:
    """Record message ids the email agent examined this run, so future runs skip them."""
    ids = list(dict.fromkeys(mid for mid in message_ids if mid))
    if not ids:
        return
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO processed_emails (message_id) VALUES (%s) ON CONFLICT (message_id) DO NOTHING",
            [(mid,) for mid in ids],
        )


def get_current_user(conn: psycopg.Connection) -> dict | None:
    """The single seeded user (see db/init/02_seed.sql) -- no auth/multi-user yet."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, email, display_name, analysis_instructions
            FROM users
            ORDER BY created_at
            LIMIT 1
            """
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "id": str(row[0]),
            "email": row[1],
            "display_name": row[2],
            "analysis_instructions": row[3],
        }


def update_analysis_instructions(conn: psycopg.Connection, *, user_id: str, instructions: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET analysis_instructions = %s WHERE id = %s",
            (instructions, user_id),
        )


def list_candidate_documents(conn: psycopg.Connection, *, user_id: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, doc_type, title, file_name, mime_type, source_url, uploaded_at
            FROM candidate_documents
            WHERE user_id = %s
            ORDER BY uploaded_at DESC
            """,
            (user_id,),
        )
        return [
            {
                "id": str(row[0]),
                "doc_type": row[1],
                "title": row[2],
                "file_name": row[3],
                "mime_type": row[4],
                "source_url": row[5],
                "uploaded_at": row[6].isoformat(),
            }
            for row in cur.fetchall()
        ]


def insert_candidate_document(
    conn: psycopg.Connection,
    *,
    user_id: str,
    doc_type: str,
    title: str | None,
    content: str,
    file_name: str | None,
    mime_type: str | None,
    file_data: bytes | None,
) -> str:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO candidate_documents (
                user_id, doc_type, title, content, file_name, mime_type, file_data
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (user_id, doc_type, title, content, file_name, mime_type, file_data),
        )
        return str(cur.fetchone()[0])


def get_candidate_document_file(conn: psycopg.Connection, *, document_id: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT file_name, mime_type, file_data
            FROM candidate_documents
            WHERE id = %s
            """,
            (document_id,),
        )
        row = cur.fetchone()
        if row is None or row[2] is None:
            return None
        return {"file_name": row[0], "mime_type": row[1], "file_data": bytes(row[2])}


def get_latest_recommendation(conn: psycopg.Connection, *, user_id: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT target_roles, location, radius_miles, include_remote, include_hybrid,
                   notes, generated_at
            FROM candidate_recommendations
            WHERE user_id = %s
            ORDER BY generated_at DESC
            LIMIT 1
            """,
            (user_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "target_roles": row[0],
            "location": row[1],
            "radius_miles": row[2],
            "include_remote": row[3],
            "include_hybrid": row[4],
            "notes": row[5],
            "generated_at": row[6].isoformat(),
        }


def record_sighting(
    conn: psycopg.Connection,
    *,
    job_id: str,
    channel: str,
    source_ref: str | None,
    raw_payload: dict,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO job_sightings (job_id, channel, source_ref, raw_payload)
            VALUES (%s, %s, %s, %s)
            """,
            (job_id, channel, source_ref, Json(raw_payload)),
        )
