# Host failure: restore on a spare machine

The production machine, or its main disk, is gone. Target: back in a few hours,
losing at most the last 5 minutes of writes (SAD 10.2).

## You need

- A spare machine: Ubuntu Server LTS, 4 cores, 8 GB RAM, an SSD.
- The backup disk from the old machine if it survived, or else the newest off-site
  drive. With the off-site drive, writes since its last copy (`last-copy`) are lost.
- From the password manager: the app's `.env`, the pgBackRest passphrase, and the
  deploy tag that was running.

## Steps

1. Install Docker Engine with the compose plugin, `ufw` (80 and 443 only, plus SSH
   from the local network) and `fail2ban`, as on the old host (SAD 8.3).
2. Check out the repository at the deployed tag, for example in `/srv/qrza`.
3. Put the secrets back as root-only files: the app's `.env` and
   `/etc/qrza/pgbackrest.env` (mode 0600, owner root).
4. Mount the backup disk or the off-site drive. From the off-site drive, copy the
   repository to the new backup disk first (`rsync -a /media/qrza-offsite/pgbackrest/ /srv/qrza-backup/`)
   so the drive itself stays untouched. Then `chown -R 70:70 /srv/qrza-backup`.
5. Export `QRZA_BACKUP_DIR`, `QRZA_PGBACKREST_ENV` and `QRZA_COMPOSE`
   ([conventions](README.md)), then build the image and check the repository reads:
   ```sh
   $QRZA_COMPOSE build postgres
   $QRZA_COMPOSE run --rm --no-deps -u postgres postgres pgbackrest --stanza=qrza info
   ```
6. Restore into the new, empty data volume. This replays all archived WAL, so the
   database comes back to the last archived moment:
   ```sh
   $QRZA_COMPOSE run --rm --no-deps -u postgres postgres pgbackrest --stanza=qrza restore
   ```
7. Start PostgreSQL alone and wait until it has finished recovery
   (`SELECT pg_is_in_recovery()` returns `f`):
   ```sh
   $QRZA_COMPOSE up -d postgres
   $QRZA_COMPOSE exec -u postgres postgres psql -XAt -d postgres -c 'SELECT pg_is_in_recovery()'
   ```
8. Take a full backup right away; the restored database starts a new timeline:
   `ops/backup/pgbackrest.sh backup --type=full`.
9. Start everything else: `$QRZA_COMPOSE up -d`. Check `/api/v1/health`, sign in
   on the admin dashboard, and open a recent expense.
10. Point public access at the new machine (DuckDNS record, or Tailscale Funnel on
    the new host), and install `ops/backup/qrza-backup.cron` again.
11. Redis starts empty; read [Redis loss](redis-loss.md) for what that means.
    The RustFS bucket (attachments, exports) is not in the database backup; if its
    disk was lost, so are the files (follow-up: back the bucket up too).
12. Note what happened and how long it took in the drill log in [Backups](backups.md).
