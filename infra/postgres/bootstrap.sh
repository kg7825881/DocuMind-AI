#!/bin/sh
# One-time setup that needs a superuser: roles, ownership and extensions.
# Runs automatically when the PostgreSQL container starts with an empty volume.
# On managed PostgreSQL, an administrator runs it once against the new database.
set -eu

: "${DOCUMIND_OWNER_PASSWORD:?}" "${DOCUMIND_API_PASSWORD:?}" "${DOCUMIND_WORKER_PASSWORD:?}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v db="$POSTGRES_DB" \
  -v owner_password="$DOCUMIND_OWNER_PASSWORD" \
  -v api_password="$DOCUMIND_API_PASSWORD" \
  -v worker_password="$DOCUMIND_WORKER_PASSWORD" <<'SQL'
CREATE ROLE documind_owner LOGIN PASSWORD :'owner_password';
CREATE ROLE documind_api LOGIN PASSWORD :'api_password';
CREATE ROLE documind_worker LOGIN PASSWORD :'worker_password';

ALTER DATABASE :"db" OWNER TO documind_owner;
ALTER SCHEMA public OWNER TO documind_owner;
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO documind_api, documind_worker;

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS citext;
SQL
