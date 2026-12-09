-- Local dev seed data. See docs/database-schema.md "Seed data".
-- Only runs automatically against an empty data directory (Postgres image
-- behaviour) -- not re-applied on every container restart.

INSERT INTO users (email, display_name)
VALUES ('myles@jobsearcher.local', 'Myles')
ON CONFLICT (email) DO NOTHING;
