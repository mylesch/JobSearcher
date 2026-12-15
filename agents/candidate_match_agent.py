import logging

from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langfuse import get_client
from langfuse.langchain import CallbackHandler
from pydantic import BaseModel

from db.repository import (
    get_candidate_documents_content,
    get_connection,
    get_current_user,
    get_job_for_match,
    get_rated_jobs_for_calibration,
    save_job_match,
)

load_dotenv()

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are the Candidate Match Agent in a job-search pipeline.

You are given one job posting's extracted content and skills list, the candidate's uploaded \
documents and general instructions, any notes the candidate has already left specifically on \
this job, and (optionally) a sample of other jobs the candidate has already rated, as calibration.

Your job:
1. For every skill in the given list, decide whether the candidate's documents show it \
("matched"), clearly don't show it ("gap"), or it's genuinely unclear from what's given \
("unclear") -- with a short match_notes (under 20 words) explaining why. Answer for every index \
given, in the same order.
2. Give an overall match_score from 0 to 100 reflecting how well this candidate fits this role, \
and a match_rationale (2-4 sentences) explaining the score -- call out the strongest matches and \
the most important gaps.

Never invent a skill or qualification the candidate's documents don't actually show. The sample \
of other jobs the candidate has rated (if given) is there only to calibrate your sense of their \
taste -- it is not ground truth about this job, and it matters far less than what's actually in \
their documents. If the candidate's own notes on this specific job conflict with their general \
instructions, prefer the job-specific note for this one analysis.
"""


class SkillVerdict(BaseModel):
    index: int
    match_status: str  # "matched" | "gap" | "unclear"
    match_notes: str | None = None


class MatchOutput(BaseModel):
    match_score: float
    match_rationale: str
    skill_verdicts: list[SkillVerdict]


def _build_candidate_context(user: dict, documents: list[dict]) -> str:
    parts = []
    if user.get("location"):
        parts.append(f"Preferred location: {user['location']}")
    if user.get("employment_types"):
        parts.append(f"Acceptable employment types: {', '.join(user['employment_types'])}")
    if user.get("analysis_instructions"):
        parts.append(f"Candidate's own general instructions: {user['analysis_instructions']}")
    for doc in documents:
        parts.append(f"--- {doc['doc_type']} ({doc['title'] or 'untitled'}) ---\n{doc['content']}")
    return "\n\n".join(parts) if parts else "No candidate documents or preferences given yet."


def _build_job_context(job: dict) -> str:
    parts = [f"Title: {job['title']}"]
    if job.get("company"):
        parts.append(f"Company: {job['company']}")
    if job.get("location"):
        parts.append(f"Location: {job['location']}")
    if job.get("overview"):
        parts.append(f"Overview: {job['overview']}")
    if job.get("responsibilities"):
        parts.append(f"Responsibilities: {job['responsibilities']}")
    if job.get("requirements"):
        parts.append(f"Requirements (prose): {job['requirements']}")

    if job["skills"]:
        lines = [f"[{i}] ({s['kind']}) {s['skill']}" for i, s in enumerate(job["skills"])]
        parts.append(
            "Skills -- give a verdict for every index below, in order:\n" + "\n".join(lines)
        )

    if job["feedback"]:
        fb_lines = [
            f"- {f['feedback']}" + (f" (rating given: {f['rating']}/5)" if f["rating"] else "")
            for f in job["feedback"]
        ]
        parts.append(
            "The candidate's own notes on THIS specific job -- guidance for your analysis, may "
            "override the general instructions above for this one job:\n" + "\n".join(fb_lines)
        )

    return "\n\n".join(parts)


def _build_calibration_context(rated_jobs: list[dict]) -> str:
    if not rated_jobs:
        return ""
    lines = []
    for j in rated_jobs:
        skills = ", ".join(j["required_skills"]) if j["required_skills"] else "none listed"
        notes = " | ".join(j["feedback_notes"]) if j["feedback_notes"] else "no notes given"
        lines.append(f'- "{j["title"]}" (required skills: {skills}) -- rated {j["rating"]}/5. Notes: {notes}')
    return (
        "The candidate's own past reactions to other jobs, for calibration only:\n" + "\n".join(lines)
    )


def run_candidate_match(job_id: str) -> dict:
    """Compares one job's already-extracted content (see job_extraction_agent.py
    -- this doesn't fetch the page itself) against the candidate's docs,
    instructions, this job's own feedback, and a calibration sample of other
    rated jobs. Persists match_score/match_rationale and each skill's
    match_status/match_notes. Can be re-run on demand ("Re-match") without
    needing a fresh page fetch."""
    with get_connection() as conn:
        job = get_job_for_match(conn, job_id=job_id)
        if job is None:
            raise ValueError(f"Job {job_id} not found")
        user = get_current_user(conn)
        if user is None:
            raise RuntimeError("No user found; run db/init/02_seed.sql")
        documents = get_candidate_documents_content(conn, user_id=user["id"])
        calibration = get_rated_jobs_for_calibration(conn, exclude_job_id=job_id)

    context_parts = [_build_candidate_context(user, documents), _build_job_context(job)]
    calibration_context = _build_calibration_context(calibration)
    if calibration_context:
        context_parts.append(calibration_context)
    context = "\n\n".join(context_parts)

    # method="json_schema": see candidate_analysis_agent.py's comment on why
    # not the default "function_calling" on this model.
    model = ChatAnthropic(model="claude-sonnet-5-5").with_structured_output(
        MatchOutput, method="json_schema"
    )
    langfuse_handler = CallbackHandler()
    result: MatchOutput = model.invoke(
        [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": context},
        ],
        config={"callbacks": [langfuse_handler]},
    )
    get_client().flush()

    skill_matches = []
    for verdict in result.skill_verdicts:
        if 0 <= verdict.index < len(job["skills"]):
            skill_matches.append(
                {
                    "id": job["skills"][verdict.index]["id"],
                    "match_status": verdict.match_status,
                    "match_notes": verdict.match_notes,
                }
            )

    with get_connection() as conn:
        save_job_match(
            conn,
            job_id=job_id,
            match_score=result.match_score,
            match_rationale=result.match_rationale,
            skill_matches=skill_matches,
        )
        conn.commit()

    return {"match_score": result.match_score, "skills_matched": len(skill_matches)}


if __name__ == "__main__":
    import sys

    summary = run_candidate_match(sys.argv[1])
    print(f"match_score={summary['match_score']} ({summary['skills_matched']} skill(s) annotated)")
