from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_anthropic import ChatAnthropic
from langchain_tavily import TavilySearch
from langfuse import get_client
from langfuse.langchain import CallbackHandler

from agents.gmail_tools import build_gmail_job_tools
from agents.models import ResearchResult
from db.repository import get_connection, normalize_job_url, record_sighting, upsert_job

load_dotenv()

# Canned search used until the Candidate Analysis Agent exists (see CLAUDE.md
# "LATER PHASE" note) -- the same defaults as this module's own __main__.
DEFAULT_RECOMMENDATION = "Solution Architect or Consultant"
DEFAULT_LOCATION = "Oxford, UK"

SYSTEM_PROMPT_TEMPLATE = """You are the Research Agent in a job-search pipeline.

You are given a recommendation describing the type of job a candidate is
suited for, along with a target location. Decide what web searches are
needed to find CURRENT, LIVE job vacancy postings matching that
recommendation (not career advice articles, not salary guides, not generic
company pages). Use the search tool as many times as needed with different
queries to find a good set of distinct, real postings, then return the
postings you found.
{gmail_clause}
Location requirements:
- Only include postings that are on-site/in-person within {radius_miles}
  miles of {location}.
{remote_clause}{hybrid_clause}
"""

GMAIL_CLAUSE = """
You also have read-only access to the user's Gmail inbox via
search_job_emails. Search it for recent emails about this type of role
(recruiter outreach, job alerts, application confirmations, etc.) and look
at the returned links (not just the subject/snippet) to find genuine job
posting URLs, then include any you find alongside the ones from web search.
"""


def _build_system_prompt(
    location: str, radius_miles: int, include_remote: bool, include_hybrid: bool, include_gmail: bool
) -> str:
    remote_clause = (
        "- Also include fully remote postings, regardless of location.\n"
        if include_remote
        else "- Do not include fully remote postings.\n"
    )
    hybrid_clause = (
        "- Also include hybrid postings whose office is within the radius above.\n"
        if include_hybrid
        else "- Do not include hybrid postings.\n"
    )
    gmail_clause = GMAIL_CLAUSE if include_gmail else ""
    return SYSTEM_PROMPT_TEMPLATE.format(
        radius_miles=radius_miles,
        location=location,
        remote_clause=remote_clause,
        hybrid_clause=hybrid_clause,
        gmail_clause=gmail_clause,
    )


def build_research_agent(
    location: str, radius_miles: int, include_remote: bool, include_hybrid: bool, include_gmail: bool = True
):
    model = ChatAnthropic(model="claude-sonnet-5-5")
    tools = [TavilySearch(max_results=5)]
    if include_gmail:
        tools.extend(build_gmail_job_tools().tools)
    system_prompt = _build_system_prompt(location, radius_miles, include_remote, include_hybrid, include_gmail)
    return create_agent(
        model=model,
        tools=tools,
        system_prompt=system_prompt,
        response_format=ResearchResult,
    )


def run_research_agent(
    recommendation: str,
    location: str,
    radius_miles: int = 25,
    include_remote: bool = True,
    include_hybrid: bool = True,
    include_gmail: bool = True,
) -> ResearchResult:
    agent = build_research_agent(location, radius_miles, include_remote, include_hybrid, include_gmail)
    langfuse_handler = CallbackHandler()
    result = agent.invoke(
        {"messages": [{"role": "user", "content": recommendation}]},
        config={"callbacks": [langfuse_handler]},
    )
    get_client().flush()
    return result["structured_response"]


def run_web_search_ingest(
    recommendation: str = DEFAULT_RECOMMENDATION,
    location: str = DEFAULT_LOCATION,
    radius_miles: int = 25,
    include_remote: bool = True,
    include_hybrid: bool = True,
) -> dict:
    """Runs the Research Agent's web search and persists what it finds.

    Gmail is deliberately excluded here (include_gmail=False) -- that's the
    separate "Check Emails" trigger (agents/email_job_agent.py), not this one.
    """
    research_result = run_research_agent(
        recommendation,
        location,
        radius_miles=radius_miles,
        include_remote=include_remote,
        include_hybrid=include_hybrid,
        include_gmail=False,
    )

    inserted = 0
    updated = 0
    with get_connection() as conn:
        for hit in research_result.hits:
            job_id, was_inserted = upsert_job(
                conn,
                dedupe_key=normalize_job_url(hit.url),
                title=hit.title,
                company=hit.company,
                location=hit.location,
                url=hit.url,
                overview=hit.summary,
                discovered_via="web_search",
                raw_data=hit.model_dump(mode="json"),
            )
            record_sighting(
                conn,
                job_id=job_id,
                channel="web_search",
                source_ref=hit.url,
                raw_payload=hit.model_dump(mode="json"),
            )
            if was_inserted:
                inserted += 1
            else:
                updated += 1
        conn.commit()

    return {"hits": research_result.hits, "inserted": inserted, "updated": updated}


if __name__ == "__main__":
    recommendation = "Solution Architect or Consultant"
    location = "Oxford, UK"
    research_result = run_research_agent(recommendation, location)

    print(f"Found {len(research_result.hits)} job hit(s) for: {recommendation} near {location}\n")
    for hit in research_result.hits:
        print(f"- {hit.title} @ {hit.company or 'unknown company'} ({hit.location or 'unknown location'})")
        print(f"  {hit.url}")
        print(f"  {hit.summary}\n")
