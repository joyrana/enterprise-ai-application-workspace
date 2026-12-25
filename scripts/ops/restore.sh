#!/usr/bin/env bash
# Restore a backup into an EMPTY database, in one transaction, then verify the data.
#   RESTORE_DATABASE_URL=postgresql://admin@host/workspace_new APP_ROLE=workspace \
#     scripts/ops/restore.sh backups/workspace-....dump
# RESTORE_DATABASE_URL needs a superuser. APP_ROLE becomes the owner of everything restored.
set -euo pipefail
: "${RESTORE_DATABASE_URL:?set RESTORE_DATABASE_URL}" "${APP_ROLE:?set APP_ROLE}"
file="${1:?usage: restore.sh <file.dump>}"
[[ "$APP_ROLE" =~ ^[a-z_][a-z0-9_]*$ ]] || { echo "APP_ROLE is not a plain role name" >&2; exit 2; }
(cd "$(dirname "$file")" && sha256sum --check --quiet "$(basename "$file").sha256")
tables="$(psql "$RESTORE_DATABASE_URL" -Atc "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")"
[[ "$tables" == 0 ]] || { echo "refusing to restore: the target database is not empty" >&2; exit 1; }
psql "$RESTORE_DATABASE_URL" -qc "ALTER SCHEMA public OWNER TO $APP_ROLE"
pg_restore --single-transaction --exit-on-error --no-privileges --no-owner --role="$APP_ROLE" \
  --dbname="$RESTORE_DATABASE_URL" "$file"
sqlalchemy_url="postgresql+psycopg://${RESTORE_DATABASE_URL#*://}"
APP_ENV="${APP_ENV:-development}" DATABASE_URL="$sqlalchemy_url" ${PYTHON:-python} -m workspace_api.verify_data
