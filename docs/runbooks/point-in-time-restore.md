# Point-in-time restore

Bad data was written (a faulty release, a mistaken bulk change) and the database
has to go back to a moment before it. Possible for any moment in the last 14 days.
Everything written after the target is lost, for every workspace, so prefer a
targeted fix when the damage is small and well understood.

1. Find the target: the last moment that was certainly good, with its time zone,
   for example `2026-12-20 14:00:00+05`. Audit events (`audit_events.created_at`)
   help find when the bad change started.
2. Rehearse first, without touching production. The drill restores to that moment
   in a throwaway container and shows the newest expense it holds:
   ```sh
   QRZA_BACKUP_DIR=... QRZA_PGBACKREST_ENV=... ops/backup/restore-drill.sh --type=time "--target=2026-12-20 14:00:00+05" --target-action=promote
   ```
   Move the target until the result is right.
3. Stop everything that writes, then take a full backup of the current state so
   this step can be undone:
   ```sh
   $QRZA_COMPOSE stop api worker file-worker report-worker beat admin
   ops/backup/pgbackrest.sh backup --type=full
   $QRZA_COMPOSE stop postgres
   ```
4. Restore over the existing data volume (`--delta` reuses unchanged files) and
   promote at the target:
   ```sh
   $QRZA_COMPOSE run --rm --no-deps -u postgres postgres pgbackrest --stanza=qrza restore \
     --delta --type=time "--target=2026-12-20 14:00:00+05" --target-action=promote
   ```
5. Start PostgreSQL, wait for `SELECT pg_is_in_recovery()` to return `f`, and check
   the data is what the rehearsal showed.
6. Take a full backup right away (the database is on a new timeline):
   `ops/backup/pgbackrest.sh backup --type=full`.
7. Start the rest: `$QRZA_COMPOSE up -d`. Redis still holds tasks queued after the
   target; they refer to rows that may no longer exist and fail harmlessly, or
   flush Redis as in [Redis loss](redis-loss.md).
8. Files: the bucket was not rolled back, so it may lack attachments and exports
   deleted or overwritten after the target. Copy back each day's kept objects from
   the target day on, newest day first and the target day last, so the version
   nearest the target wins, with the temporary writable env file from
   [Host failure](host-failure.md) step 9 (`$restore lsf --dirs-only mirror:deleted`
   lists the days):
   ```sh
   $restore copy mirror:deleted/2026-12-20 bucket:
   ```
9. Tell the workspace owners which window of changes was lost.
