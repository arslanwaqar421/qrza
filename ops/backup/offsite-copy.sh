#!/usr/bin/env bash
# Weekly off-site copy (SAD 10.2): copy the encrypted pgBackRest repository and
# the encrypted bucket copy (bucket/, from bucket-copy.sh) to the external drive,
# then unmount it so it can be taken off site.
#
#   QRZA_BACKUP_DIR=/srv/qrza-backup QRZA_OFFSITE_DIR=/media/qrza-offsite \
#     QRZA_COMPOSE="docker compose -f ..." ops/backup/offsite-copy.sh
#
# Both are encrypted (repo1-cipher-type, rclone crypt), so the drive holds only
# ciphertext. Do not run it during the nightly backups.
set -euo pipefail

: "${QRZA_BACKUP_DIR:?set QRZA_BACKUP_DIR to the backup disk mount point}"
: "${QRZA_OFFSITE_DIR:?set QRZA_OFFSITE_DIR to the external drive mount point}"
here="$(cd "$(dirname "$0")" && pwd)"

if ! mountpoint -q "$QRZA_OFFSITE_DIR"; then
  echo "the external drive is not mounted at $QRZA_OFFSITE_DIR" >&2
  exit 1
fi

# rsync --delete mirrors the source: an unmounted backup disk (an empty
# directory) or a missing repository would wipe the off-site copy. Refuse both.
if ! mountpoint -q "$QRZA_BACKUP_DIR"; then
  echo "the backup disk is not mounted at $QRZA_BACKUP_DIR" >&2
  exit 1
fi
if [ ! -f "$QRZA_BACKUP_DIR/pgbackrest/backup/qrza/backup.info" ]; then
  echo "no pgBackRest repository in $QRZA_BACKUP_DIR (pgbackrest/backup/qrza/backup.info is missing)" >&2
  exit 1
fi

# The bucket copy (bucket-copy.sh) goes along; a missing one would be wiped too.
if [ -L "$QRZA_BACKUP_DIR/bucket" ] || [ -L "$QRZA_BACKUP_DIR/bucket/last-copy" ] \
  || [ ! -f "$QRZA_BACKUP_DIR/bucket/last-copy" ]; then
  echo "no bucket copy in $QRZA_BACKUP_DIR (bucket/last-copy is missing)" >&2
  exit 1
fi

# Archiving works (check). info only prints what the repository holds, for the
# log; it succeeds even with no backup, so the file test above is the guard.
"$here/pgbackrest.sh" check
"$here/pgbackrest.sh" info

target="$QRZA_OFFSITE_DIR/qrza-backup"
mkdir -p "$target"
rsync -a --delete "$QRZA_BACKUP_DIR/" "$target/"
sync
date -u +%Y-%m-%dT%H:%M:%SZ >"$QRZA_OFFSITE_DIR/last-copy"
umount "$QRZA_OFFSITE_DIR"
echo "copied to $target and unmounted; take the drive off site"
