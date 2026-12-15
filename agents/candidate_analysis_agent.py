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
    save_keyword_recommendation,
)

load_dotenv()

logger = logging.getLogger(__name__)

# Produces search keyword recommendations -- NOT job recommendations (the
# original idea, since superseded; see docs/database-schema.md). The two
# keyword lists are searched verbatim by the Research Agent / Email Job
# Ingest Agent, with no further judgment, so location and employment type
# have to be baked into the phrasing itself here -- nothing downstream
# applies them as a separate filter.
_SYSTEM_PROMPT = """You are the Candidate Analysis Agent in a job-search pipeline.

You are given a candidate's uploaded documents (CV, LinkedIn export, etc.), their free-text \
instructions, preferred location, and acceptable employment types (remote/hybrid/onsite). \
Your job is to produce search keyword recommendations -- not job recommendations. You are not \
deciding which jobs are a good fit; you are proposing search terms that a separate, fixed \
pipeline will run exactly as given, verbatim, with no further judgment of its own.

Produce two independent, short lists (roughly 3-6 keywords each):
- email_keywords: phrased as Gmail search terms likely to match recruiter emails and job alert \
  digests for this candidate's target roles (e.g. sender domains, subject phrasing).
- web_search_keywords: phrased as ordinary web search queries for live job vacancy postings \
  matching this candidate's target roles.

Bake the candidate's location and employment type preferences directly into each keyword's \
phrasing (e.g. "Solution Architect jobs Oxford UK remote hybrid") wherever they're relevant -- \
nothing downstream applies them as a separate filter, so a keyword that omits them searches \
with no location/type constraint at all.

Also give a short `notes` rationale: what kind of role(s) you inferred this candidate is suited \
for, and why.
"""


class KeywordRecommendationOutput(BaseModel):
    notes: str
    email_keywords: list[str]
    web_search_keywords: list[str]


def _build_candidate_context(user: dict, documents: list[dict]) -> str:
    parts = []
    if user.get("location"):
        parts.append(f"Preferred location: {user['location']}")
    if user.get("employment_types"):
        parts.append(f"Acceptable employment types: {', '.join(user['employment_types'])}")
    if user.get("analysis_instructions"):
        parts.append(f"Candidate's own instructions: {user['analysis_instructions']}")
    for doc in documents:
        parts.append(f"--- {doc['doc_type']} ({doc['title'] or 'untitled'}) ---\n{doc['content']}")
    return "\n\n".join(parts) if parts else "No candidate documents or preferences given yet."


def run_candidate_analysis_agent() -> dict:
    with get_connection() as conn:
        user = get_current_user(conn)
        if user is None:
            raise RuntimeError("No user found; run db/init/02_seed.sql")
        documents = get_candidate_documents_content(conn, user_id=user["id"])

    context = _build_candidate_context(user, documents)

    # method="json_schema": claude-sonnet-5-5 doesn't support forced tool
    # choice, so the default "function_calling" method falls back to an
    # unforced tool call and raises OutputParserException outright if the
    # model doesn't happen to call it -- json_schema uses Claude's own
    # structured-output feature instead, which doesn't depend on that.
    model = ChatAnthropic(model="claude-sonnet-5-5").with_structured_output(
        KeywordRecommendationOutput, method="json_schema"
    )
    langfuse_handler = CallbackHandler()
    result: KeywordRecommendationOutput = model.invoke(
        [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": context},
        ],
        config={"callbacks": [langfuse_handler]},
    )
    get_client().flush()

    with get_connection() as conn:
        save_keyword_recommendation(
            conn,
            user_id=user["id"],
            notes=result.notes,
            keywords={"email": result.email_keywords, "web_search": result.web_search_keywords},
        )
        conn.commit()

    return {
        "email_keywords": len(result.email_keywords),
        "web_search_keywords": len(result.web_search_keywords),
    }


if __name__ == "__main__":
    summary = run_candidate_analysis_agent()
    print(
        f"Generated {summary['email_keywords']} email keyword(s) and "
        f"{summary['web_search_keywords']} web search keyword(s)"
    )
