#!/usr/bin/env bash
# Restore drill for the bucket copy (SAD 10.2): restore it into a throwaway
# RustFS on a network of its own and compare every object with the copy.
# Production is not touched: the copy is mounted read-only and the drill's
# network reaches nothing else. restore-drill.sh runs it after the database.
#
#   QRZA_BACKUP_DIR=/srv/qrza-backup QRZA_BUCKET_BACKUP_ENV=/etc/qrza/bucket-backup.env \
#     ops/backup/bucket-drill.sh
set -euo pipefail

: "${QRZA_BACKUP_DIR:?set QRZA_BACKUP_DIR to the backup disk mount point}"
: "${QRZA_BUCKET_BACKUP_ENV:?set QRZA_BUCKET_BACKUP_ENV to the root-only bucket backup env file}"
# Keep in step with ops/compose.backup.yml and docker-compose.yml.
rclone_image="${QRZA_RCLONE_IMAGE:-rclone/rclone:1.69.3@sha256:1f497a86a6466395e62a5886613a14b7b18809543566ef9fa35fa1371a7ecc0f}"
rustfs_image="${QRZA_RUSTFS_IMAGE:-rustfs/rustfs:1.0.7@sha256:69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c}"
name="qrza-bucket-drill-$$"
network="$name-net"

cleanup() {
  docker rm -f -v "$name" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT

if [ ! -f "$QRZA_BACKUP_DIR/bucket/last-copy" ]; then
  echo "no bucket copy in $QRZA_BACKUP_DIR (bucket/last-copy is missing)" >&2
  exit 1
fi
echo "bucket copy from $(cat "$QRZA_BACKUP_DIR/bucket/last-copy")"

# Throwaway keys for the throwaway RustFS.
key=$(openssl rand -hex 12)
secret=$(openssl rand -hex 24)
docker network create --internal "$network" >/dev/null
docker run -d --name "$name" --network "$network" \
  -e RUSTFS_ACCESS_KEY="$key" -e RUSTFS_SECRET_KEY="$secret" \
  -e RUSTFS_VOLUMES=/data -e RUSTFS_ADDRESS=0.0.0.0:9000 \
  "$rustfs_image" >/dev/null

rclone() {
  docker run --rm --network "$network" --user 70:70 \
    --env-file "$QRZA_BUCKET_BACKUP_ENV" -e RCLONE_CONFIG=/dev/null \
    -e RCLONE_CONFIG_DRILL_TYPE=s3 -e RCLONE_CONFIG_DRILL_PROVIDER=Other \
    -e RCLONE_CONFIG_DRILL_ENDPOINT="http://$name:9000" \
    -e RCLONE_CONFIG_DRILL_ACCESS_KEY_ID="$key" -e RCLONE_CONFIG_DRILL_SECRET_ACCESS_KEY="$secret" \
    -v "$QRZA_BACKUP_DIR/bucket/data:/backup:ro" \
    "$rclone_image" "$@"
}

for _ in $(seq 1 30); do
  rclone lsd drill: >/dev/null 2>&1 && break
  sleep 2
done
started=$(date +%s)
rclone mkdir drill:restored
rclone copy mirror:current drill:restored
# The copy has no hashes (crypt), so compare the contents.
rclone check --download mirror:current drill:restored
rclone size drill:restored
echo "bucket restore and check took $(($(date +%s) - started)) s"
