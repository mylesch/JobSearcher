-- JobSearcher database schema.
-- See docs/database-schema.md for the documented design.
-- Only runs automatically against an empty data directory (Postgres image
-- behaviour) -- not re-applied on every container restart.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TYPE role_class AS ENUM ('internal', 'vendor', 'consultant');
CREATE TYPE job_status AS ENUM ('new', 'reviewed', 'applied', 'rejected', 'archived');
CREATE TYPE job_availability AS ENUM ('open', 'closed', 'unknown');
CREATE TYPE skill_kind AS ENUM ('required', 'nice_to_have');
CREATE TYPE skill_match_status AS ENUM ('matched', 'gap', 'unclear');
CREATE TYPE discovery_channel AS ENUM ('web_search', 'email', 'manual');
CREATE TYPE keyword_channel AS ENUM ('email', 'web_search');
CREATE TYPE employment_type AS ENUM ('remote', 'hybrid', 'onsite');
CREATE TYPE agent_run_type AS ENUM (
    'email_check', 'web_search', 'candidate_analysis', 'job_repull', 'job_rematch'
);
CREATE TYPE agent_run_status AS ENUM ('running', 'done', 'failed');
-- Whether the Job Extraction Agent's last attempt on this job succeeded or
-- exhausted every automated fetch tier -- see docs/database-schema.md.
CREATE TYPE job_extraction_state AS ENUM ('ok', 'needs_manual_fetch');
-- Diagnostic only (not filtered/sorted on): which tier actually produced
-- the job's current full_text.
CREATE TYPE job_extraction_source AS ENUM (
    'direct_fetch',
    'linkedin_direct',
    'ats_greenhouse',
    'ats_lever',
    'tavily_page',
    'tavily_snippet',
    'manual_extension',
    'manual_paste'
);

CREATE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT NOT NULL UNIQUE,
    display_name TEXT,
    analysis_instructions TEXT,
    -- Structured inputs to the Candidate Analysis Agent, alongside
    -- analysis_instructions -- baked into the generated keyword phrasing
    -- itself (e.g. "Solution Architect Oxford UK remote"), since nothing
    -- downstream applies them as a separate filter.
    location TEXT,
    employment_types employment_type[] NOT NULL DEFAULT '{}',
    -- The Add Jobs tabs' own remembered search-box contents, kept separate
    -- from recommendation_keywords (the Candidate Profile's suggested
    -- baseline) so edits there stick without running a search. NULL means
    -- "never customized on that tab, follow the latest suggestion"; the
    -- "Reset to suggested searches" button sets these back to a snapshot
    -- of the current suggestion.
    draft_email_keywords JSONB,
    draft_web_search_keywords JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE candidate_documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    doc_type TEXT NOT NULL,
    title TEXT,
    content TEXT NOT NULL,
    file_name TEXT,
    mime_type TEXT,
    file_data BYTEA,
    source_url TEXT,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_candidate_documents_user_id ON candidate_documents(user_id);

-- The Candidate Analysis Agent's output is a *search keyword*
-- recommendation, not a job recommendation -- see docs/database-schema.md.
-- Its rationale lives here; the actual suggested keywords (two independent
-- lists, one per search channel) live in recommendation_keywords below.
CREATE TABLE keyword_recommendations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    notes TEXT,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_keyword_recommendations_user_id ON keyword_recommendations(user_id);

CREATE TABLE recommendation_keywords (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    recommendation_id UUID NOT NULL REFERENCES keyword_recommendations(id) ON DELETE CASCADE,
    channel keyword_channel NOT NULL,
    keyword TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_recommendation_keywords_recommendation_id ON recommendation_keywords(recommendation_id);

-- Background-triggered agent runs started from the UI (Check Emails,
-- Search the Web, Regenerate search keyword recommendations). A thin
-- UI-facing status record, not an execution trace -- see
-- docs/database-schema.md.
CREATE TABLE agent_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    run_type agent_run_type NOT NULL,
    status agent_run_status NOT NULL DEFAULT 'running',
    keywords JSONB,
    -- Only for job_repull/job_rematch: the job ids this bulk run applies
    -- to, resolved once (from an explicit selection or a "select all
    -- matching filters" snapshot) at the moment the run started.
    target_job_ids JSONB,
    result_summary JSONB,
    progress TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

CREATE INDEX idx_agent_runs_user_type_started
    ON agent_runs(user_id, run_type, started_at DESC);

-- At most one in-flight run per (user, run_type) at a time.
CREATE UNIQUE INDEX idx_agent_runs_one_active_per_type
    ON agent_runs(user_id, run_type)
    WHERE status = 'running';

CREATE TABLE jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    recommendation_id UUID REFERENCES keyword_recommendations(id) ON DELETE SET NULL,
    dedupe_key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    company TEXT,
    location TEXT,
    url TEXT,
    overview TEXT,
    responsibilities TEXT,
    requirements TEXT,
    -- Free text, not structured -- postings state pay in wildly different
    -- forms (a range, a day rate, "DOE", a currency other than GBP), and
    -- this is for display only, not filtering/sorting.
    salary TEXT,
    -- Full extracted posting text, set by the Job Extraction Agent --
    -- kept separate from the human-facing overview/responsibilities above.
    full_text TEXT,
    role_class role_class,
    -- Set by the Job Extraction Agent; independent of status below, which
    -- is otherwise always user-set -- except that a posting found 'closed'
    -- here auto-archives status too (out of 'new'/'reviewed' only; see
    -- save_job_extraction).
    availability_status job_availability NOT NULL DEFAULT 'unknown',
    availability_note TEXT,
    -- Fetch-pipeline state, independent of both availability_status (the
    -- posting's own state) and status below (user-driven workflow state).
    -- 'ok' is the default/steady state, not "already extracted". Any
    -- successful extraction (any tier, any source) resets this to 'ok' and
    -- clears extraction_note/extraction_failed_at -- see
    -- docs/database-schema.md.
    extraction_state job_extraction_state NOT NULL DEFAULT 'ok',
    extraction_source job_extraction_source,
    -- The actual page fetched/searched to produce full_text/overview/etc,
    -- when that differs from jobs.url itself (e.g. a Tavily or ATS result
    -- found via the title/company, not the job's own link) -- so "where did
    -- this text come from" is answerable without guessing from
    -- extraction_source alone. Null for the direct/linkedin_direct tiers
    -- (jobs.url already answers it there) and for a manual HTML submission
    -- (no fetch happened at all).
    extraction_source_url TEXT,
    extraction_note TEXT,
    extraction_failed_at TIMESTAMPTZ,
    match_score NUMERIC(5, 2) CHECK (match_score BETWEEN 0 AND 100),
    match_rationale TEXT,
    status job_status NOT NULL DEFAULT 'new',
    discovered_via discovery_channel NOT NULL,
    raw_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    extracted_at TIMESTAMPTZ,
    analyzed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_jobs_recommendation_id ON jobs(recommendation_id);
CREATE INDEX idx_jobs_status ON jobs(status);
CREATE INDEX idx_jobs_role_class ON jobs(role_class);
CREATE INDEX idx_jobs_extraction_state ON jobs(extraction_state) WHERE extraction_state = 'needs_manual_fetch';

CREATE TRIGGER trg_jobs_updated_at
    BEFORE UPDATE ON jobs
    FOR EACH ROW
    EXECUTE FUNCTION set_updated_at();

-- Structured skills breakdown (Job Extraction Agent) with a per-skill
-- match verdict against the candidate (Candidate Match Agent). A re-pull
-- merges into this table by skill text rather than replacing it wholesale,
-- so match_status/match_notes survive for skills that didn't change --
-- see docs/database-schema.md.
CREATE TABLE job_skills (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    skill TEXT NOT NULL,
    kind skill_kind NOT NULL,
    match_status skill_match_status,
    match_notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_job_skills_job_id ON job_skills(job_id);

-- agent_run_id ties a sighting back to the background run that produced
-- it, so the Add Jobs page can show "just the jobs this run touched"
-- (including re-sighted, not just brand-new, jobs). Null for manual adds,
-- which have no agent_runs row.
CREATE TABLE job_sightings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    agent_run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
    channel discovery_channel NOT NULL,
    source_ref TEXT,
    raw_payload JSONB,
    source_dated_at TIMESTAMPTZ,
    seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_job_sightings_job_id ON job_sightings(job_id);
CREATE INDEX idx_job_sightings_agent_run_id ON job_sightings(agent_run_id);

CREATE TABLE job_feedback (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    feedback TEXT NOT NULL,
    rating SMALLINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_job_feedback_job_id ON job_feedback(job_id);

-- Every Gmail message the email agent has examined, hit or not. Distinct
-- from job_sightings.source_ref, which only records messages that actually
-- produced a job hit: this table is what stops the agent from re-fetching
-- and re-analyzing the same no-hit marketing emails on every run. Backed
-- up by a Gmail label (applied to the same messages) that excludes them
-- from the Gmail search itself; this table is the durable record if that
-- label is ever removed or missed.
CREATE TABLE processed_emails (
    message_id TEXT PRIMARY KEY,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
