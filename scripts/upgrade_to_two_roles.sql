-- Move an existing single-role installation to the two-role shape.
--
--   psql "$DATABASE_URL_OWNER" \
--     -v migrate_password="..." -v app_password="..." -v dbname=<database> \
--     -f scripts/upgrade_to_two_roles.sql
--
-- Run it during a maintenance window. It reassigns ownership of every table and sequence in
-- public to nexora_migrate and grants nexora_app row access. The running app keeps working
-- while the statements run, but its connection is still the old owner: point DATABASE_URL at
-- nexora_app and MIGRATION_DATABASE_URL at nexora_migrate, then restart, or the app will
-- refuse to start because its role still owns the audit table.

-- ON_ERROR_STOP: a missing variable would otherwise fail the CONNECT grant and let the
-- run carry on to the ownership move as if it had worked.
\set ON_ERROR_STOP on

-- \gexec, not a DO block: psql does not substitute :'variables' inside dollar-quoted text.
SELECT format('CREATE ROLE nexora_migrate LOGIN PASSWORD %L', :'migrate_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_migrate') \gexec
SELECT format('CREATE ROLE nexora_app LOGIN PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') \gexec

GRANT CONNECT ON DATABASE :"dbname" TO nexora_migrate, nexora_app;
GRANT USAGE, CREATE ON SCHEMA public TO nexora_migrate;
GRANT USAGE ON SCHEMA public TO nexora_app;

-- Ownership moves to the migration role, so the serving role is never the owner. Over
-- pg_class rather than pg_tables, so a view or a partitioned table added later is not silently
-- left behind, and skipping every object that is owned by another one: ALTER SEQUENCE on a
-- sequence tied to a table column is refused ("cannot change owner of sequence") even though
-- the table loop would have moved it, and it follows its table anyway. A partition carries the
-- same deptype 'a' row to its parent, so it is skipped too - correct, because ALTER on the
-- parent recurses to its partitions. Foreign tables, functions and types are not covered: this
-- schema has none, and widening the loop is a separate change.
DO $$
DECLARE item record;
BEGIN
  FOR item IN
    SELECT c.relname, c.relkind
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
      AND NOT EXISTS (
        SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype IN ('a', 'i')
      )
    ORDER BY c.relkind
  LOOP
    EXECUTE format(
      'ALTER %s public.%I OWNER TO nexora_migrate',
      CASE item.relkind
        WHEN 'S' THEN 'SEQUENCE'
        WHEN 'v' THEN 'VIEW'
        WHEN 'm' THEN 'MATERIALIZED VIEW'
        ELSE 'TABLE'
      END,
      item.relname
    );
  END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO nexora_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrate IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrate IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO nexora_app;

-- Last, after every blanket grant: the upgrade must not hand back the hole it exists to close.
-- GRANT ... ON ALL TABLES above includes audit_logs and audit_chain_checkpoints.
REVOKE UPDATE, DELETE ON audit_logs FROM nexora_app;
REVOKE UPDATE, DELETE ON audit_chain_checkpoints FROM nexora_app;
GRANT SELECT, INSERT ON audit_logs TO nexora_app;
GRANT SELECT, INSERT ON audit_chain_checkpoints TO nexora_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
