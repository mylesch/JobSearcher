from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes.agent_runs import router as agent_runs_router
from .routes.candidate import router as candidate_router
from .routes.jobs import router as jobs_router

load_dotenv()

app = FastAPI(title="JobSearcher API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(candidate_router)
app.include_router(jobs_router)
app.include_router(agent_runs_router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "service": "jobsearcher-api"}
