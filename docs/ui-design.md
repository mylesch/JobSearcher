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
    AddJob["Add Jobs (Manual URL / Check Emails / Search the Web tabs)"]
    Candidate["Candidate Profile"]
    ManualFetch["Needs Manual Fetch"]

    JobList -->|click a row| JobDetail
    JobDetail -->|back| JobList
    JobList -->|"Add jobs"| AddJob
    AddJob -->|"view in full list"| JobList
    JobList -->|nav| Candidate
    Candidate -->|nav| JobList
    JobList -->|nav| ManualFetch
    ManualFetch -->|nav| JobList
    ManualFetch -->|click a row| JobDetail
```

## Pages

### Job List (home)

**Purpose:** use case "User reviews retrieved jobs" — the main landing page.

**Data shown:** one row per `jobs` record — title, company, location,
`salary`, `match_score`, the candidate's current rating (most recent
non-null `job_feedback.rating`), `status`, an availability badge when
`availability_status` isn't `open`, `discovered_via`, `first_seen_at`.

**Actions / inputs:**
- Filter: `status` (multi-select), `role_class`, minimum `match_score`,
  `discovered_via`, free-text search on title/company.
- Sort by clicking any column header (title, company, location,
  `match_score`, `status`, `discovered_via`, `first_seen_at`); clicking the
  active column again flips direction, clicking a different one switches to
  it at descending.
- Click a row -> Job Detail.
- "Add jobs" button -> Add Jobs.
- Per-row status control (`new`/`reviewed`/`applied`/`rejected`/
  `archived`) -> updates `jobs.status` without leaving the list. No reason
  is required for any status, including Rejected -- feedback is always a
  separate, optional action (below).
- Per-row "Add feedback" action, independent of status — opens an inline
  composer (free-text + optional 1-5 rating) -> new `job_feedback` row.
  Works on any job regardless of its current status, not just when
  rejecting.
- **Checkbox per row, plus a "select all" in the header.** "Select all"
  selects every job matching the *current filters*, not just the rows
  scrolled into view so far -- the bulk actions below act on that full
  resolved set. Selecting at least one row reveals a **bulk action bar**,
  fixed to the bottom of the viewport (`BulkActionBar`) so it stays
  reachable while scrolling a long list, same reasoning as Job Detail's
  own action bar staying reachable without scrolling back up:
  - **Set status** — same five statuses as the per-row control, applied
    to every selected job; no reason required even for Rejected.
  - **Rating + feedback + Save** — same fields as Job Detail's action bar
    (1-5 rating, free-text note), applied as one new `job_feedback` row
    per selected job (`POST /api/jobs/bulk-feedback`); any of the selected
    jobs still `new` is bumped to `reviewed`, same reasoning as the
    single-job Save. A separate action from "Set status" above -- unlike
    Job Detail's single Save, there's no one shared "current status"
    across a mixed selection to compare a bulk status choice against, so
    applying a status here is always its own explicit action.
  - **Re-pull** — re-runs the Job Extraction Agent on every selected job
    (re-fetches the page, refreshes `full_text`/`overview`/
    `responsibilities`/`job_skills`/`availability_status`), then re-runs
    the Candidate Match Agent against that fresh content -- a Re-pull
    that succeeds but doesn't also re-match would leave `match_score`/
    `match_rationale` scored against content that no longer exists. A
    match failure doesn't count against a job's re-pull outcome (the
    fetch/extraction already succeeded) and can be retried with Re-match.
    Runs as a background `agent_runs` row (`run_type = job_repull`), same
    running/done/failed + progress pattern as Check Emails/Search the Web.
  - **Re-match** — re-runs the Candidate Match Agent on every selected job
    (no re-fetch), for when only the candidate's profile has changed and
    the posting's own content doesn't need refreshing. Background
    `agent_runs` row, `run_type = job_rematch`.
  - More bulk actions can be added to this bar later without changing the
    selection mechanism.
- Infinite scroll (not paginated) as the job count grows.
- Header shows a count of jobs matching the current filters (`GET
  /api/jobs`'s `total`, a `count(*)` over the same `WHERE` clause as the
  page itself -- not just the loaded page's row count).

### Job Detail

**Purpose:** use case "User reviews retrieved jobs and provides feedback".

**Presentation:** opened from any job list (Job List, Add Jobs' result
tabs, Needs Manual Fetch) as a **dialog over that list**, not a page
navigation -- the list underneath stays mounted, so its filters, sort,
scroll position, and bulk-selection checkboxes survive dismissing the
dialog untouched. Dismiss via the dialog's close button, Escape, or an
outside click; any of them just closes the dialog, nothing more.
Reached via a direct link (not from a list) it still renders as an
ordinary full page instead, since there's no list underneath to overlay --
same content either way.

**Data shown:** full `jobs` record (overview, `salary` when the posting
states one, responsibilities, requirements, `role_class`, `match_score`,
`match_rationale`, an availability badge + `availability_note` when not
`open`, link to `url`),
the `job_skills` breakdown -- required and nice-to-have skills, each as
its own **table** (columns: skill, `match_status` matched/gap/unclear,
`match_notes`) once the Candidate Match Agent has run -- the full
extracted posting text (`full_text`, collapsed by default, expandable),
its `job_sightings` history (channel + `seen_at`), and existing
`job_feedback` entries including each one's rating.

**Actions / inputs:**
- **Action bar** — status, the candidate's own 1-5 rating, and a
  free-text feedback note, combined into a single bar bound to shared
  state and rendered **twice**: once above the fold and again at the end
  of the posting, so a reaction right after reading the full text doesn't
  need a scroll back up.
  - Status (`new`/`reviewed`/`applied`/`rejected`/`archived`) applies
    immediately on change, same as Job List -- no reason required for any
    status.
  - Rating and feedback text share one "Save" button, which is enabled
    once either is filled in -- a rating alone, with no note, is a valid
    submission (`POST /api/jobs/{id}/feedback` with `feedback: ""`).
    Existing feedback is a **history** (a job can pick up a feedback row
    from Job List and another from here, independently of status); new
    entries append, existing ones aren't edited in place, matching how
    `job_feedback` is modelled (no `updated_at`).
- **Re-pull** — re-runs the Job Extraction Agent on just this job, then
  the Candidate Match Agent against the fresh content (same reasoning as
  bulk Re-pull above). Starts a one-job `POST /api/agent-runs/job_repull`
  run (`job_ids: [this job's id]`) and polls it, same mechanism as the bulk
  action bars and Add Jobs' Check Emails/Search the Web tabs -- shown as a
  progress string next to the button while running, since the tiered fetch
  chain (ATS → Tavily → LinkedIn-direct → manual) can take a while. Shares
  the same per-`run_type` concurrent-run guard as the bulk bars, so it
  409s if a `job_repull` run is already in progress elsewhere.
- **Re-match** — re-runs the Candidate Match Agent on just this job, also
  via a one-job `agent_runs` run (`job_rematch`) polled the same way, with
  no re-fetch -- for re-scoring existing content (e.g. after a candidate
  profile change) without touching extraction.
- **Needs manual fetch banner** — shown only when `extraction_state =
  'needs_manual_fetch'`: `extraction_note` plus a paste-HTML box and
  Submit button (`POST /api/jobs/{id}/manual-fetch`), the generic
  resolution path for any job on the Needs Manual Fetch page. For a
  LinkedIn job the browser extension's one-click capture is the easier
  route (hits a separate endpoint keyed by the LinkedIn job id, not this
  job id); the paste box is what the extension can't cover -- any other
  source, or a LinkedIn page the extension isn't installed for.
- Link out to the original posting.
- Back to Job List (full-page view only -- the dialog just dismisses).

### Add Jobs

**Purpose:** use case "User adds jobs to the system" (manual URL), plus
use case "Agents search for available jobs" — this is also where the
Research Agent and Email Job Ingest Agent are triggered from the UI.
**Three tabs**, one per action, each independent:

1. **Manual URL** — single-URL manual add.
2. **Check Emails** — runs the Email Job Ingest Agent's Gmail search.
3. **Search the Web** — runs the Research Agent's web search.

All three tabs share the same output shape: once an action finishes, its
results are shown as a **job-list view** — same row rendering and
per-row status/feedback controls as Job List — scoped to just the jobs
that action touched, not the full list and not a bare "saved"/"done"
message.

**Data shown:**
- **Check Emails** / **Search the Web** tabs: the latest `agent_runs` row
  for that `(user, run_type)` — status (running / done / failed), and
  once `done`, a job-list view scoped to jobs with a `job_sightings` row
  tagged with that run's `agent_run_id` (includes jobs that already
  existed and were just re-sighted by this run, not only brand-new ones).
  Backed by the database, not local React state, so it's still correct
  after navigating away to Job List and back, or reloading. The search
  boxes themselves (below) are also backed by the database (each tab's
  own `draft_*_keywords` column), so edits there survive reload too.
- **Manual URL** tab: no `agent_runs` row (it's synchronous) — the
  created/updated job comes back directly in the request response.

**Actions / inputs:**
- **Manual URL:** a URL field + Submit. Runs **synchronously** — the
  Job Matcher, then the Job Extraction Agent, then the Candidate Match
  Agent all run on this one URL before the request returns, so title,
  company, location, overview, `job_skills`, and `match_score` all come
  back populated, not typed by hand. Creates a `jobs` row with
  `discovered_via = manual`. On success, show the result as a one-row
  job-list view (click through to Job Detail as normal), not a bare
  "saved" message.
- **Check Emails** and **Search the Web** both follow the same pattern,
  but with **independent, differently-worded sets of searches** — the
  Candidate Analysis Agent's **suggested searches** are two separate
  lists (one phrased for a Gmail search, one for a web search), not one
  shared list reused on both tabs:
  - **Search boxes:** one editable text box per search, add ("+ Add
    search") and delete ("x") controls -- the same editor used on the
    Candidate Profile page's own suggested-searches lists (shared
    `KeywordEditor` component). Not width-capped like Manual URL's card,
    since a search phrase can run well past what a narrower box would
    show; a box also expands vertically, wrapping onto as many lines as
    its full text needs, while focused (tap or click into it), then
    collapses back to one line on blur -- works the same with touch
    (e.g. iPad) as with a mouse, unlike a hover-only tooltip. On first
    ever use, pre-filled from the
    latest suggestion (`recommendation_keywords` rows for that tab's
    channel); after that, from the tab's own remembered contents
    (`users.draft_email_keywords` / `draft_web_search_keywords`), which
    every edit here updates (debounced) regardless of whether a search is
    ever run. A **"Reset to suggested searches"** button next to Search
    overwrites the boxes (and the remembered contents) with a fresh
    snapshot of the current suggestion from the Candidate Profile page --
    the only thing that pulls that suggestion back in once a tab has its
    own edits.
  - **Search button:** disabled when there are no non-empty boxes, or
    when a run of this tab's `run_type` is already in flight (enforced at
    the DB level by `agent_runs`' partial unique index, so this also
    protects against e.g. a second browser tab). On click, submits the
    current box contents verbatim as this run's search terms
    (`agent_runs.keywords`): one Gmail search per box for Check Emails
    (`discovered_via = email`), one web search per box for Search the Web
    (`discovered_via = web_search`). Neither agent decides its own search
    terms any more — it runs exactly what's in the approved boxes.
  - **Status:** same running/done/failed pattern as before, polled from
    the latest `agent_runs` row for that `run_type`.
  - **Results:** once `done`, the scoped job-list view described above
    (not just `result_summary` text). A row for a job that already
    existed before this run (re-sighted, not newly found) is greyed out
    with an "(already tracked)" note next to its title, and a one-line
    banner above the table explains this whenever at least one such row
    is present -- so a run's genuinely new findings are visually
    distinguishable from jobs it just found again. See the `is_new`
    design note in [database-schema.md](database-schema.md). The Job
    Extraction Agent and Candidate Match Agent only run on the genuinely
    new rows here -- a re-sighted job isn't re-pulled or re-matched just
    because a search happened to find it again; use the Jobs page's bulk
    Re-pull/Re-match for that.

Reachable from Job List via an "Add jobs" link/button (see site map) —
the two background triggers aren't duplicated on Job List itself.

### Candidate Profile

**Purpose:** use case "Upload supporting docs" (CV, LinkedIn, other) plus
free-text instructions to the analysis agent. **First page being built.**

**Data shown:** list of uploaded `candidate_documents` (type, title,
filename, uploaded date) each with a download link; the user's
`location`, `employment_types`, and `analysis_instructions`; the latest
**suggested searches** (`keyword_recommendations.notes`, read-only, plus
its two `recommendation_keywords` lists — one labelled "Email searches",
one "Web searches"). Labelled as suggested searches, not job
recommendations, since the agent isn't recommending specific jobs — only
the terms to search for.

**Actions / inputs:**
- Upload control per doc type (CV / LinkedIn / Other). On upload: the
  original file is stored as-is (`file_name`/`mime_type`/`file_data`) and
  plain text is extracted from it into `content` for the agent to read —
  both happen from a single upload action, not two separate steps.
- Download link per document, serving the stored `file_data` back as-is.
- Structured inputs to the Candidate Analysis Agent, saved together (one
  Save button, no agent run needed to persist them — they're just read by
  the agent next time it runs): a `location` text field, an
  `employment_types` multi-select (remote / hybrid / on-site), and a
  free-text `analysis_instructions` box. Location and employment type are
  baked into the agent's generated search phrasing itself (e.g.
  "Solution Architect Oxford UK remote hybrid") rather than applied as a
  separate filter anywhere downstream — neither the Research Agent nor
  the Email Job Ingest Agent does any filtering beyond running each
  approved search verbatim.
- **Email searches** and **Web searches** are each editable here (same
  `KeywordEditor` add/delete/edit boxes as the Add Jobs tabs, including
  the expand-on-focus behavior for a box too narrow to show its full
  text), with their own "Save searches" button — updates
  `recommendation_keywords` for the *latest* recommendation in place
  (`update_recommendation_searches`), not a new recommendation row. This
  is the baseline the Add Jobs tabs' own "Reset to suggested searches"
  buttons pull from -- editing and saving here is the only way to change
  what that reset produces, short of a full regeneration. Unlike the rest
  of this page's cards, this one isn't width-capped, for the same reason
  as the Add Jobs search boxes.
- "Regenerate suggested searches" button (re-runs the Candidate Analysis
  Agent) — same background/poll/status/disabled-while-running pattern as
  Add Jobs' two triggers, `agent_runs(run_type = 'candidate_analysis')`.
  Replaces both lists outright: it inserts a new `keyword_recommendations`
  row (with fresh `recommendation_keywords` for both channels), discards
  this page's in-progress edits in favor of the fresh suggestion, and
  everywhere that reads "the latest" recommendation — this page and both
  Add Jobs tabs (if reset to it) — switches to it. The superseded row/
  searches aren't deleted, just no longer the one anything reads.

### Needs Manual Fetch

**Purpose:** fallback for use case "Agents search for available jobs" /
"Job Extraction Agent" — lists jobs whose automated extraction has
exhausted every fetch tier (ATS lookup, Tavily search, and -- for
LinkedIn -- the direct/guest-endpoint chain; see
[database-schema.md](database-schema.md)'s `extraction_state` design
note), and gives the user a way to resolve them by hand. Deliberately
uniform: any job whose extraction permanently fails lands here, not just
LinkedIn ones.

**Data shown:** same row rendering as Job List (`JobResultsTable`),
scoped to jobs with `extraction_state = 'needs_manual_fetch'`.

**Actions / inputs:**
- Same checkbox-per-row/select-all-matching selection as Job List, and
  the same fixed-to-bottom `BulkActionBar` shell, but with only one bulk
  action -- **Re-pull**, since retrying the tiered fetch chain is free
  and self-clears the flag on any job it succeeds on. No bulk
  status/feedback actions here; those stay on Job List.
- Click a row -> Job Detail, where the actual resolution happens (below).
- Reachable from the top nav (`PageShell`), not from Job List, since it's
  a queue to work through rather than part of the main review flow.

**Open questions:**
- Whether this page needs its own filters (e.g. by `discovered_via`) once
  the queue is large enough for that to matter -- not needed at today's
  expected volume.

## Out of scope for this doc

- Visual design / styling / component library choice.
- Auth — single-user system per the `users` table's design note in
  [database-schema.md](database-schema.md).
