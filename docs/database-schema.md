# Database Schema

PostgreSQL schema for JobSearcher. This is the durable store behind the
"Database access" tool the agents use, and backs all four use cases in
[CLAUDE.md](../CLAUDE.md): uploading candidate docs, agents finding jobs,
users adding jobs manually, and users reviewing/giving feedback on jobs.

Source of truth for the DDL is [`db/init/01_schema.sql`](../db/init/01_schema.sql),
which this document describes. See [README.md](../README.md) for how to
stand the database up.

## Design notes

- **One `jobs` row per real-world vacancy**, regardless of how many times or
  channels it was found through. `job_sightings` records every time an agent
  (re-)finds a job, so the Job Matcher Agent can dedupe by `dedupe_key`
  (e.g. a normalized hash of title + company + URL) and decide whether a hit
  is new or an update to something already persisted.
- **`jobs.raw_data` is a JSONB catch-all** for whatever structured fields a
  given source happens to return (CLAUDE.md calls this out as "a superset of
  any structured data retrieved during web search"). The named columns cover
  the fields every job needs regardless of source; `raw_data` avoids a schema
  migration every time a new source returns one more field.
- **Uploaded candidate documents keep the original file in Postgres
  (`candidate_documents.file_data bytea`)** rather than on a filesystem
  volume or object storage (e.g. MinIO/S3). At this scale (a handful of
  CVs/exports per user, each a few MB at most) a `bytea` column is
  simplest — no extra storage component in the stack, backups/restore
  covered by the same `pg_dump` as everything else, and the backend can
  serve a download straight from a query. Revisit only if upload volume
  or file size grows enough to make that cumbersome.
- **Candidate docs/recommendations are modelled now even though phase 1 uses
  a hardcoded CV and search term** (per CLAUDE.md), so the Candidate
  Analysis Agent's recommendation is durable and jobs can be traced back to
  the recommendation that produced them (`jobs.recommendation_id`).
- **The Candidate Analysis Agent produces *suggested searches*, not job
  recommendations** — the original idea (the agent picking a target job
  type) has been superseded by it suggesting search phrases instead. The
  table is still named `keyword_recommendations` (rows: `recommendation_
  keywords`) for historical reasons; see the naming note below for why
  the schema and the user-facing term have diverged.
- **That list of searches is actually two independent lists, one per
  channel** (`recommendation_keywords.channel`: `email` or `web_search`),
  because email and web searches want differently-phrased terms. The
  Research Agent / Email Job Ingest Agent each run one search per approved
  entry, verbatim — neither agent decides its own search terms any more.
- **`recommendation_keywords` is directly user-editable from the
  Candidate Profile page**, not just agent-written: its "Save searches"
  button calls `update_recommendation_searches`, which replaces the
  *latest* recommendation's rows for both channels in place (no new
  `keyword_recommendations` row, since this isn't a fresh agent
  generation) — creating an empty-notes recommendation first if the user
  doesn't have one yet. This is the "suggested searches" baseline that
  Add Jobs' "Reset to suggested searches" buttons (below) pull from.
- **Regenerating still replaces both lists outright**, not additively:
  "Regenerate suggested searches" inserts a new `keyword_recommendations`
  row (with fresh `recommendation_keywords` for both channels), and every
  reader of "the latest" (Candidate Profile, both Add Jobs tabs) picks
  that one up. The superseded row and its searches aren't deleted, just
  no longer the one anything queries for "latest".
- **The Add Jobs tabs' own search boxes are remembered independently of
  the suggested searches**, via `users.draft_email_keywords` /
  `draft_web_search_keywords` (JSONB arrays, one per channel). Every edit
  on a Check Emails / Search the Web tab is persisted (debounced) to its
  channel's column, so it survives navigation/reload without needing a
  search run. NULL means that tab has never been customized, so it keeps
  following the latest suggestion; "Reset to suggested searches" writes a
  concrete snapshot of the current suggestion into the column (so it's
  not a subscription -- it won't auto-update if the suggestion changes
  again after that). These columns are deliberately not
  `recommendation_keywords` rows: they're per-tab scratch state, not a
  suggestion, and don't need regeneration history.
- **UI/doc prose says "search"/"searches"; the schema still says
  "keyword"**: `keyword_recommendations`, `recommendation_keywords`, and
  the `keyword_channel` enum keep their original names rather than being
  migrated to match, since that'd be a real schema migration on a
  database that already holds data for a naming-only change. Don't read
  "keyword" in a table/column/enum name as a hint that the UI still calls
  it that.
- **`job_sightings.agent_run_id` ties a sighting back to the background run
  that produced it.** This is what lets the Add Jobs page show "just the
  jobs this run touched" instead of the full Job List after a Check
  Emails/Search the Web run completes — including jobs that already
  existed and were merely re-sighted, not only brand-new ones. Null for
  manual adds, which have no `agent_runs` row to point to.
- **Check Emails / Search the Web commit incrementally, one search at a
  time, not once at the very end.** Each batch's jobs, sightings, and
  (for email) processed-message/label state are persisted before the next
  search starts, and `agent_runs.progress` is updated alongside. A crash
  or exhausted retry partway through only loses the in-flight batch, not
  every search already completed in that run.
- **A run's results distinguish genuinely new jobs from re-sighted
  duplicates without a stored flag.** `list_jobs_for_agent_run` derives
  this per job (`is_new`) by comparing `jobs.first_seen_at` to the
  `seen_at` of that job's sighting from this run: Postgres' `now()` is
  stable for a whole transaction, and `upsert_job`/`record_sighting` run
  in the same transaction per hit, so for a job this run actually
  created those two timestamps are identical; for one it merely
  re-sighted (created in an earlier, different transaction) they never
  are. The Add Jobs results view greys out the latter.
- **No *execution trace* table.** LangFuse already owns detailed
  step-by-step observability for agent runs. `agent_runs` (below) is a
  different, narrower thing: one row per background-triggered run (Check
  Emails / Search the Web / Regenerate suggested searches
  from the UI),
  holding just enough state — status, start/finish time, a result
  summary — for the UI to show "is this already running" across page
  navigation and reloads, and to stop the same run type being triggered
  twice concurrently. It's UI-facing status, not a trace.
- **`processed_emails` is separate from `job_sightings`** because
  `job_sightings` only ever gets a row when an email actually contained a
  job link. Without a separate record, every email that *didn't* contain
  one (most marketing/alert mail) would be re-fetched and re-analyzed by
  the Email Job Ingest Agent on every single run, forever. `processed_emails`
  records every message id the agent looked at, hit or not, so a run only
  ever scans mail it hasn't seen before. It's backed up by a
  `JobSearcher-Processed` Gmail label applied to the same messages, which
  excludes them from the Gmail search itself (saving the fetch, not just
  the analysis); the table is the durable fallback if that label is ever
  missed or removed. See [README.md](../README.md) for how the Email Job
  Ingest Agent's search itself works — a fixed, deterministic set of Gmail
  queries rather than an agent deciding what to search for.

## Entity overview

```mermaid
erDiagram
    users ||--o{ candidate_documents : uploads
    users ||--o{ keyword_recommendations : receives
    users ||--o{ job_feedback : gives
    users ||--o{ agent_runs : triggers
    keyword_recommendations ||--o{ recommendation_keywords : suggests
    keyword_recommendations ||--o{ jobs : drives
    jobs ||--o{ job_sightings : "found via"
    jobs ||--o{ job_feedback : "reviewed in"
    agent_runs ||--o{ job_sightings : produces
```

## Tables

### `users`
The person(s) the system is finding jobs for. Single-user today, but modelled
as a table since every other table hangs off a user.

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `email` | `text` unique, not null | |
| `display_name` | `text` | |
| `analysis_instructions` | `text` | free-text instructions to the Candidate Analysis Agent (use case 1); persists across regenerations, unlike `keyword_recommendations.notes` which is the agent's output from one run |
| `location` | `text` | structured input to the Candidate Analysis Agent, alongside `analysis_instructions` -- baked into its generated search phrasing, since nothing downstream applies it as a separate filter |
| `employment_types` | `employment_type[]` | not null, default `{}`; same purpose as `location` -- which of remote/hybrid/onsite to bake into generated searches |
| `draft_email_keywords` | `jsonb` | nullable array of strings; the Check Emails tab's own remembered search-box contents, independent of `recommendation_keywords` -- see the design note above |
| `draft_web_search_keywords` | `jsonb` | same, for the Search the Web tab |
| `created_at` | `timestamptz` | default `now()` |

### `candidate_documents`
Supporting docs a user uploads (CV, LinkedIn export, etc.) for the Candidate
Analysis Agent. Use case 1. Two things live side by side here on purpose:
the **original file**, so the user can download back what they uploaded,
and **extracted plain text**, which is what the agent actually reads.

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `user_id` | `uuid` FK -> `users.id`, cascade delete | |
| `doc_type` | `text` not null | e.g. `cv`, `linkedin`, `other` |
| `title` | `text` | |
| `content` | `text` not null | extracted plain text, used by the Candidate Analysis Agent |
| `file_name` | `text` | original filename, if uploaded as a file |
| `mime_type` | `text` | e.g. `application/pdf`; if uploaded as a file |
| `file_data` | `bytea` | the original uploaded file's bytes, for download; null when the doc came from a URL instead |
| `source_url` | `text` | original URL, if the doc came from a link (e.g. a LinkedIn profile) rather than a file upload |
| `uploaded_at` | `timestamptz` | default `now()` |

### `keyword_recommendations`
Output of the Candidate Analysis Agent: its **suggested searches** (not a
job recommendation — see design note above), i.e. its rationale plus the
suggested searches themselves (`recommendation_keywords` rows, below)
passed on to the Add Jobs page. Workflow step 1 -> 2.

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `user_id` | `uuid` FK -> `users.id`, cascade delete | |
| `notes` | `text` | agent's rationale, if any |
| `generated_at` | `timestamptz` | default `now()` |

### `recommendation_keywords`
The Candidate Analysis Agent's suggested searches for a recommendation —
one row per search, tagged with which channel it's phrased for. Seeds the
editable search boxes on the matching Add Jobs tab (Check Emails for
`channel = 'email'`, Search the Web for `channel = 'web_search'`); see the
design notes above. Only changes when the Candidate Analysis Agent
re-runs ("Regenerate suggested searches"), which replaces both channels'
lists outright — a user's in-tab edits aren't written back here, only
kept on the `agent_runs` row for the search they run.

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `recommendation_id` | `uuid` FK -> `keyword_recommendations.id`, cascade delete | |
| `channel` | `keyword_channel` enum | `email` \| `web_search` — which Add Jobs tab this search seeds |
| `keyword` | `text` not null | one search phrase, run verbatim, e.g. "Solution Architect London remote" |
| `created_at` | `timestamptz` | default `now()` |

### `jobs`
The core table: one row per distinct vacancy, holding both the posting data
and the Job Analysis Agent's output. Covers the fields CLAUDE.md's Database
Schema section calls out (match score, location, overview, responsibilities,
requirements, role class) plus dedupe/status/provenance fields needed to make
the workflow (steps 2-4) actually work.

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `recommendation_id` | `uuid` FK -> `keyword_recommendations.id`, nullable | null for manually-added jobs |
| `dedupe_key` | `text` unique, not null | normalized hash the Job Matcher Agent uses to detect repeats |
| `title` | `text` not null | |
| `company` | `text` | |
| `location` | `text` | |
| `url` | `text` | |
| `overview` | `text` | |
| `responsibilities` | `text` | |
| `requirements` | `text` | |
| `role_class` | `role_class` enum | `internal` \| `vendor` \| `consultant` |
| `match_score` | `numeric(5,2)` | 0-100, set by the Job Analysis Agent |
| `match_rationale` | `text` | Job Analysis Agent's reasoning |
| `status` | `job_status` enum | `new` \| `reviewed` \| `applied` \| `rejected` \| `archived`; default `new` |
| `discovered_via` | `discovery_channel` enum | `web_search` \| `email` \| `manual`; first-seen channel |
| `raw_data` | `jsonb` not null | default `{}`; catch-all for source-specific structured data |
| `first_seen_at` | `timestamptz` | default `now()` |
| `last_seen_at` | `timestamptz` | default `now()`; bumped on every re-sighting |
| `analyzed_at` | `timestamptz` | nullable; last Job Analysis Agent run |
| `created_at` / `updated_at` | `timestamptz` | `updated_at` auto-maintained by trigger |

### `job_sightings`
Provenance log: every time a job is (re-)found, regardless of channel. Lets
the Job Matcher Agent (step 3) decide new-vs-seen and lets a job keep a full
history of where it came from (e.g. found via Gmail, later also via web
search).

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `job_id` | `uuid` FK -> `jobs.id`, cascade delete | |
| `agent_run_id` | `uuid` FK -> `agent_runs.id`, nullable | which background run produced this sighting; null for manual adds |
| `channel` | `discovery_channel` enum | |
| `source_ref` | `text` | URL, Gmail message/thread id, or null for manual |
| `raw_payload` | `jsonb` | the raw hit as the agent returned it, pre-merge |
| `source_dated_at` | `timestamptz` | nullable; the source's own date (e.g. the email's `Date` header) -- when the posting/alert was actually sent, distinct from `seen_at` below. Populated for email today; null where a channel has no such date yet (e.g. web search hits) |
| `seen_at` | `timestamptz` | default `now()`; when *we* recorded this sighting, not when the source dates itself |

### `job_feedback`
User feedback on a job. Use case 3/4 ("reviews retrieved jobs and provides
feedback").

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `job_id` | `uuid` FK -> `jobs.id`, cascade delete | |
| `user_id` | `uuid` FK -> `users.id` | |
| `feedback` | `text` not null | free-text note |
| `rating` | `smallint` | nullable, e.g. -1/0/1 or 1-5 |
| `created_at` | `timestamptz` | default `now()` |

### `processed_emails`
Every Gmail message id the Email Job Ingest Agent has examined, hit or not.
Prevents re-fetching/re-analyzing the same email across sessions (see design
note above). Not referenced by any other table -- it's a standalone dedupe
record keyed on Gmail's own message id.

| Column | Type | Notes |
|---|---|---|
| `message_id` | `text` PK | Gmail's own message id |
| `processed_at` | `timestamptz` | default `now()` |

### `agent_runs`
One row per background-triggered agent run started from the UI (Check
Emails, Search the Web, Regenerate suggested searches). Lets
the UI show live status across navigation/reload, and stops a user
starting the same run type twice while one's already in flight.

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | |
| `user_id` | `uuid` FK -> `users.id`, cascade delete | |
| `run_type` | `agent_run_type` enum | which trigger started this run |
| `status` | `agent_run_status` enum | `running` \| `done` \| `failed`; default `running` |
| `keywords` | `jsonb` | the approved search-box contents this run searched with, verbatim (one entry per box); null for `candidate_analysis` runs, which don't take any |
| `result_summary` | `jsonb` | e.g. `{"new_jobs": 5, "updated_jobs": 2}`, or an error message on failure |
| `progress` | `text` | nullable, human-readable status while `running` (e.g. "Query 2 of 3: fetched 12 of 40 emails..."), updated in place as the run goes so the Add Jobs page's poll shows live progress instead of just a spinner; stale/irrelevant once the row leaves `running` |
| `started_at` | `timestamptz` | default `now()` |
| `finished_at` | `timestamptz` | nullable; set when status leaves `running` |

A partial unique index on `(user_id, run_type) WHERE status = 'running'`
enforces at most one in-flight run per type per user — the UI reads this
as "is the button disabled". Rows aren't deleted after completion (cheap
history if we ever want it), but the UI only ever queries the latest row
per `(user_id, run_type)`.

## Enums

- `role_class`: `internal`, `vendor`, `consultant`
- `job_status`: `new`, `reviewed`, `applied`, `rejected`, `archived`
- `discovery_channel`: `web_search`, `email`, `manual`
- `keyword_channel`: `email`, `web_search` — which Add Jobs tab a
  `recommendation_keywords` row seeds
- `employment_type`: `remote`, `hybrid`, `onsite` — `users.employment_types`
- `agent_run_type`: `email_check`, `web_search`, `candidate_analysis`
- `agent_run_status`: `running`, `done`, `failed`

## Seed data

[`db/init/02_seed.sql`](../db/init/02_seed.sql) inserts one `users` row for
local development — real user management (more than one user, a proper
signup flow) is future work, not needed while this is a single-user system
run by its own developer. No other seed data: jobs/feedback/etc. are
populated by using the app, not fixtures.

## Future considerations

- Once the schema is churning more often, move from the single init script
  to a migration tool (e.g. Alembic) rather than hand-editing
  `01_schema.sql` in place.
- If candidate-to-job semantic matching is added later, consider `pgvector`
  for embeddings rather than overloading `match_score`.
