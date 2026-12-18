import os
import re
from collections.abc import Iterable
from datetime import datetime
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg.types.json import Json


def _strip_nul(value: str | None) -> str | None:
    """Postgres text columns reject NUL (0x00) bytes outright -- a whole
    UPDATE fails, persisting nothing, if even one field has one. A garbled
    page fetch (e.g. a binary/PDF response misread as HTML) is the
    realistic source, not anything a well-formed job posting would ever
    contain, so dropping the byte is safe rather than lossy in practice."""
    return value.replace("\x00", "") if value else value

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


def get_job_fetch_context(conn: psycopg.Connection, *, job_id: str) -> dict | None:
    """What the Job Extraction Agent needs to (re-)fetch a job: its URL,
    plus the title/company already on the row (set by the Job Matcher at
    persist time) -- these seed the ATS/Tavily fallback tiers, which run
    before any page is actually fetched."""
    with conn.cursor() as cur:
        cur.execute("SELECT url, title, company FROM jobs WHERE id = %s", (job_id,))
        row = cur.fetchone()
        if row is None:
            return None
        return {"url": row[0], "title": row[1], "company": row[2]}


def mark_job_needs_manual_fetch(conn: psycopg.Connection, *, job_id: str, note: str) -> None:
    """Flags a job as having exhausted every automated fetch tier -- surfaced
    on the Needs Manual Fetch page. Any later successful extraction (any
    tier/source) clears this again via save_job_extraction."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE jobs
            SET extraction_state = 'needs_manual_fetch',
                extraction_note = %(note)s,
                extraction_failed_at = now()
            WHERE id = %(job_id)s
            """,
            {"job_id": job_id, "note": note},
        )


def resolve_job_id_by_linkedin_job_id(conn: psycopg.Connection, *, linkedin_job_id: str) -> str | None:
    """Matches the numeric id the browser extension parses out of a LinkedIn
    job page's URL against a job currently flagged needs_manual_fetch.
    Anchored regex, not a bare substring match, so job id "123" can't
    false-positive against a URL containing ".../jobs/view/4123/"."""
    with conn.cursor() as cur:
        cur.execute(
            r"""
            SELECT id FROM jobs
            WHERE extraction_state = 'needs_manual_fetch'
              AND url ~ ('/jobs/view/' || %(linkedin_job_id)s || '(/|\?|$)')
            LIMIT 1
            """,
            {"linkedin_job_id": linkedin_job_id},
        )
        row = cur.fetchone()
        return str(row[0]) if row else None


def _replace_job_skills(conn: psycopg.Connection, *, job_id: str, skills: list[dict]) -> None:
    """Merges a freshly extracted skill list into job_skills, keyed by
    normalized skill text, rather than replacing the table wholesale -- a
    row whose skill text already exists keeps its match_status/match_notes
    from the last Candidate Match run; a genuinely new skill starts
    unmatched; a skill no longer present is deleted. See the design note
    in docs/database-schema.md."""
    skills = [{**s, "skill": _strip_nul(s["skill"])} for s in skills]
    with conn.cursor() as cur:
        cur.execute("SELECT id, skill FROM job_skills WHERE job_id = %s", (job_id,))
        existing_by_text = {text.strip().lower(): row_id for row_id, text in cur.fetchall()}

        new_texts = {s["skill"].strip().lower() for s in skills}
        stale_ids = [row_id for text, row_id in existing_by_text.items() if text not in new_texts]
        if stale_ids:
            cur.execute("DELETE FROM job_skills WHERE id = ANY(%s)", (stale_ids,))

        for s in skills:
            text_key = s["skill"].strip().lower()
            if text_key in existing_by_text:
                cur.execute(
                    "UPDATE job_skills SET skill = %s, kind = %s::skill_kind WHERE id = %s",
                    (s["skill"], s["kind"], existing_by_text[text_key]),
                )
            else:
                cur.execute(
                    "INSERT INTO job_skills (job_id, skill, kind) VALUES (%s, %s, %s::skill_kind)",
                    (job_id, s["skill"], s["kind"]),
                )


def save_job_extraction(
    conn: psycopg.Connection,
    *,
    job_id: str,
    title: str | None,
    company: str | None,
    location: str | None,
    overview: str | None,
    salary: str | None,
    responsibilities: str | None,
    requirements: str | None,
    role_class: str | None,
    availability_status: str,
    availability_note: str | None,
    full_text: str,
    skills: list[dict],
    extraction_source: str,
    extraction_source_url: str | None = None,
) -> None:
    """Persists the Job Extraction Agent's output (initial pull, or a later
    "Re-pull"). title/company/location only overwrite what's already there
    when the page actually gave a value -- a prior search-snippet-derived
    value isn't blanked out just because the full page didn't repeat it.
    Any successful call -- from any fetch tier -- resets extraction_state
    to 'ok' and clears extraction_note/extraction_failed_at, so a job
    flagged needs_manual_fetch is automatically un-flagged the next time
    extraction succeeds, whether that's a new tier working or a manual
    submission.

    A posting found 'closed' also auto-archives the job's own status --
    but only out of 'new'/'reviewed': once the candidate has already acted
    on it ('applied'/'rejected'), a listing closing later shouldn't quietly
    overwrite that decision, and 'archived' is left alone as a no-op."""
    title = _strip_nul(title)
    company = _strip_nul(company)
    location = _strip_nul(location)
    overview = _strip_nul(overview)
    salary = _strip_nul(salary)
    responsibilities = _strip_nul(responsibilities)
    requirements = _strip_nul(requirements)
    availability_note = _strip_nul(availability_note)
    full_text = _strip_nul(full_text)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE jobs
            SET title = COALESCE(%(title)s, title),
                company = COALESCE(%(company)s, company),
                location = COALESCE(%(location)s, location),
                overview = COALESCE(%(overview)s, overview),
                salary = %(salary)s,
                responsibilities = %(responsibilities)s,
                requirements = %(requirements)s,
                role_class = %(role_class)s,
                availability_status = %(availability_status)s::job_availability,
                availability_note = %(availability_note)s,
                full_text = %(full_text)s,
                extraction_source = %(extraction_source)s::job_extraction_source,
                extraction_source_url = %(extraction_source_url)s,
                extraction_state = 'ok',
                extraction_note = NULL,
                extraction_failed_at = NULL,
                extracted_at = now(),
                status = CASE
                    WHEN %(availability_status)s = 'closed' AND status IN ('new', 'reviewed')
                    THEN 'archived'::job_status
                    ELSE status
                END
            WHERE id = %(job_id)s
            """,
            {
                "job_id": job_id,
                "title": title,
                "company": company,
                "location": location,
                "overview": overview,
                "salary": salary,
                "responsibilities": responsibilities,
                "requirements": requirements,
                "role_class": role_class,
                "availability_status": availability_status,
                "availability_note": availability_note,
                "full_text": full_text,
                "extraction_source": extraction_source,
                "extraction_source_url": extraction_source_url,
            },
        )
    _replace_job_skills(conn, job_id=job_id, skills=skills)


def get_job_for_match(conn: psycopg.Connection, *, job_id: str) -> dict | None:
    """What the Candidate Match Agent needs about one job: its extracted
    content, its skills list (to annotate), and its own feedback history
    (guidance for this run, per docs/database-schema.md)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT title, company, location, overview, responsibilities, requirements, full_text
            FROM jobs WHERE id = %s
            """,
            (job_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        job = {
            "title": row[0],
            "company": row[1],
            "location": row[2],
            "overview": row[3],
            "responsibilities": row[4],
            "requirements": row[5],
            "full_text": row[6],
        }

        cur.execute(
            "SELECT id, skill, kind FROM job_skills WHERE job_id = %s ORDER BY kind, created_at",
            (job_id,),
        )
        job["skills"] = [{"id": str(r[0]), "skill": r[1], "kind": r[2]} for r in cur.fetchall()]

        cur.execute(
            "SELECT feedback, rating FROM job_feedback WHERE job_id = %s ORDER BY created_at",
            (job_id,),
        )
        job["feedback"] = [{"feedback": r[0], "rating": r[1]} for r in cur.fetchall()]

    return job


def save_job_match(
    conn: psycopg.Connection,
    *,
    job_id: str,
    match_score: float,
    match_rationale: str,
    skill_matches: list[dict],
) -> None:
    """skill_matches: [{"id": <job_skills.id>, "match_status": ..., "match_notes": ...}, ...]."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET match_score = %s, match_rationale = %s, analyzed_at = now() WHERE id = %s",
            (match_score, match_rationale, job_id),
        )
        for sm in skill_matches:
            cur.execute(
                "UPDATE job_skills SET match_status = %s::skill_match_status, match_notes = %s WHERE id = %s",
                (sm["match_status"], sm.get("match_notes"), sm["id"]),
            )


def get_rated_jobs_for_calibration(
    conn: psycopg.Connection, *, exclude_job_id: str, limit: int = 15
) -> list[dict]:
    """Previously-rated jobs (title, required skills, the candidate's latest
    rating, and every feedback note on that job) for the Candidate Match
    Agent to use as in-context calibration -- how this candidate has
    reacted to similar jobs before, not ground truth. N+1 queries, but
    bounded by `limit` and run at single-user scale, so simplicity wins
    over a single fancier join."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT job_id, MAX(created_at) AS latest
            FROM job_feedback
            WHERE rating IS NOT NULL AND job_id != %s
            GROUP BY job_id
            ORDER BY latest DESC
            LIMIT %s
            """,
            (exclude_job_id, limit),
        )
        job_ids = [row[0] for row in cur.fetchall()]
        if not job_ids:
            return []

        results = []
        for jid in job_ids:
            cur.execute("SELECT title FROM jobs WHERE id = %s", (jid,))
            title = cur.fetchone()[0]
            cur.execute(
                "SELECT skill FROM job_skills WHERE job_id = %s AND kind = 'required'", (jid,)
            )
            required_skills = [r[0] for r in cur.fetchall()]
            cur.execute(
                """
                SELECT rating FROM job_feedback WHERE job_id = %s AND rating IS NOT NULL
                ORDER BY created_at DESC LIMIT 1
                """,
                (jid,),
            )
            rating = cur.fetchone()[0]
            cur.execute("SELECT feedback FROM job_feedback WHERE job_id = %s ORDER BY created_at", (jid,))
            feedback_notes = [r[0] for r in cur.fetchall()]
            results.append(
                {
                    "title": title,
                    "required_skills": required_skills,
                    "rating": rating,
                    "feedback_notes": feedback_notes,
                }
            )
        return results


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


def _parse_enum_array(value) -> list[str]:
    """psycopg doesn't know how to decode a custom enum[] type's wire format, so a column of
    this type comes back as the raw Postgres array literal (e.g. "{remote,hybrid}"), not a
    Python list -- parse it by hand. Safe for this app's enum arrays specifically, since their
    values are plain words with no commas/braces/quoting to worry about."""
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    text = value.strip()
    if text in ("{}", ""):
        return []
    return text.strip("{}").split(",")


def get_current_user(conn: psycopg.Connection) -> dict | None:
    """The single seeded user (see db/init/02_seed.sql) -- no auth/multi-user yet."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, email, display_name, analysis_instructions, location, employment_types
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
            "location": row[4],
            "employment_types": _parse_enum_array(row[5]),
        }


def update_candidate_preferences(
    conn: psycopg.Connection,
    *,
    user_id: str,
    instructions: str,
    location: str | None,
    employment_types: list[str],
) -> None:
    """Structured inputs to the Candidate Analysis Agent (location, employment_types) plus the
    free-text analysis_instructions -- all edited together on the Candidate Profile page."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE users
            SET analysis_instructions = %s, location = %s, employment_types = %s::employment_type[]
            WHERE id = %s
            """,
            (instructions, location, employment_types, user_id),
        )


def get_candidate_documents_content(conn: psycopg.Connection, *, user_id: str) -> list[dict]:
    """Full document content for the Candidate Analysis Agent -- unlike
    list_candidate_documents (the Candidate Profile page's metadata-only listing), this
    includes the extracted text the agent actually reads."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT doc_type, title, content
            FROM candidate_documents
            WHERE user_id = %s
            ORDER BY uploaded_at DESC
            """,
            (user_id,),
        )
        return [{"doc_type": row[0], "title": row[1], "content": row[2]} for row in cur.fetchall()]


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
    """Latest search keyword recommendation -- not a job recommendation, see
    docs/database-schema.md -- with its keywords split by channel."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, notes, generated_at
            FROM keyword_recommendations
            WHERE user_id = %s
            ORDER BY generated_at DESC
            LIMIT 1
            """,
            (user_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        recommendation_id, notes, generated_at = row

        cur.execute(
            """
            SELECT channel, keyword
            FROM recommendation_keywords
            WHERE recommendation_id = %s
            ORDER BY created_at
            """,
            (recommendation_id,),
        )
        keywords: dict[str, list[str]] = {"email": [], "web_search": []}
        for channel, keyword in cur.fetchall():
            keywords[channel].append(keyword)

        return {
            "id": str(recommendation_id),
            "notes": notes,
            "generated_at": generated_at.isoformat(),
            "keywords": keywords,
        }


def save_keyword_recommendation(
    conn: psycopg.Connection,
    *,
    user_id: str,
    notes: str | None,
    keywords: dict[str, list[str]],
) -> str:
    """Insert a new search keyword recommendation, replacing the previous one
    for every reader of "the latest" (the previous row/keywords aren't
    deleted, just no longer latest). `keywords` maps channel ("email" /
    "web_search") to its list of suggested keywords."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO keyword_recommendations (user_id, notes) VALUES (%s, %s) RETURNING id",
            (user_id, notes),
        )
        recommendation_id = cur.fetchone()[0]

        rows = [
            (recommendation_id, channel, keyword)
            for channel, channel_keywords in keywords.items()
            for keyword in channel_keywords
        ]
        if rows:
            cur.executemany(
                """
                INSERT INTO recommendation_keywords (recommendation_id, channel, keyword)
                VALUES (%s, %s, %s)
                """,
                rows,
            )
    return str(recommendation_id)


def update_recommendation_searches(
    conn: psycopg.Connection, *, user_id: str, keywords: dict[str, list[str]]
) -> str:
    """Direct edit of the latest recommendation's searches from the
    Candidate Profile page -- updates recommendation_keywords in place
    rather than inserting a new keyword_recommendations row, since this is
    a user edit, not a fresh agent-generated recommendation. Creates an
    (empty-notes) recommendation row first if the user doesn't have one
    yet. `keywords` maps channel ("email" / "web_search") to its full
    replacement list."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM keyword_recommendations WHERE user_id = %s ORDER BY generated_at DESC LIMIT 1",
            (user_id,),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute(
                "INSERT INTO keyword_recommendations (user_id, notes) VALUES (%s, NULL) RETURNING id",
                (user_id,),
            )
            recommendation_id = cur.fetchone()[0]
        else:
            recommendation_id = row[0]
            cur.execute(
                "DELETE FROM recommendation_keywords WHERE recommendation_id = %s", (recommendation_id,)
            )

        rows = [
            (recommendation_id, channel, keyword)
            for channel, channel_keywords in keywords.items()
            for keyword in channel_keywords
        ]
        if rows:
            cur.executemany(
                """
                INSERT INTO recommendation_keywords (recommendation_id, channel, keyword)
                VALUES (%s, %s, %s)
                """,
                rows,
            )
    return str(recommendation_id)


def get_search_drafts(conn: psycopg.Connection, *, user_id: str) -> dict:
    """The Add Jobs tabs' own remembered search-box contents (see
    users.draft_email_keywords / draft_web_search_keywords) -- None per
    channel means that tab has never been customized, so it should keep
    following the latest suggestion instead."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT draft_email_keywords, draft_web_search_keywords FROM users WHERE id = %s",
            (user_id,),
        )
        row = cur.fetchone()
        return {"email": row[0], "web_search": row[1]}


def update_search_draft(conn: psycopg.Connection, *, user_id: str, channel: str, keywords: list[str]) -> None:
    """Persists one Add Jobs tab's current box contents so they survive a
    reload/navigation without needing a search run. `channel` is already
    validated by the caller (route)."""
    column = "draft_email_keywords" if channel == "email" else "draft_web_search_keywords"
    with conn.cursor() as cur:
        cur.execute(f"UPDATE users SET {column} = %s WHERE id = %s", (Json(keywords), user_id))


# Most recent job_feedback.rating that isn't null -- the candidate's
# "current rating" for a job, per docs/database-schema.md (a column of its
# own would duplicate what feedback already models as a history). Split
# into a bare expression and an aliased one so the same subquery can also
# be used as a sort key (see _SORTABLE_COLUMNS) without repeating it.
_CURRENT_RATING_EXPR = """(
    SELECT f.rating FROM job_feedback f
    WHERE f.job_id = jobs.id AND f.rating IS NOT NULL
    ORDER BY f.created_at DESC LIMIT 1
)"""
_CURRENT_RATING_SELECT = f"{_CURRENT_RATING_EXPR} AS current_rating"


def _jobs_where(
    *,
    statuses: list[str] | None,
    role_class: str | None,
    min_match_score: float | None,
    discovered_via: str | None,
    search: str | None,
    extraction_state: str | None = None,
) -> tuple[str, dict]:
    """Shared WHERE-clause builder for list_jobs and list_job_ids (the
    latter used to resolve a Jobs page "select all matching filters" bulk
    action to a concrete id list)."""
    where = []
    params: dict = {}

    if statuses:
        where.append("status = ANY(%(statuses)s)")
        params["statuses"] = statuses
    if role_class:
        where.append("role_class = %(role_class)s")
        params["role_class"] = role_class
    if min_match_score is not None:
        where.append("match_score >= %(min_match_score)s")
        params["min_match_score"] = min_match_score
    if discovered_via:
        where.append("discovered_via = %(discovered_via)s")
        params["discovered_via"] = discovered_via
    if search:
        where.append("(title ILIKE %(search)s OR company ILIKE %(search)s)")
        params["search"] = f"%{search}%"
    if extraction_state:
        where.append("extraction_state = %(extraction_state)s")
        params["extraction_state"] = extraction_state

    where_clause = f"WHERE {' AND '.join(where)}" if where else ""
    return where_clause, params


# Maps a Job List column (what the UI lets you click to sort by) to its
# real column -- never built from the raw query param directly, since this
# goes straight into the SQL text rather than a bound parameter.
_SORTABLE_COLUMNS = {
    "title": "title",
    "company": "company",
    "location": "location",
    "match_score": "match_score",
    "status": "status",
    "discovered_via": "discovered_via",
    "first_seen_at": "first_seen_at",
    "current_rating": _CURRENT_RATING_EXPR,
}


def list_jobs(
    conn: psycopg.Connection,
    *,
    statuses: list[str] | None = None,
    role_class: str | None = None,
    min_match_score: float | None = None,
    discovered_via: str | None = None,
    search: str | None = None,
    extraction_state: str | None = None,
    sort_by: str = "match_score",
    sort_dir: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict], bool, int]:
    """Job List page's feed. Returns (rows, has_more, total_matching)."""
    where_clause, params = _jobs_where(
        statuses=statuses,
        role_class=role_class,
        min_match_score=min_match_score,
        discovered_via=discovered_via,
        search=search,
        extraction_state=extraction_state,
    )
    order_column = _SORTABLE_COLUMNS.get(sort_by, "match_score")
    order_dir = "ASC" if sort_dir == "asc" else "DESC"

    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT id, title, company, location, match_score, status,
                   discovered_via, first_seen_at, availability_status,
                   {_CURRENT_RATING_SELECT}, salary, extraction_state, extraction_note
            FROM jobs
            {where_clause}
            ORDER BY {order_column} {order_dir} NULLS LAST, id
            LIMIT %(limit)s OFFSET %(offset)s
            """,
            {**params, "limit": limit + 1, "offset": offset},
        )
        rows = cur.fetchall()

        cur.execute(
            f"SELECT count(*) FROM jobs {where_clause}",
            params,
        )
        total = cur.fetchone()[0]

    has_more = len(rows) > limit
    rows = rows[:limit]
    return (
        [
            {
                "id": str(row[0]),
                "title": row[1],
                "company": row[2],
                "location": row[3],
                "match_score": float(row[4]) if row[4] is not None else None,
                "status": row[5],
                "discovered_via": row[6],
                "first_seen_at": row[7].isoformat(),
                "availability_status": row[8],
                "current_rating": row[9],
                "salary": row[10],
                "extraction_state": row[11],
                "extraction_note": row[12],
            }
            for row in rows
        ],
        has_more,
        total,
    )


def list_job_ids(
    conn: psycopg.Connection,
    *,
    statuses: list[str] | None = None,
    role_class: str | None = None,
    min_match_score: float | None = None,
    discovered_via: str | None = None,
    search: str | None = None,
    extraction_state: str | None = None,
) -> list[str]:
    """Every job id matching these filters, with no limit/offset -- resolves
    a Jobs page "select all matching filters" bulk action to a concrete,
    snapshotted id list (stored as agent_runs.target_job_ids), including
    jobs not yet scrolled into view."""
    where_clause, params = _jobs_where(
        statuses=statuses,
        role_class=role_class,
        min_match_score=min_match_score,
        discovered_via=discovered_via,
        search=search,
        extraction_state=extraction_state,
    )
    with conn.cursor() as cur:
        cur.execute(f"SELECT id FROM jobs {where_clause}", params)
        return [str(row[0]) for row in cur.fetchall()]


def get_jobs_by_ids(conn: psycopg.Connection, *, job_ids: list[str]) -> list[dict]:
    """Same row shape as list_jobs, for showing a bulk Re-pull/Re-match run's
    results. Those runs don't create job_sightings rows (no new "finding"
    event happened), so list_jobs_for_agent_run's sightings-based lookup
    doesn't apply -- the run's own target_job_ids is the scope instead."""
    if not job_ids:
        return []
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT id, title, company, location, match_score, status,
                   discovered_via, first_seen_at, availability_status,
                   {_CURRENT_RATING_SELECT}, salary, extraction_state, extraction_note
            FROM jobs
            WHERE id = ANY(%s)
            ORDER BY first_seen_at DESC
            """,
            (job_ids,),
        )
        return [
            {
                "id": str(row[0]),
                "title": row[1],
                "company": row[2],
                "location": row[3],
                "match_score": float(row[4]) if row[4] is not None else None,
                "status": row[5],
                "discovered_via": row[6],
                "first_seen_at": row[7].isoformat(),
                "availability_status": row[8],
                "current_rating": row[9],
                "salary": row[10],
                "extraction_state": row[11],
                "extraction_note": row[12],
            }
            for row in cur.fetchall()
        ]


def bulk_update_job_status(conn: psycopg.Connection, *, job_ids: list[str], status: str) -> int:
    """No feedback/reason required for any status, including rejected --
    feedback is always a separate, optional action. Returns the number of
    rows actually updated."""
    with conn.cursor() as cur:
        cur.execute("UPDATE jobs SET status = %s WHERE id = ANY(%s)", (status, job_ids))
        return cur.rowcount


def update_job_status(conn: psycopg.Connection, *, job_id: str, status: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET status = %s WHERE id = %s RETURNING id, status",
            (status, job_id),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {"id": str(row[0]), "status": row[1]}


def insert_job_feedback(
    conn: psycopg.Connection,
    *,
    job_id: str,
    user_id: str,
    feedback: str,
    rating: int | None = None,
) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO job_feedback (job_id, user_id, feedback, rating)
            VALUES (%s, %s, %s, %s)
            RETURNING id, feedback, rating, created_at
            """,
            (job_id, user_id, feedback, rating),
        )
        row = cur.fetchone()
        return {
            "id": str(row[0]),
            "feedback": row[1],
            "rating": row[2],
            "created_at": row[3].isoformat(),
        }


def bulk_insert_job_feedback(
    conn: psycopg.Connection,
    *,
    job_ids: list[str],
    user_id: str,
    feedback: str,
    rating: int | None = None,
) -> int:
    """Bulk counterpart to insert_job_feedback -- one job_feedback row per
    selected job, same free-text note + optional 1-5 rating attached to
    each. Returns the number of jobs it was recorded against."""
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO job_feedback (job_id, user_id, feedback, rating) VALUES (%s, %s, %s, %s)",
            [(job_id, user_id, feedback, rating) for job_id in job_ids],
        )
    return len(job_ids)


def bulk_bump_new_to_reviewed(conn: psycopg.Connection, *, job_ids: list[str]) -> int:
    """Leaving feedback via the bulk action bar is itself the act of
    reviewing those jobs -- bump any of the selected jobs still 'new' to
    'reviewed', same reasoning as the single-job Save in Job Detail (see
    JobDetailContent's handleSave). Jobs already past 'new' are untouched."""
    with conn.cursor() as cur:
        cur.execute("UPDATE jobs SET status = 'reviewed' WHERE id = ANY(%s) AND status = 'new'", (job_ids,))
        return cur.rowcount


def get_job_detail(conn: psycopg.Connection, *, job_id: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT id, title, company, location, url, overview, salary, responsibilities,
                   requirements, full_text, role_class, availability_status,
                   availability_note, match_score, match_rationale, status,
                   discovered_via, first_seen_at, last_seen_at, extracted_at, analyzed_at,
                   extraction_state, extraction_source, extraction_note, extraction_failed_at,
                   extraction_source_url, {_CURRENT_RATING_SELECT}
            FROM jobs
            WHERE id = %s
            """,
            (job_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        job = {
            "id": str(row[0]),
            "title": row[1],
            "company": row[2],
            "location": row[3],
            "url": row[4],
            "overview": row[5],
            "salary": row[6],
            "responsibilities": row[7],
            "requirements": row[8],
            "full_text": row[9],
            "role_class": row[10],
            "availability_status": row[11],
            "availability_note": row[12],
            "match_score": float(row[13]) if row[13] is not None else None,
            "match_rationale": row[14],
            "status": row[15],
            "discovered_via": row[16],
            "first_seen_at": row[17].isoformat(),
            "last_seen_at": row[18].isoformat(),
            "extracted_at": row[19].isoformat() if row[19] else None,
            "analyzed_at": row[20].isoformat() if row[20] else None,
            "extraction_state": row[21],
            "extraction_source": row[22],
            "extraction_note": row[23],
            "extraction_failed_at": row[24].isoformat() if row[24] else None,
            "extraction_source_url": row[25],
            "current_rating": row[26],
        }

        cur.execute(
            """
            SELECT skill, kind, match_status, match_notes
            FROM job_skills
            WHERE job_id = %s
            ORDER BY kind, created_at
            """,
            (job_id,),
        )
        job["skills"] = [
            {"skill": r[0], "kind": r[1], "match_status": r[2], "match_notes": r[3]}
            for r in cur.fetchall()
        ]

        cur.execute(
            """
            SELECT channel, source_ref, source_dated_at, seen_at
            FROM job_sightings
            WHERE job_id = %s
            ORDER BY seen_at DESC
            """,
            (job_id,),
        )
        job["sightings"] = [
            {
                "channel": r[0],
                "source_ref": r[1],
                "source_dated_at": r[2].isoformat() if r[2] else None,
                "seen_at": r[3].isoformat(),
            }
            for r in cur.fetchall()
        ]

        cur.execute(
            """
            SELECT id, feedback, rating, created_at
            FROM job_feedback
            WHERE job_id = %s
            ORDER BY created_at
            """,
            (job_id,),
        )
        job["feedback"] = [
            {"id": str(r[0]), "feedback": r[1], "rating": r[2], "created_at": r[3].isoformat()}
            for r in cur.fetchall()
        ]

        return job


def get_latest_agent_run(conn: psycopg.Connection, *, user_id: str, run_type: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, status, result_summary, progress, started_at, finished_at, target_job_ids
            FROM agent_runs
            WHERE user_id = %s AND run_type = %s
            ORDER BY started_at DESC
            LIMIT 1
            """,
            (user_id, run_type),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "id": str(row[0]),
            "status": row[1],
            "result_summary": row[2],
            "progress": row[3],
            "started_at": row[4].isoformat(),
            "finished_at": row[5].isoformat() if row[5] else None,
            "target_job_ids": row[6],
        }


def start_agent_run(
    conn: psycopg.Connection,
    *,
    user_id: str,
    run_type: str,
    keywords: list[str] | None = None,
    target_job_ids: list[str] | None = None,
) -> str:
    """Raises psycopg.errors.UniqueViolation if one of this type is already running.
    `keywords` is the approved keyword-box contents this run searches with,
    verbatim -- only for run_type in (email_check, web_search). `target_job_ids`
    is the resolved job id list a bulk job_repull/job_rematch run applies to,
    snapshotted once at start -- see docs/database-schema.md."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO agent_runs (user_id, run_type, keywords, target_job_ids)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (
                user_id,
                run_type,
                Json(keywords) if keywords is not None else None,
                Json(target_job_ids) if target_job_ids is not None else None,
            ),
        )
        return str(cur.fetchone()[0])


def finish_agent_run(conn: psycopg.Connection, *, run_id: str, status: str, result_summary: dict) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE agent_runs
            SET status = %s, result_summary = %s, finished_at = now()
            WHERE id = %s
            """,
            (status, Json(result_summary), run_id),
        )


def update_agent_run_progress(conn: psycopg.Connection, *, run_id: str, progress: str) -> None:
    """Called repeatedly over the life of a run (one commit per call, from a
    short-lived connection -- see backend/app/routes/agent_runs.py), so the
    Add Jobs page's poll sees live status instead of just "running"."""
    with conn.cursor() as cur:
        cur.execute("UPDATE agent_runs SET progress = %s WHERE id = %s", (progress, run_id))


def record_sighting(
    conn: psycopg.Connection,
    *,
    job_id: str,
    channel: str,
    source_ref: str | None,
    raw_payload: dict,
    source_dated_at: datetime | None = None,
    agent_run_id: str | None = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO job_sightings (job_id, agent_run_id, channel, source_ref, raw_payload, source_dated_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (job_id, agent_run_id, channel, source_ref, Json(raw_payload), source_dated_at),
        )


def list_jobs_for_agent_run(conn: psycopg.Connection, *, agent_run_id: str) -> list[dict]:
    """Add Jobs results view for a Check Emails / Search the Web run: just the
    jobs this run touched (new or re-sighted), not the full Job List.

    `is_new` tells the UI whether this run is what first found the job (vs.
    re-sighting a job already known from an earlier run), so it can grey out
    the latter as duplicates. There's no stored flag for this -- it's
    derived from timestamps: within one agent run's transaction, Postgres'
    now() is stable for the whole transaction, so a job's first_seen_at
    (set once, via DEFAULT now() on insert) exactly equals the seen_at of
    whichever job_sightings row that same transaction inserted for it. A
    job re-sighted by a *later* run's (later, different) transaction will
    never match that equality, so it correctly reads as not-new.
    """
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT id, title, company, location, match_score, status,
                   discovered_via, first_seen_at, availability_status,
                   {_CURRENT_RATING_SELECT}, salary,
                   EXISTS (
                       SELECT 1 FROM job_sightings s
                       WHERE s.job_id = jobs.id
                         AND s.agent_run_id = %s
                         AND s.seen_at = jobs.first_seen_at
                   ) AS is_new
            FROM jobs
            WHERE EXISTS (
                SELECT 1 FROM job_sightings
                WHERE job_sightings.job_id = jobs.id
                  AND job_sightings.agent_run_id = %s
            )
            ORDER BY first_seen_at DESC
            """,
            (agent_run_id, agent_run_id),
        )
        return [
            {
                "id": str(row[0]),
                "title": row[1],
                "company": row[2],
                "location": row[3],
                "match_score": float(row[4]) if row[4] is not None else None,
                "status": row[5],
                "discovered_via": row[6],
                "first_seen_at": row[7].isoformat(),
                "availability_status": row[8],
                "current_rating": row[9],
                "salary": row[10],
                "is_new": row[11],
            }
            for row in cur.fetchall()
        ]
