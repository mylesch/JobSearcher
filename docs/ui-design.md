# UI Design

High-level design for the GUI component in [CLAUDE.md](../CLAUDE.md),
covering uploading candidate docs, adding jobs (manually or by triggering
the Research Agent / Email Job Ingest Agent), and reviewing jobs/giving
feedback. This document fixes
*pages and what's on them* — site map, what each screen shows, and what
buttons/inputs it has. It does not cover visual design (colors, layout,
component library) or API request/response shapes; those are separate
concerns once the pages here are agreed.

## Document format

Each page gets a subsection with:

- **Purpose** — which CLAUDE.md use case it serves.
- **Data shown** — what's displayed, and which [database table](database-schema.md)
  it comes from.
- **Actions / inputs** — buttons, fields, and what each one does.
- **Open questions** — anything not yet decided.

## Site map

```mermaid
graph TD
    JobList["Job List (home)"]
    JobDetail["Job Detail"]
    AddJob["Add Jobs"]
    Candidate["Candidate Profile"]

    JobList -->|click a row| JobDetail
    JobDetail -->|back| JobList
    JobList -->|"Add jobs"| AddJob
    AddJob -->|save / run complete| JobList
    JobList -->|nav| Candidate
    Candidate -->|nav| JobList
```

## Pages

### Job List (home)

**Purpose:** use case "User reviews retrieved jobs" — the main landing page.

**Data shown:** one row per `jobs` record — title, company, location,
`match_score`, `status`, `discovered_via`, `first_seen_at`.

**Actions / inputs:**
- Filter: `status` (multi-select), `role_class`, minimum `match_score`,
  `discovered_via`, free-text search on title/company.
- Sort by `match_score` or `first_seen_at`.
- Click a row -> Job Detail.
- "Add jobs" button -> Add Jobs.
- Per-row status control (`new`/`reviewed`/`applied`/`rejected`/
  `archived`) -> updates `jobs.status` without leaving the list.
  Setting status to **Rejected** opens an inline prompt for a reason,
  which saves as a `job_feedback` row alongside the status change (you
  can't reject without saying why).
- Per-row "Add feedback" action, independent of status — opens an inline
  composer (free-text + optional rating) -> new `job_feedback` row. Works
  on any job regardless of its current status, not just when rejecting.
- Infinite scroll (not paginated) as the job count grows.

### Job Detail

**Purpose:** use case "User reviews retrieved jobs and provides feedback".

**Data shown:** full `jobs` record (overview, responsibilities,
requirements, `role_class`, `match_score`, `match_rationale`, link to
`url`), its `job_sightings` history (channel + `seen_at`), and existing
`job_feedback` entries.

**Actions / inputs:**
- Status control (`new`/`reviewed`/`applied`/`rejected`/`archived`) —
  same Reject-requires-a-reason behavior as on Job List.
- Feedback: shown as a **history** (a job can pick up a feedback row from
  Job List and another from here, independently of status), each entry
  with its free-text note, optional rating, and timestamp. New entries
  append; existing entries aren't edited in place, matching how
  `job_feedback` is modelled (no `updated_at`).
- Link out to the original posting.
- Back to Job List.

### Add Jobs

**Purpose:** use case "User adds jobs to the system" (manual URL), plus
use case "Agents search for available jobs" — this is also where the
Research Agent and Email Job Ingest Agent are triggered from the UI.
Three independent actions on one page:

1. **Add Job URL** — single-URL manual add.
2. **Check Emails** — runs the Email Job Ingest Agent's deterministic
   Gmail search.
3. **Search the Web** — runs the Research Agent's web search.

**Data shown:** for **Check Emails** and **Search the Web**, the latest
`agent_runs` row for that `(user, run_type)` — status (running / done /
failed) + `result_summary` (e.g. "N new jobs found") — no history beyond
the latest run. Backed by the database, not local React state, so it's
still correct if the user navigates away to Job List and back, or
reloads the page.

**Actions / inputs:**
- **Add Job URL:** a URL field + Submit. Runs **synchronously** — the
  same extraction/analysis pipeline used on web/email hits (Job Matcher
  + Job Analysis Agent) runs on this one URL before the request returns,
  so title, company, location, overview, and `match_score` come back
  populated, not typed by hand. Creates a `jobs` row with
  `discovered_via = manual`. On success, show the result inline (or jump
  to Job Detail) rather than a bare "saved" message.
- **Check Emails:** a single button. Triggers the Email Job Ingest Agent
  against Gmail (`discovered_via = email`), runs in the **background** as
  an `agent_runs(run_type = 'email_check')` row; the page polls and shows
  running/done/failed + summary. Button is disabled while a run of this
  type is already in flight (enforced at the DB level by `agent_runs`'
  partial unique index, so this also protects against e.g. a second
  browser tab).
- **Search the Web:** a single button, same background/poll/status/
  disabled-while-running behavior, `run_type = 'web_search'`,
  `discovered_via = web_search`.

Reachable from Job List via an "Add jobs" link/button (see site map) —
the two background triggers aren't duplicated on Job List itself.

### Candidate Profile

**Purpose:** use case "Upload supporting docs" (CV, LinkedIn, other) plus
free-text instructions to the analysis agent. **First page being built.**

**Data shown:** list of uploaded `candidate_documents` (type, title,
filename, uploaded date) each with a download link; the user's
`analysis_instructions`; the latest `candidate_recommendations` (target
roles, location, notes).

**Actions / inputs:**
- Upload control per doc type (CV / LinkedIn / Other). On upload: the
  original file is stored as-is (`file_name`/`mime_type`/`file_data`) and
  plain text is extracted from it into `content` for the agent to read —
  both happen from a single upload action, not two separate steps.
- Download link per document, serving the stored `file_data` back as-is.
- Free-text box for `users.analysis_instructions`, saved directly (no
  agent run needed to persist it — it's just read by the Candidate
  Analysis Agent next time it runs).
- "Regenerate recommendation" button (re-runs the Candidate Analysis
  Agent) — same background/poll/status/disabled-while-running pattern as
  Add Jobs' two triggers, `agent_runs(run_type = 'candidate_analysis')`.

## Out of scope for this doc

- Visual design / styling / component library choice.
- Auth — single-user system per the `users` table's design note in
  [database-schema.md](database-schema.md).
