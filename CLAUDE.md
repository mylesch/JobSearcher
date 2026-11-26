# JobSearcher

This is an agentic AI solutions to search for, and analyse, jobs published on the Internet

## Actors
- A user
- Agents in a workflow

## Use Cases
1. User: Upload supporting docs so that the system can understand their history and skills. These might be a CV, a Linkedin page or other docs (LATER PHASE: For now I will provide hard coded documents)
2. User: initiates the workflow to retrieve and process matching jobs
3. User: Reviews retrieved jobs

## Components
- A GUI for users to perform their use cases
- An agentic AI workflow to perform searching and analysis
- A database to store users docs and matching jobs
- Observability platform for execution analysis

## Workflow
1. The Candidate Analyis Agent will analyse the candidates docs to determine the type of job which a user might match (LATER PHASE: Currently use a canned search for "Solution Architect or Consultant")
2. The Research Agent will decide what internet searches to perform for vacancies matching the Candidate Analysis Agent recommendations
3. The Job Matcher Agent will analyse the hits to see if any of the results have previously been seen and persisted
4. The Job Analysis Agent will review them for a fit against the users skills and update the database

### Tools
- web search
- database access

## Database Schema
- A superset of any structure data retrieved during web search and including output from the Job Analysis Agent including
    - Match Score
    - Job location
    - Job overview
    - Responsilities
    - Requirements
    - The Role classes (Internal, Vendor, Consultant)

### Agents
- Candidate Analyis
- Research
- Job Matcher
- Job Analysis


## Architecture
- LangChain for the agentic harness
- Postgresql for the database
- The agents will access the database through MCP
- LangSmith for the observability