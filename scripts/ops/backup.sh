#!/usr/bin/env bash
# Back up the workspace database to one file, with a checksum next to it.
#   BACKUP_DATABASE_URL=postgresql://backup_role@host/workspace scripts/ops/backup.sh backups/
# The role must bypass row-level security (a superuser, or a role with BYPASSRLS and SELECT on
# every table). pg_dump stops with an error otherwise, instead of writing a partial backup.
set -euo pipefail
: "${BACKUP_DATABASE_URL:?set BACKUP_DATABASE_URL}"
target="${1:?usage: backup.sh <folder>}"
mkdir -p "$target"
file="$target/workspace-$(date -u +%Y%m%dT%H%M%SZ).dump"
umask 077
pg_dump --format=custom --no-owner --no-privileges --file="$file.partial" "$BACKUP_DATABASE_URL"
pg_restore --list "$file.partial" > /dev/null # readable to the end of its table of contents
mv "$file.partial" "$file"
(cd "$target" && sha256sum "$(basename "$file")" > "$(basename "$file").sha256")
echo "$file"
