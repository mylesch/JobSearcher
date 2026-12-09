# JobSearcher

This is an agentic AI solutions to search for, store, and analyse, job opennings published on the Internet. It will record a set of jobs received through a number of channels (manually added by users, or found by agents, for instance), and analyse the jobs to see how suitable they may be for the user. The user will reviews the availble jobs and update the system with feedback

## Actors
- A user
- Agents in a workflow

## Use Cases
1. User: Upload supporting docs so that the system can understand their history and skills. These might be a CV, a Linkedin page or other docs (LATER PHASE: For now I will provide hard coded documents). It will also allow the user to add a free-text box to provide further instructions to the analysis agent
2. Agents: Search for available jobs, e.g. by searching the user's email notifications of jobs or search the internet
3. User: Adds jobs to the system. 
4. Agemts: Analyse jobs for applicability to the user
3. User: Reviews retrieved jobs and provides feedback

## Components
- A GUI for users to perform their use cases
- An agentic AI workflow to perform searching and analysis
- A database to store users docs and matching jobs
- Observability platform for execution analysis

## Workflow
1. The Candidate Analyis Agent will analyse the candidates docs, their free-text instructions, and their preferred location/employment type (remote, hybrid, on-site), to determine the type of job which a user might match, and produce **search keyword recommendations** — not job recommendations: two separate short lists of job search keywords, one for web search and one for email search, since the two channels suit different phrasing. Location and employment type are baked into the generated keyword phrasing itself, since nothing downstream applies them as a separate filter. The user inspects, edits, deletes, or adds to these keywords on the Add Jobs page before running a search. Re-running the agent ("Regenerate search keyword recommendations") replaces both keyword lists outright, not additively.
2. The Research Agent runs a web search for each approved keyword, verbatim; the Email Job Ingest Agent runs a Gmail search for each approved keyword, verbatim. Neither agent decides its own search terms any more — that judgment happens in step 1 plus the user's edits.
3. The Job Matcher Agent will analyse the hits to see if any of the results have previously been seen and persisted and update previous data, if required
4. The Job Analysis Agent will review them for a fit against the users skills and update the database. It will also record full text of the jobspec and break the jobsepc into pieces particuarly including skills, categorise the jobs according to important aspects of the users skills and/or instructions

### Tools
- web search
- email inbox search
- database access

## Database Schema
See [docs/database-schema.md](docs/database-schema.md) for the full design.

## UI Design
See [docs/ui-design.md](docs/ui-design.md) for the full design.

### Agents
- Candidate Analyis
- Research
- Job Matcher
- Job Analysis

## Architecture
- LangChain for the agentic harness
- Postgresql for the database. Provisioned through docker, managed by docker desktop
- The agents will access the database through MCP
- LangFuse for the observability. Provisioned through docker, managed by docker desktop
- UI architecture — FastAPI + React/Vite containers added to the stack; API wraps agents/db directly for testability

## Process
- Always update relevant docs alongside any changes
- Always ask before commiting or pushing changes