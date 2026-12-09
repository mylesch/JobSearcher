-- JobSearcher database schema.
-- See docs/database-schema.md for the documented design.
-- Only runs automatically against an empty data directory (Postgres image
-- behaviour) -- not re-applied on every container restart.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TYPE role_class AS ENUM ('internal', 'vendor', 'consultant');
CREATE TYPE job_status AS ENUM ('new', 'reviewed', 'applied', 'rejected', 'archived');
CREATE TYPE discovery_channel AS ENUM ('web_search', 'email', 'manual');
CREATE TYPE agent_run_type AS ENUM ('email_check', 'web_search', 'candidate_analysis');
CREATE TYPE agent_run_status AS ENUM ('running', 'done', 'failed');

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

CREATE TABLE candidate_recommendations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_roles TEXT NOT NULL,
    location TEXT,
    radius_miles INT,
    include_remote BOOLEAN NOT NULL DEFAULT true,
    include_hybrid BOOLEAN NOT NULL DEFAULT true,
    notes TEXT,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_candidate_recommendations_user_id ON candidate_recommendations(user_id);

CREATE TABLE jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    recommendation_id UUID REFERENCES candidate_recommendations(id) ON DELETE SET NULL,
    dedupe_key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    company TEXT,
    location TEXT,
    url TEXT,
    overview TEXT,
    responsibilities TEXT,
    requirements TEXT,
    role_class role_class,
    match_score NUMERIC(5, 2) CHECK (match_score BETWEEN 0 AND 100),
    match_rationale TEXT,
    status job_status NOT NULL DEFAULT 'new',
    discovered_via discovery_channel NOT NULL,
    raw_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    analyzed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_jobs_recommendation_id ON jobs(recommendation_id);
CREATE INDEX idx_jobs_status ON jobs(status);
CREATE INDEX idx_jobs_role_class ON jobs(role_class);

CREATE TRIGGER trg_jobs_updated_at
    BEFORE UPDATE ON jobs
    FOR EACH ROW
    EXECUTE FUNCTION set_updated_at();

CREATE TABLE job_sightings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    channel discovery_channel NOT NULL,
    source_ref TEXT,
    raw_payload JSONB,
    source_dated_at TIMESTAMPTZ,
    seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_job_sightings_job_id ON job_sightings(job_id);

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

-- Background-triggered agent runs started from the UI (Check Emails,
-- Search the Web, later Regenerate recommendation). A thin UI-facing
-- status record, not an execution trace -- see docs/database-schema.md.
CREATE TABLE agent_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    run_type agent_run_type NOT NULL,
    status agent_run_status NOT NULL DEFAULT 'running',
    result_summary JSONB,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

CREATE INDEX idx_agent_runs_user_type_started
    ON agent_runs(user_id, run_type, started_at DESC);

-- At most one in-flight run per (user, run_type) at a time.
CREATE UNIQUE INDEX idx_agent_runs_one_active_per_type
    ON agent_runs(user_id, run_type)
    WHERE status = 'running';
