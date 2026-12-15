# JobSearcher

This is an agentic AI solutions to search for, store, and analyse, job opennings published on the Internet. It will record a set of jobs received through a number of channels (manually added by users, or found by agents, for instance), and analyse the jobs to see how suitable they may be for the user. The user will reviews the availble jobs and update the system with feedback

## Actors
- A user
- Agents in a workflow

## Use Cases
1. User: Upload supporting docs so that the system can understand their history and skills. These might be a CV, a Linkedin page or other docs (LATER PHASE: For now I will provide hard coded documents). It will also allow the user to add a free-text box to provide further instructions to the analysis agent
2. Agents: Search for available jobs, e.g. by searching the user's email notifications of jobs or search the internet
3. User: Adds jobs to the system. 
4. Agemts: Analyse jobs for applicability to the user. Re-runnable on demand -- a single job from Job Detail, or several jobs at once selected (via checkboxes, including a "select all matching the current filters" option) on the Jobs page
3. User: Reviews retrieved jobs and provides feedback -- including bulk actions (change status, re-pull the posting, re-run the match) over jobs selected on the Jobs page. Feedback (a free-text note, and optionally a 1-5 interest rating) is always optional, even when rejecting a job

## Components
- A GUI for users to perform their use cases
- An agentic AI workflow to perform searching and analysis
- A database to store users docs and matching jobs
- Observability platform for execution analysis

## Workflow
1. The Candidate Analyis Agent will analyse the candidates docs, their free-text instructions, and their preferred location/employment type (remote, hybrid, on-site), to determine the type of job which a user might match, and produce **suggested searches** — not job recommendations: two separate short lists of search phrases, one for web search and one for email search, since the two channels suit different phrasing. Location and employment type are baked into the generated search phrasing itself, since nothing downstream applies them as a separate filter. The user inspects, edits, deletes, or adds to these searches on the Add Jobs page before running them. Re-running the agent ("Regenerate suggested searches") replaces both lists outright, not additively.
2. The Research Agent runs each approved search, verbatim, as one web search; the Email Job Ingest Agent runs each approved search, verbatim, as one Gmail search. Neither agent decides its own search terms any more — that judgment happens in step 1 plus the user's edits.
3. The Job Matcher Agent will analyse the hits to see if any of the results have previously been seen and persisted and update previous data, if required. Re-sighting an already-tracked job only updates its provenance (`last_seen_at` etc.) -- it never triggers steps 4 or 5 again on its own.
4. The Job Extraction Agent fetches the job's own URL and pulls out candidate-independent facts: the full posting text, overview, responsibilities, a skills list split into required vs. nice-to-have, a role classification, and whether the posting still looks available (open, closed, or the page is gone). A posting found closed auto-archives the job's status (out of new/reviewed only -- an already-applied/rejected job isn't pulled backwards). Runs automatically, once, the moment a job is first created -- a manual URL add, or the first time step 3 persists a brand-new job -- never automatically afterwards. A "Re-pull" action (single job, or several selected jobs at once) re-runs it on demand later, e.g. to check whether a posting has since closed -- and always triggers step 5 again afterwards too, so a Re-pull never leaves a stale match score scored against content that just got replaced.
5. The Candidate Match Agent compares the Job Extraction Agent's output against the candidate's uploaded docs, their free-text instructions, that specific job's own feedback notes (which double as guidance to this agent, not just a human record -- see Job Feedback below), and a sample of the candidate's own past ratings on other jobs, used only to calibrate scoring, never as ground truth. It produces the overall match score, its rationale, and a matched/gap verdict per skill. Runs automatically right after step 4, both on job creation and after every Re-pull; a standalone "Re-match" action (single job or several selected at once) re-runs just this step on demand, with no re-fetch, for when only the candidate's profile has changed.

### Tools
- web search
- email inbox search
- web page fetch
- database access

## Database Schema
See [docs/database-schema.md](docs/database-schema.md) for the full design.

## UI Design
See [docs/ui-design.md](docs/ui-design.md) for the full design.

### Agents
- Candidate Analyis
- Research
- Job Matcher
- Job Extraction
- Candidate Match

## Architecture
- LangChain for the agentic harness
- Postgresql for the database. Provisioned through docker, managed by docker desktop
- The agents will access the database through MCP
- LangFuse for the observability. Provisioned through docker, managed by docker desktop
- UI architecture — FastAPI + React/Vite containers added to the stack; API wraps agents/db directly for testability

## Process
- Always update relevant docs alongside any changes
- Always ask before commiting or pushing changes