#!/bin/sh
# Create the serving and migration roles on a fresh volume.
#
# psql variables, not shell interpolation: the generated passwords contain characters a shell
# heredoc would expand. \gexec makes the CREATE statements conditional, so a re-run is safe.
set -eu
psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v migrate_password="$NEXORA_MIGRATE_PASSWORD" \
  -v app_password="$NEXORA_APP_PASSWORD" \
  -v dbname="$POSTGRES_DB" <<'SQL'
SELECT format('CREATE ROLE nexora_migrate LOGIN PASSWORD %L', :'migrate_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_migrate') \gexec
SELECT format('CREATE ROLE nexora_app LOGIN PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexora_app') \gexec
GRANT CONNECT ON DATABASE :"dbname" TO nexora_migrate, nexora_app;
GRANT USAGE, CREATE ON SCHEMA public TO nexora_migrate;
GRANT USAGE ON SCHEMA public TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrate IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrate IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO nexora_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SQL
