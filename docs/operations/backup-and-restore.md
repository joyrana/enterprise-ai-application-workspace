# Backup and restore

`services/api/tests/test_backup_restore.py` runs both scripts below on every CI run.

## Back up

Use a role that bypasses row-level security: a superuser, or a role with `BYPASSRLS` and `SELECT`
on every table. With the application's own role, `pg_dump` stops with an error.

```bash
BACKUP_DATABASE_URL=postgresql://backup@db/workspace scripts/ops/backup.sh backups/
```

This writes `workspace-<time>.dump` and a SHA-256 checksum, readable only by the current user.
Copy both to storage the database host cannot change. Schedule it as often as you can afford to
lose work, for example hourly. For a smaller window, use your provider's point-in-time recovery.

## Restore

1. Create an empty database and the application's role.
2. Restore into it. The script checks the checksum, refuses a database that already has tables,
   restores in one transaction, then recomputes the hash of every specification revision.

   ```bash
   RESTORE_DATABASE_URL=postgresql://admin@db/workspace_new APP_ROLE=workspace \
     scripts/ops/restore.sh backups/workspace-20261224T100000Z.dump
   ```

3. The last line must show `"problems": []`.
4. Stop the API and workers, point `DATABASE_URL` at the restored database, run
   `alembic upgrade head`, then start them.

AI runs and builds that were in progress at backup time start again once their leases expire.

## Rehearse

Restore the latest backup into a scratch database every month, and record how long it took. That
time is your real recovery time.
