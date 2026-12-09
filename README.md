# JobSearcher

Agentic AI workflow that searches for and analyses jobs published on the
internet. See [CLAUDE.md](CLAUDE.md) for the project overview and
architecture.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` file in the project root with the API keys the agents need
(Anthropic, Tavily, LangFuse, etc).

### Gmail inbox search

The Research Agent can search the user's Gmail inbox for recruiter emails
and job alerts, alongside its web search, using an agentic tool that lets
the model decide what to search for. The Email Job Ingest Agent does not
use that tool -- it searches deterministically instead (see below). Access
uses the `gmail.modify` scope, not
`gmail.readonly` -- not to change email content, but because the Email Job
Ingest Agent labels every email it examines (`JobSearcher-Processed`) so
later runs never re-fetch or re-analyze the same inbox history. This needs
a Google Cloud OAuth client:

1. In the [Google Cloud Console](https://console.cloud.google.com/), create
   or select a project, then enable the **Gmail API**
   (APIs & Services -> Library).
2. Under APIs & Services -> Credentials, create an **OAuth client ID** of
   type **Desktop app**.
3. Under APIs & Services -> OAuth consent screen, set **Audience** to
   **External** (a personal `@gmail.com` account can't authorize an
   **Internal** app, even one you own — you'll get an `org_internal` error)
   and add your Gmail address under **Test users** (the app starts in
   Testing status).
4. Download the resulting JSON and save it as `credentials.json` in the
   project root (or set `GMAIL_CREDENTIALS_PATH` in `.env` to point at it
   elsewhere).
5. Run the research agent. The first run opens a browser consent screen —
   sign in and approve Gmail access (read and modify, for the label
   described above). The resulting token is cached at `token.json` (or
   wherever `GMAIL_TOKEN_PATH` points), so you won't be prompted again
   until it expires or is revoked.

`credentials.json` and `token.json` hold secrets and are gitignored —
never commit them.

If you have a `token.json` from before this scope changed from
`gmail.readonly` to `gmail.modify`, delete it and re-run so the consent
screen reissues it with the new scope — a cached read-only token won't be
able to apply the label and the agent will fail with an insufficient-scope
error.

To run without Gmail access (e.g. no OAuth client set up yet), pass
`include_gmail=False` to `run_research_agent`/`build_research_agent`.

## Database

Jobs, candidate docs and feedback are stored in Postgres, run via Docker
Compose. See [docs/database-schema.md](docs/database-schema.md) for the
schema design.

Set `POSTGRES_PASSWORD` (and optionally `POSTGRES_USER`/`POSTGRES_DB`/
`POSTGRES_PORT`) in `.env` — see `.env.example`.

```bash
docker compose up -d
```

This starts a single `jobsearcher-postgres` container, publishing Postgres
on `localhost:${POSTGRES_PORT:-5433}` (5433 by default, not 5432, to avoid
clashing with any other local Postgres — e.g. a self-hosted LangFuse stack
on the same machine). Data persists in the named Docker volume
`jobsearcher_pgdata` across container restarts and `docker compose down`;
only `docker compose down -v` (or deleting the volume) destroys it.

The schema in [`db/init/01_schema.sql`](db/init/01_schema.sql) is applied
automatically the first time the container starts against an empty volume.
It is **not** re-applied on later restarts — if you change the schema after
the first run, apply the change by hand (`psql`) or wipe the volume and
restart to re-run it from scratch.

**If you're on WSL2 with Docker Desktop:** enable this distro under Docker
Desktop's **Settings -> Resources -> WSL Integration**. If `docker` reports
a permission error against `/var/run/docker.sock` after enabling it, your
current shell's group membership predates the change — either open a new
WSL terminal, or run `docker.exe` (Docker Desktop's Windows binary, already
on `PATH` via WSL interop) instead of `docker`, which talks to the engine
over the Windows named pipe and sidesteps the issue entirely.

Because the container is created via Docker Desktop's engine, it shows up
in Docker Desktop's **Containers** and **Volumes** tabs on Windows like any
other container — start/stop, logs, and a terminal into it all work there
too, no extra setup needed.

To connect with a SQL client (e.g. `psql`, DBeaver, TablePlus) from the host:
`localhost:5433`, database/user/password as set in `.env`.

## Running the agents

The `agents` and `db` packages import across each other (e.g. the email
agent uses `db.repository`), so run them as modules from the project root,
not as bare scripts, so Python puts the project root on `sys.path`:

```bash
python -m agents.research_agent
python -m agents.email_job_agent
```

### Research Agent smoke test

`python -m agents.research_agent` runs a canned recommendation through web
search (+ Gmail, if configured) and prints the hits. It does not write to
the database yet.

### Email Job Ingest Agent

`python -m agents.email_job_agent` scans the inbox for emails that mention
job vacancies (LinkedIn Job Alerts and similar) and writes every genuine
posting it finds into the `jobs` table, with a `job_sightings` row recording
which email it came from. Needs both Gmail access (above) and the database
(above) to be set up.

Unlike the Research Agent's Gmail tool, this is **not** an LLM agent
deciding what to search for or which links are real job postings. It's a
deterministic pipeline (`agents/gmail_tools.py:search_job_postings`):

- It always runs the same fixed list of Gmail searches
  (`gmail_tools.DEFAULT_SEARCH_QUERIES` — currently LinkedIn sender,
  job-alert subject lines, and hiring/vacancy/recruiter keywords), each
  scoped to `in:inbox`. Gmail search defaults to "All Mail" otherwise, which
  matches tens of thousands of unrelated messages and can blow through the
  Gmail API's per-minute quota (`rateLimitExceeded`) — restricting to the
  inbox keeps the match count to what's actually relevant (tens of
  messages, not thousands).
- It paginates through *all* matching messages (`nextPageToken`), not just
  the first page, so nothing is silently dropped by a result-count limit.
- It decides which links in an email are genuine job postings with a
  deterministic URL-pattern check (`is_job_posting_link`), not an LLM
  judgment call.
- Only the extraction of structured fields (title/company/location/summary)
  from a confirmed job link uses the LLM, via a lightweight batched
  structured-output call (`ChatAnthropic(...).with_structured_output(...)`)
  rather than an agentic tool-calling loop — there's no judgment left for
  the model to exercise by that point.
- Gmail API calls run in isolated subprocesses (`ProcessPoolExecutor`) so an
  intermittent native crash (seen with flaky WSL2 networking) only kills a
  worker and gets retried, not the whole run. Rate-limit errors get their
  own longer backoff, separate from ordinary retries.

Jobs are deduplicated by posting URL (`jobs.dedupe_key`): the same job
re-sighted later just updates `last_seen_at` and adds another
`job_sightings` row, rather than creating a duplicate `jobs` row. URL
normalization strips known link-tracking query params (LinkedIn's `trk`,
`utm_*`, etc.) before comparing, so the same posting linked from two
different emails still dedupes to one row; it leaves everything else alone,
since some job boards (e.g. Indeed's `jk` param) encode the actual job id in
the query string.

Jobs land with `status = 'new'` and no `match_score`/`role_class` — scoring
and classifying them against the candidate's profile is the not-yet-built
Job Analysis Agent's job, not this one's.

Every email the agent examines (whether or not it contained a job link) is
recorded in the `processed_emails` table and labelled `JobSearcher-Processed`
in Gmail, so re-running the agent never re-fetches or re-analyzes the same
email twice — only genuinely new mail gets scanned. The label is also
subtracted from the Gmail search itself (`-label:JobSearcher-Processed`),
so already-processed mail doesn't even get fetched, let alone re-analyzed.

To re-validate already-processed mail against the current pipeline (e.g.
after a change to the extraction or link-classification logic), run with
`--reprocess`:

```bash
python -m agents.email_job_agent --reprocess
```

This is a one-time/occasional tool, not for routine runs. Rather than
re-running `DEFAULT_SEARCH_QUERIES` (which are `in:inbox`-scoped) with the
label exclusion stripped, `--reprocess` queries Gmail directly by
`label:JobSearcher-Processed` — every message this pipeline has ever
labeled, regardless of whether it's still in the inbox or has since been
archived. That distinction matters in practice: most processed mail gets
archived out of the inbox fairly quickly, so re-running the normal,
inbox-scoped queries would silently cover only a small fraction of what's
actually been processed. Jobs it finds still dedupe normally against the
`jobs` table (by URL), so re-running it doesn't create duplicate rows — it
just re-confirms or updates what's already there.
