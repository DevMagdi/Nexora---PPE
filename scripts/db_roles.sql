-- Two database roles instead of one.
--
-- The application's role reads and writes rows. The migration role owns the schema and is the
-- only one that may create or drop a table. Splitting them means a stolen application
-- connection cannot drop the table it is querying, and the serving process never needs DDL.
--
-- Run once, as the database owner, before the first deployment:
--
--   psql "$DATABASE_URL_OWNER" -v app_password="..." -v migrate_password="..." -f scripts/db_roles.sql
--
-- Then point the application at nexora_app and the migrations at nexora_migrate.

CREATE ROLE nexora_migrate LOGIN PASSWORD :'migrate_password';
CREATE ROLE nexora_app LOGIN PASSWORD :'app_password';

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
REVOKE UPDATE, DELETE ON audit_logs FROM nexora_app;

-- Tables the migration role creates later carry the same grant, so a new table is usable by
-- the application without a second pass.
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrate IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrate IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO nexora_app;

-- Nothing else gets to create objects in public.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
