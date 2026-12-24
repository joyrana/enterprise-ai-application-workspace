#!/bin/sh
# Creates the application's own role and database. The role is deliberately ordinary: PostgreSQL
# ignores row-level security for superusers (ADR-0022).
set -eu
psql -v ON_ERROR_STOP=1 -U postgres -v password="$APP_DB_PASSWORD" <<'SQL'
CREATE ROLE workspace LOGIN PASSWORD :'password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE workspace OWNER workspace;
SQL
