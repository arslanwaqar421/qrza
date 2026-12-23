#!/usr/bin/env bash
# Monthly restore drill (SAD 10.2): restore the latest backup into a throwaway
# container, start it, and show what it holds; then restore the bucket copy
# the same way (bucket-drill.sh). Production is not touched: the drill reads
# the repository only and never archives WAL into it.
#
#   QRZA_BACKUP_DIR=/srv/qrza-backup QRZA_PGBACKREST_ENV=/etc/qrza/pgbackrest.env \
#     QRZA_BUCKET_BACKUP_ENV=/etc/qrza/bucket-backup.env ops/backup/restore-drill.sh [--type=time "--target=2026-12-20 14:00:00+05" --target-action=promote]
#
# Extra arguments go to pgbackrest restore, so the same script rehearses a
# point-in-time restore. Record the result in docs/runbooks/backups.md's drill log.
set -euo pipefail

: "${QRZA_BACKUP_DIR:?set QRZA_BACKUP_DIR to the backup disk mount point}"
: "${QRZA_PGBACKREST_ENV:?set QRZA_PGBACKREST_ENV to the root-only pgBackRest env file}"
: "${QRZA_BUCKET_BACKUP_ENV:?set QRZA_BUCKET_BACKUP_ENV to the root-only bucket backup env file}"
here="$(cd "$(dirname "$0")" && pwd)"
image="${QRZA_POSTGRES_IMAGE:-qrza-postgres:16-pgbackrest}"
name="qrza-restore-drill-$$"
volume="$name-data"

cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm "$volume" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker volume create "$volume" >/dev/null
started=$(date +%s)

# Restore with no network, the repository read-only and archiving off.
docker run --rm --network none --user postgres \
  --env-file "$QRZA_PGBACKREST_ENV" \
  -v "$QRZA_BACKUP_DIR/pgbackrest:/var/lib/pgbackrest:ro" \
  -v "$volume:/var/lib/postgresql/data" \
  "$image" pgbackrest --stanza=qrza restore --archive-mode=off "$@"

docker run -d --name "$name" --network none --user postgres \
  --env-file "$QRZA_PGBACKREST_ENV" \
  -v "$QRZA_BACKUP_DIR/pgbackrest:/var/lib/pgbackrest:ro" \
  -v "$volume:/var/lib/postgresql/data" \
  "$image" postgres -c archive_mode=off >/dev/null

for _ in $(seq 1 120); do
  if docker exec "$name" pg_isready -q 2>/dev/null \
    && [ "$(docker exec "$name" psql -XAtq -d postgres -c 'SELECT pg_is_in_recovery()')" = "f" ]; then
    break
  fi
  sleep 5
done

docker exec "$name" psql -XAt -d postgres -c \
  "SELECT 'in recovery: ' || pg_is_in_recovery()"
docker exec "$name" psql -XAt -d "${QRZA_DRILL_DATABASE:-qrza}" -c \
  "SELECT 'latest expense: ' || coalesce(max(created_at)::text, 'none')
     || ', expenses: ' || count(*) FROM qrza.expenses"
echo "restore and recovery took $(( $(date +%s) - started )) s"

"$here/bucket-drill.sh"
