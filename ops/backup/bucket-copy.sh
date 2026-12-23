#!/usr/bin/env bash
# Nightly copy of the RustFS bucket (attachments and exports, SAD 10.2) to the
# backup disk, next to the pgBackRest repository, so the weekly off-site copy
# takes both to the external drive.
#
#   QRZA_BACKUP_DIR=/srv/qrza-backup QRZA_BUCKET_BACKUP_ENV=/etc/qrza/bucket-backup.env \
#     QRZA_COMPOSE="docker compose -f ..." ops/backup/bucket-copy.sh
#
# rclone (the bucket-backup service in ops/compose.backup.yml) mirrors the bucket
# into an rclone crypt remote, so the disk and the drive hold only ciphertext.
# An object deleted or overwritten in the bucket is kept under deleted/<date>
# for 14 days, the database's point-in-time window. The remotes and their
# secrets come from the root-only env file, never from here.
set -euo pipefail

: "${QRZA_BACKUP_DIR:?set QRZA_BACKUP_DIR to the backup disk mount point}"
: "${QRZA_BUCKET_BACKUP_ENV:?set QRZA_BUCKET_BACKUP_ENV to the root-only bucket backup env file}"
: "${QRZA_COMPOSE:?set QRZA_COMPOSE to the production compose command}"
read -r -a compose <<<"$QRZA_COMPOSE"
keep_days=14
copy="$QRZA_BACKUP_DIR/bucket"

rclone() {
  "${compose[@]}" run --rm --no-deps -T bucket-backup "$@"
}

# The sync deletes from the copy what the bucket no longer holds. An unmounted
# backup disk would put the copy on the main disk; refuse it.
if ! mountpoint -q "$QRZA_BACKUP_DIR"; then
  echo "the backup disk is not mounted at $QRZA_BACKUP_DIR" >&2
  exit 1
fi
install -d -o 70 -g 70 -m 0700 "$copy" "$copy/data"

# A bucket that lists empty (a wrong bucket name, a fresh RustFS volume) would
# empty the copy. Listing errors stop the script (set -e); an empty bucket is
# refused once the copy holds anything.
if [ -z "$(rclone lsf --max-depth 1 bucket:)" ]; then
  if [ -n "$(find "$copy/data" -type f -print -quit)" ]; then
    echo "the bucket lists empty but its copy does not; refusing to empty the copy" >&2
    exit 1
  fi
  echo "the bucket is empty; nothing to copy"
  exit 0
fi

# Times are compared to the second: some disks keep no finer modification times,
# and an unchanged object must not be copied (and kept as deleted) again.
today=$(date -u +%Y-%m-%d)
rclone sync bucket: mirror:current --backup-dir "mirror:deleted/$today" \
  --modify-window 1s --stats-one-line --stats-log-level NOTICE

# Drop what was deleted or overwritten more than keep_days ago.
cutoff=$(date -u -d "@$(($(date +%s) - keep_days * 86400))" +%Y-%m-%d)
for day in $(rclone lsf --dirs-only mirror:deleted 2>/dev/null || true); do
  day=${day%/}
  if [[ $day =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && $day < $cutoff ]]; then
    rclone purge "mirror:deleted/$day"
  fi
done

date -u +%Y-%m-%dT%H:%M:%SZ >"$copy/last-copy"
echo "bucket copied to $copy"
