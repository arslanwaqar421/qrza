# Host failure: restore on a spare machine

The production machine, or its main disk, is gone. Target: back in a few hours,
losing at most the last 5 minutes of writes (SAD 10.2).

## You need

- A spare machine: Ubuntu Server LTS, 4 cores, 8 GB RAM, an SSD.
- The backup disk from the old machine if it survived, or else the newest off-site
  drive. With the off-site drive, writes since its last copy (`last-copy`) are lost.
- From the password manager: the app's `.env`, the pgBackRest passphrase, the
  bucket backup env file (with the crypt password and salt), and the deploy tag
  that was running.

## Steps

1. Prepare the machine as in [Deploy](deploy.md): Docker Engine with the compose
   plugin, `ufw` (80 and 443 only, plus SSH from the local network) and `fail2ban`.
2. Check out the repository at the deployed commit (`QRZA_RELEASE` in `.env`), for
   example in `/srv/qrza`.
3. Put the secrets back as root-only files: the app's `.env`,
   `/etc/qrza/pgbackrest.env` and `/etc/qrza/bucket-backup.env` (mode 0600, owner root).
4. Mount the backup disk or the off-site drive. From the off-site drive, copy the
   repository (with the bucket copy in `bucket/`) to the new backup disk first
   (`rsync -a /media/qrza-offsite/qrza-backup/ /srv/qrza-backup/`) so the drive itself
   stays untouched. Then `chown root:root /srv/qrza-backup` and
   `chown -R 70:70 /srv/qrza-backup/pgbackrest` (rsync keeps `bucket/`'s owners).
5. Export `QRZA_BACKUP_DIR`, `QRZA_PGBACKREST_ENV`, `QRZA_BUCKET_BACKUP_ENV` and `QRZA_COMPOSE`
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
9. Put the bucket back. The nightly copy's key may only read, so restore with a
   temporary root-only env file holding a key that can write (the app's
   `QRZA_S3_ACCESS_KEY` and `QRZA_S3_SECRET_KEY` from `.env`), set with an editor:
   ```sh
   install -m 0600 /etc/qrza/bucket-backup.env /etc/qrza/bucket-restore.env
   # edit RCLONE_CONFIG_LIVE_ACCESS_KEY_ID and RCLONE_CONFIG_LIVE_SECRET_ACCESS_KEY
   $QRZA_COMPOSE up -d --wait rustfs
   ops/rustfs/create-app-user.sh   # the new, empty RustFS does not have the app's user
   restore="env QRZA_BUCKET_BACKUP_ENV=/etc/qrza/bucket-restore.env $QRZA_COMPOSE run --rm --no-deps -T bucket-backup"
   $restore mkdir bucket:
   $restore copy mirror:current bucket:
   $restore check --download mirror:current bucket:
   shred -u /etc/qrza/bucket-restore.env
   ```
   `copy`, never `sync`: nothing in the bucket is deleted. With the off-site drive,
   files added since its last copy are missing.
10. Start everything else: `$QRZA_COMPOSE build`, then `$QRZA_COMPOSE up -d`. Check
    `https://<api name>/health`, sign in on the admin dashboard, and open a recent
    expense.
11. Point public access at the new machine (DuckDNS record, or Tailscale Funnel on
    the new host), and install `ops/backup/qrza-backup.cron` again.
12. Redis starts empty; read [Redis loss](redis-loss.md) for what that means.
13. Note what happened and how long it took in the drill log in [Backups](backups.md).
