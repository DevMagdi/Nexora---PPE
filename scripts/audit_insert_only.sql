-- Make the audit trail append-only for the serving role on an existing installation.
--
--   psql "$DATABASE_URL_OWNER" -f scripts/audit_insert_only.sql
--
-- Safe to run more than once. New installations get the same REVOKE from scripts/db_roles.sql;
-- this file is for a database whose roles were created before that line existed.
REVOKE UPDATE, DELETE ON audit_logs FROM nexora_app;
