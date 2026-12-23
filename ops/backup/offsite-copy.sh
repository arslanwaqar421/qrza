#!/usr/bin/env bash
# Weekly off-site copy (SAD 10.2): copy the encrypted pgBackRest repository to
# the external drive, then unmount it so it can be taken off site.
#
#   QRZA_BACKUP_DIR=/srv/qrza-backup QRZA_OFFSITE_DIR=/media/qrza-offsite \
#     QRZA_COMPOSE="docker compose -f ..." ops/backup/offsite-copy.sh
#
# The repository is encrypted (repo1-cipher-type), so the drive holds only
# ciphertext. Do not run it during the nightly backup.
set -euo pipefail

: "${QRZA_BACKUP_DIR:?set QRZA_BACKUP_DIR to the backup disk mount point}"
: "${QRZA_OFFSITE_DIR:?set QRZA_OFFSITE_DIR to the external drive mount point}"
here="$(cd "$(dirname "$0")" && pwd)"

if ! mountpoint -q "$QRZA_OFFSITE_DIR"; then
  echo "the external drive is not mounted at $QRZA_OFFSITE_DIR" >&2
  exit 1
fi

# Only copy a repository that is known good: archiving works and a backup exists.
"$here/pgbackrest.sh" check
"$here/pgbackrest.sh" info

target="$QRZA_OFFSITE_DIR/pgbackrest"
mkdir -p "$target"
rsync -a --delete "$QRZA_BACKUP_DIR/" "$target/"
sync
date -u +%Y-%m-%dT%H:%M:%SZ >"$QRZA_OFFSITE_DIR/last-copy"
umount "$QRZA_OFFSITE_DIR"
echo "copied to $target and unmounted; take the drive off site"
