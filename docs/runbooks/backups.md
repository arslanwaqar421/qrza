# Backups

PostgreSQL is backed up with pgBackRest (SAD 10.2): a nightly full backup and
continuous WAL archiving to the host's second disk, point-in-time recovery for
the last 14 days, a weekly copy to an external drive kept off site, and a
monthly restore drill.

What is not covered here: the RustFS bucket (attachments and exports) and Redis.
Redis holds nothing that cannot be rebuilt ([Redis loss](redis-loss.md)); the
bucket needs its own copy (follow-up).

## Pieces

| File | What |
|---|---|
| `ops/postgres/Dockerfile` | `postgres:16-alpine` plus pgBackRest, used for the production `postgres` service |
| `ops/postgres/pgbackrest.conf` | Stanza `qrza`; encrypted repository on the backup disk; 14-day retention |
| `ops/compose.backup.yml` | Overlay for the `postgres` service: the image above, WAL archiving flags, the backup disk and the passphrase env file |
| `ops/backup/pgbackrest.sh` | Runs pgBackRest in the container (`backup`, `check`, `info`, ...) |
| `ops/backup/offsite-copy.sh` | Weekly copy of the repository to the external drive |
| `ops/backup/restore-drill.sh` | Restores into a throwaway container and reports what it holds |
| `ops/backup/qrza-backup.cron` | Nightly backup and daily check, for `/etc/cron.d` |

Choices:

- The repository is encrypted (`repo1-cipher-type=aes-256-cbc`), so the off-site
  drive holds ciphertext only and a lost drive leaks nothing.
- The off-site copy is an `rsync` of the repository rather than a second pgBackRest
  repository: the drive is plugged in once a week, and a second repository that is
  usually absent would make WAL archiving fail and pile WAL up on the main disk.
- Nightly full backups keep restores simple (no differential chains) while the
  database is small. Revisit with differentials once a full backup takes too long.

## Setting up (once)

1. Mount the second disk, for example at `/srv/qrza-backup`, in `/etc/fstab`, and
   give it to uid 70 (postgres in the Alpine image): `chown 70:70 /srv/qrza-backup`,
   `chmod 0700 /srv/qrza-backup`.
2. Create the passphrase and its root-only env file:
   ```sh
   install -d -m 700 -o root -g root /etc/qrza
   install -m 0600 -o root -g root /dev/null /etc/qrza/pgbackrest.env
   echo "PGBACKREST_REPO1_CIPHER_PASS=$(openssl rand -base64 48)" >/etc/qrza/pgbackrest.env
   ```
   Copy the passphrase into the password manager now. Without it no backup can
   be restored.
3. Export `QRZA_BACKUP_DIR=/srv/qrza-backup` and
   `QRZA_PGBACKREST_ENV=/etc/qrza/pgbackrest.env` in the environment the compose
   commands run in, then rebuild and restart PostgreSQL with the overlay:
   `$QRZA_COMPOSE up -d --build postgres`.
4. Create the stanza and take the first backup:
   ```sh
   ops/backup/pgbackrest.sh stanza-create
   ops/backup/pgbackrest.sh check
   ops/backup/pgbackrest.sh backup --type=full
   ops/backup/pgbackrest.sh info
   ```
   Until the stanza exists the PostgreSQL log shows `archive command failed`
   warnings, and WAL waits in `pg_wal`; they stop once `stanza-create` has run.
5. Install the schedule: copy `ops/backup/qrza-backup.cron` to
   `/etc/cron.d/qrza-backup`, adjusting the paths, and check
   `/var/log/qrza-backup.log` the next morning. Rotate that log, for example
   with `/etc/logrotate.d/qrza-backup`:
   ```
   /var/log/qrza-backup.log {
       weekly
       rotate 8
       compress
       missingok
       notifempty
   }
   ```
6. Run the restore drill (below) once, now.

## Every week: off-site copy

1. Plug in the external drive and mount it, for example at `/media/qrza-offsite`.
2. Outside the nightly backup window, run
   `QRZA_BACKUP_DIR=/srv/qrza-backup QRZA_OFFSITE_DIR=/media/qrza-offsite ops/backup/offsite-copy.sh`.
   It checks the repository first, copies it, records the time in `last-copy` and
   unmounts the drive.
3. Take the drive off site. Use two drives in turn, so one is always away.

## Every month: restore drill

1. Run `QRZA_BACKUP_DIR=/srv/qrza-backup QRZA_PGBACKREST_ENV=/etc/qrza/pgbackrest.env ops/backup/restore-drill.sh`.
   It restores the latest backup plus WAL into a throwaway container with no
   network, the repository mounted read-only and archiving off, starts it and
   prints the newest expense and the time taken.
2. Check the newest expense is from the last few minutes before the drill.
3. Every few months, rehearse a point-in-time restore instead:
   `... restore-drill.sh --type=time "--target=2026-12-20 14:00:00+05" --target-action=promote`.
4. Add a line to the log below.

| Date | Who | Backup restored | Newest expense | Time taken | Notes |
|---|---|---|---|---|---|

## When a check fails

- `check` fails or `info` shows no backup in the last day: look at
  `/var/log/qrza-backup.log` and `$QRZA_COMPOSE logs postgres`. A full or missing
  backup disk is the usual cause; while archiving fails PostgreSQL keeps WAL in
  `pg_wal`, so the main disk fills next. Fix it the same day.
- Never delete files from the repository by hand; `pgbackrest expire` removes
  what retention allows.
