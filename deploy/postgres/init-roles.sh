#!/bin/sh
# Runs once when the Postgres container initialises its data directory.
# wind_owner owns the schema (migrations); wind_app is the runtime role, subject to RLS.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE ROLE wind_owner LOGIN PASSWORD '${WIND_OWNER_PASSWORD:-wind_owner}';
CREATE ROLE wind_app   LOGIN PASSWORD '${WIND_APP_PASSWORD:-wind_app}' NOBYPASSRLS;
CREATE DATABASE wind OWNER wind_owner;
SQL
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname wind <<SQL
ALTER SCHEMA public OWNER TO wind_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SQL
