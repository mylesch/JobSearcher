from pydantic import BaseModel


class JobHit(BaseModel):
    title: str
    company: str | None = None
    location: str | None = None
    url: str
    summary: str


class ResearchResult(BaseModel):
    hits: list[JobHit]
