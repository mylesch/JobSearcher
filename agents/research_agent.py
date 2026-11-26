from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_anthropic import ChatAnthropic
from langchain_tavily import TavilySearch
from pydantic import BaseModel

load_dotenv()

SYSTEM_PROMPT = """You are the Research Agent in a job-search pipeline.

You are given a recommendation describing the type of job a candidate is
suited for. Decide what web searches are needed to find CURRENT, LIVE job
vacancy postings matching that recommendation (not career advice articles,
not salary guides, not generic company pages). Use the search tool as many
times as needed with different queries to find a good set of distinct,
real postings, then return the postings you found.
"""


class JobHit(BaseModel):
    title: str
    company: str | None = None
    location: str | None = None
    url: str
    summary: str


class ResearchResult(BaseModel):
    hits: list[JobHit]


def build_research_agent():
    model = ChatAnthropic(model="claude-opus-5-5")
    tools = [TavilySearch(max_results=5)]
    return create_agent(
        model=model,
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
        response_format=ResearchResult,
    )


def run_research_agent(recommendation: str) -> ResearchResult:
    agent = build_research_agent()
    result = agent.invoke({"messages": [{"role": "user", "content": recommendation}]})
    return result["structured_response"]


if __name__ == "__main__":
    recommendation = "Solution Architect or Consultant"
    research_result = run_research_agent(recommendation)

    print(f"Found {len(research_result.hits)} job hit(s) for: {recommendation}\n")
    for hit in research_result.hits:
        print(f"- {hit.title} @ {hit.company or 'unknown company'} ({hit.location or 'unknown location'})")
        print(f"  {hit.url}")
        print(f"  {hit.summary}\n")
