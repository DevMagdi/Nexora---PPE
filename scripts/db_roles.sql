-- Two database roles instead of one.
--
-- The application's role reads and writes rows. The migration role owns the schema and is the
-- only one that may create or drop a table. Splitting them means a stolen application
-- connection cannot drop the table it is querying, and the serving process never needs DDL.
--
-- Run once, as the database owner, before the first deployment:
--
--   psql "$DATABASE_URL_OWNER" -v dbname=<database> \
--     -v app_password="..." -v migrate_password="..." -f scripts/db_roles.sql
--
-- Then point the application at nexora_app and the migrations at nexora_migrate.
--
-- ON_ERROR_STOP: psql leaves an undefined variable unsubstituted and carries on, so without
-- this a missing -v dbname would fail one grant and still look like a successful run.
\set ON_ERROR_STOP on

-- Safe to run twice: the installer and the upgrade path both call this file.
SELECT format('CREATE ROLE nexora_migrate LOGIN PASSWORD %L', :'migrate_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_migrate') \gexec
SELECT format('CREATE ROLE nexora_app LOGIN PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') \gexec

GRANT CONNECT ON DATABASE :"dbname" TO nexora_migrate, nexora_app;
GRANT CREATE, USAGE ON SCHEMA public TO nexora_migrate;
GRANT USAGE ON SCHEMA public TO nexora_app;

-- The application may touch rows, never the schema.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO nexora_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO nexora_app;

-- Audit rows are append-only for the serving role. The application never updates or deletes
-- one, and a role that can NULL entry_hash can silence the chain: the verifier used to call
-- that "row predates the chain" and stop looking. On an existing installation run
-- scripts/audit_insert_only.sql, which carries the same REVOKE without recreating the roles.
-- Guarded: on a fresh install this file runs before any table exists. The migration
-- 20261236auditgrant revokes the same privileges once audit_logs is there; this block keeps a
-- re-run on an existing installation honest.
DO $$
BEGIN
  IF to_regclass('public.audit_logs') IS NOT NULL THEN
    REVOKE UPDATE, DELETE ON audit_logs FROM nexora_app;
  END IF;
  IF to_regclass('public.audit_chain_checkpoints') IS NOT NULL THEN
    REVOKE UPDATE, DELETE ON audit_chain_checkpoints FROM nexora_app;
    GRANT SELECT, INSERT ON audit_chain_checkpoints TO nexora_app;
  END IF;
END $$;

-- Tables the migration role creates later carry the same grant, so a new table is usable by
-- the application without a second pass.
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrate IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrate IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO nexora_app;

-- Nothing else gets to create objects in public.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- Re-running with a new password keeps the old one: the guard skips a role that already
-- exists, so change the password with ALTER ROLE nexora_app PASSWORD '...' instead.

-- Last, after every grant above: the blanket GRANT leaves UPDATE and DELETE on the trail, and
-- a serving role with either can silence the chain. The upgrade file ends the same way.
--
-- Guarded, because this file's own instructions run it before the first deployment, when the
-- schema does not exist yet: with ON_ERROR_STOP above, a REVOKE on a missing table would abort
-- the install after the roles and grants were already made. No psql variables in here, so a DO
-- block is safe.
DO $$
BEGIN
  IF to_regclass('public.audit_logs') IS NOT NULL THEN
    REVOKE UPDATE, DELETE ON audit_logs FROM nexora_app;
    GRANT SELECT, INSERT ON audit_logs TO nexora_app;
  END IF;
  IF to_regclass('public.audit_chain_checkpoints') IS NOT NULL THEN
    REVOKE UPDATE, DELETE ON audit_chain_checkpoints FROM nexora_app;
    GRANT SELECT, INSERT ON audit_chain_checkpoints TO nexora_app;
  END IF;
END $$;
