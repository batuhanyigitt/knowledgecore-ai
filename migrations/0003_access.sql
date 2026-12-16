-- The cluster-wide group has no credentials. Provision application logins separately.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'kc_reader') THEN
        CREATE ROLE kc_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
    ELSIF EXISTS (SELECT FROM pg_roles WHERE rolname = 'kc_reader'
                  AND (rolsuper OR rolbypassrls OR rolcanlogin OR rolcreaterole OR rolcreatedb OR rolinherit)) THEN
        RAISE EXCEPTION 'incompatible kc_reader role';
    END IF;
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO kc_reader', current_schema());
END $$;

GRANT SELECT ON chunks, embedding_models TO kc_reader;
ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE chunks FORCE ROW LEVEL SECURITY;
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;

-- Keep the migration owner able to ingest and re-embed under FORCE RLS.
CREATE POLICY maintain_chunks ON chunks TO CURRENT_USER USING (true) WITH CHECK (true);
CREATE POLICY maintain_documents ON documents TO CURRENT_USER USING (true) WITH CHECK (true);

-- No direct documents grant: its private metadata includes canaries.
CREATE POLICY principal_can_read ON chunks FOR SELECT TO kc_reader
USING (
    tenant_id = current_setting('app.tenant_id', true)
    AND status = 'active'
    AND access_rank <= CASE current_setting('app.clearance_rank', true)
        WHEN '0' THEN 0 WHEN '1' THEN 1 WHEN '2' THEN 2 ELSE -1 END
);
