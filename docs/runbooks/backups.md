# Backups

PostgreSQL is backed up with pgBackRest (SAD 10.2): a nightly full backup and
continuous WAL archiving to the host's second disk, point-in-time recovery for
the last 14 days, a weekly copy to an external drive kept off site, and a
monthly restore drill.

The RustFS bucket (attachments and exports) is copied nightly with rclone to the
same disk, encrypted, and goes off site and through the drill with the database.

What is not covered: Redis, which holds nothing that cannot be rebuilt
([Redis loss](redis-loss.md)).

## Pieces

| File | What |
|---|---|
| `ops/postgres/Dockerfile` | `postgres:16-alpine` plus pgBackRest, used for the production `postgres` service |
| `ops/postgres/pgbackrest.conf` | Stanza `qrza`; encrypted repository on the backup disk; 14-day retention |
| `ops/compose.backup.yml` | Overlay for the `postgres` service (the image above, WAL archiving flags, the backup disk and the passphrase env file) and the `bucket-backup` rclone service |
| `ops/backup/pgbackrest.sh` | Runs pgBackRest in the container (`backup`, `check`, `info`, ...) |
| `ops/backup/bucket-copy.sh` | Nightly encrypted copy of the bucket to `bucket/` on the backup disk |
| `ops/backup/offsite-copy.sh` | Weekly copy of the repository and the bucket copy to the external drive |
| `ops/backup/restore-drill.sh` | Restores into a throwaway container and reports what it holds, then runs `bucket-drill.sh` |
| `ops/backup/bucket-drill.sh` | Restores the bucket copy into a throwaway RustFS and compares every object |
| `ops/backup/qrza-backup.cron` | Nightly backup, nightly bucket copy and daily check, for `/etc/cron.d` |

Choices:

- The repository is encrypted (`repo1-cipher-type=aes-256-cbc`), so the off-site
  drive holds ciphertext only and a lost drive leaks nothing.
- The off-site copy is an `rsync` of the repository rather than a second pgBackRest
  repository: the drive is plugged in once a week, and a second repository that is
  usually absent would make WAL archiving fail and pile WAL up on the main disk.
- The bucket copy is an rclone `sync` into an rclone crypt remote, so names and
  contents are ciphertext on the disk and the drive. An object deleted or
  overwritten in the bucket is kept under `deleted/<date>` for 14 days, the same
  window as point-in-time recovery. rclone runs from an image pinned by digest.
- The disk is root's; PostgreSQL gets only `pgbackrest/`, and rclone only
  `bucket/data`, so neither can redirect what root writes. `bucket-copy.sh` refuses
  symbolic links in `bucket/`, and replaces its `last-copy` marker by a rename.
- `bucket-copy.sh` refuses to run when the backup disk is not mounted, when the
  bucket cannot be listed, and when the bucket lists empty while the copy is not, so a wrong bucket name or a fresh RustFS
  volume cannot empty the copy. `offsite-copy.sh` refuses when there is no bucket copy.
- Nightly full backups keep restores simple (no differential chains) while the
  database is small. Revisit with differentials once a full backup takes too long.

## Setting up (once)

1. Mount the second disk, for example at `/srv/qrza-backup`, in `/etc/fstab`. Keep
   it root's, and give only the repository directory to uid 70 (postgres in the
   Alpine image); PostgreSQL sees that directory alone, never the bucket copy:
   `chown root:root /srv/qrza-backup`, `chmod 0700 /srv/qrza-backup`,
   `install -d -o 70 -g 70 -m 0700 /srv/qrza-backup/pgbackrest`.
2. Create the passphrase and its root-only env file:
   ```sh
   install -d -m 700 -o root -g root /etc/qrza
   install -m 0600 -o root -g root /dev/null /etc/qrza/pgbackrest.env
   echo "PGBACKREST_REPO1_CIPHER_PASS=$(openssl rand -base64 48)" >/etc/qrza/pgbackrest.env
   ```
   Copy the passphrase into the password manager now. Without it no backup can
   be restored.
3. Create the bucket copy's root-only env file. Its crypt password and salt
   encrypt the copy; copy both into the password manager now, since without them
   the copy cannot be read:
   ```sh
   install -m 0600 -o root -g root /dev/null /etc/qrza/bucket-backup.env
   rclone="docker run --rm -i rclone/rclone:1.69.3@sha256:1f497a86a6466395e62a5886613a14b7b18809543566ef9fa35fa1371a7ecc0f"
   pass=$(openssl rand -base64 48); salt=$(openssl rand -base64 48)
   echo "$pass" ; echo "$salt"   # into the password manager, then clear the screen
   ```
   Then write the file with an editor (never with `echo` of the secrets, which stays
   in the shell history). The S3 key is best a RustFS user that can only read the
   bucket; the app's `QRZA_S3_ACCESS_KEY` also works. `<obscured ...>` is the output of
   `printf %s "$pass" | $rclone obscure -` (and the same for `$salt`):
   ```
   RCLONE_CONFIG_LIVE_TYPE=s3
   RCLONE_CONFIG_LIVE_PROVIDER=Other
   RCLONE_CONFIG_LIVE_ENDPOINT=http://rustfs:9000
   RCLONE_CONFIG_LIVE_ACCESS_KEY_ID=<key>
   RCLONE_CONFIG_LIVE_SECRET_ACCESS_KEY=<secret>
   RCLONE_CONFIG_BUCKET_TYPE=alias
   RCLONE_CONFIG_BUCKET_REMOTE=live:<QRZA_S3_BUCKET>
   RCLONE_CONFIG_MIRROR_TYPE=crypt
   RCLONE_CONFIG_MIRROR_REMOTE=/backup
   RCLONE_CONFIG_MIRROR_PASSWORD=<obscured password>
   RCLONE_CONFIG_MIRROR_PASSWORD2=<obscured salt>
   ```
   `unset pass salt` afterwards.
4. Export `QRZA_BACKUP_DIR=/srv/qrza-backup`,
   `QRZA_PGBACKREST_ENV=/etc/qrza/pgbackrest.env` and
   `QRZA_BUCKET_BACKUP_ENV=/etc/qrza/bucket-backup.env` in the environment the compose
   commands run in, then rebuild and restart PostgreSQL with the overlay:
   `$QRZA_COMPOSE up -d --build postgres`.
5. Create the stanza and take the first backup:
   ```sh
   ops/backup/pgbackrest.sh stanza-create
   ops/backup/pgbackrest.sh check
   ops/backup/pgbackrest.sh backup --type=full
   ops/backup/pgbackrest.sh info
   ```
   Until the stanza exists the PostgreSQL log shows `archive command failed`
   warnings, and WAL waits in `pg_wal`; they stop once `stanza-create` has run.
6. Take the first bucket copy: `ops/backup/bucket-copy.sh`.
7. Install the schedule: copy `ops/backup/qrza-backup.cron` to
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
8. Run the restore drill (below) once, now.

## Every week: off-site copy

1. Plug in the external drive and mount it, for example at `/media/qrza-offsite`.
2. Outside the nightly backup window, run
   `QRZA_BACKUP_DIR=/srv/qrza-backup QRZA_OFFSITE_DIR=/media/qrza-offsite flock -n /run/lock/qrza-backup-copy.lock ops/backup/offsite-copy.sh`
   (the lock is the nightly bucket copy's; if it is taken, wait and run it again).
   It checks the repository and the bucket copy first, copies the whole backup disk
   to `qrza-backup/` on the drive, records the time in `last-copy` and unmounts the drive.
3. Take the drive off site. Use two drives in turn, so one is always away.

## Every month: restore drill

1. Run `QRZA_BACKUP_DIR=/srv/qrza-backup QRZA_PGBACKREST_ENV=/etc/qrza/pgbackrest.env QRZA_BUCKET_BACKUP_ENV=/etc/qrza/bucket-backup.env ops/backup/restore-drill.sh`.
   It restores the latest backup plus WAL into a throwaway container with no
   network, the repository mounted read-only and archiving off, starts it and
   prints the newest expense and the time taken. It then restores the bucket copy
   into a throwaway RustFS on a network of its own, compares every object with
   the copy (`0 differences found`) and prints the object count.
2. Check the newest expense is from the last few minutes before the drill, and
   the bucket copy's time (`bucket copy from ...`) is from last night.
3. Every few months, rehearse a point-in-time restore instead:
   `... restore-drill.sh --type=time "--target=2026-12-20 14:00:00+05" --target-action=promote`.
4. Add a line to the log below.

| Date | Who | Backup restored | Newest expense | Bucket objects | Time taken | Notes |
|---|---|---|---|---|---|---|

## When a check fails

- `check` fails or `info` shows no backup in the last day: look at
  `/var/log/qrza-backup.log` and `$QRZA_COMPOSE logs postgres`. A full or missing
  backup disk is the usual cause; while archiving fails PostgreSQL keeps WAL in
  `pg_wal`, so the main disk fills next. Fix it the same day.
- `bucket-copy.sh` fails or `bucket/last-copy` is older than a day: look at the
  same log. "lists empty" means the env file names the wrong bucket or RustFS
  lost its data; check the bucket before anything else, and never point the copy
  at an empty bucket to make the error go away.
- Never delete files from the repository or `bucket/` by hand; `pgbackrest expire` removes
  what retention allows.
