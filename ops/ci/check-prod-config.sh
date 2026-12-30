#!/usr/bin/env bash
# Check the production compose file (alone and with the backup overlay) and the
# Caddyfile, with the example env file filled with throwaway values. Run in CI,
# and by hand after changing any of them: ops/ci/check-prod-config.sh
set -euo pipefail

cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -r "$work"' EXIT

# Every name the example leaves empty gets a placeholder.
sed -E 's/^([A-Z0-9_]+)=$/\1=throwaway/' ops/env.production.example >"$work/env"
: >"$work/empty.env"

prod=(docker compose --env-file "$work/env" -f compose.prod.yml)
"${prod[@]}" config --quiet
QRZA_BACKUP_DIR="$work" QRZA_PGBACKREST_ENV="$work/empty.env" \
  QRZA_BUCKET_BACKUP_ENV="$work/empty.env" \
  "${prod[@]}" -f ops/compose.backup.yml config --quiet

# A missing required value must stop compose and name it.
grep -v '^REDIS_PASSWORD=' "$work/env" >"$work/incomplete"
if message=$(docker compose --env-file "$work/incomplete" -f compose.prod.yml config --quiet 2>&1); then
  echo "compose accepted an env file without REDIS_PASSWORD" >&2
  exit 1
fi
grep -q 'set REDIS_PASSWORD' <<<"$message"

# The same Caddy the stack runs.
image=$(sed -n 's/^ *image: \(caddy:.*\)$/\1/p' compose.prod.yml)
docker run --rm -v "$PWD/ops/caddy/Caddyfile:/etc/caddy/Caddyfile:ro" \
  -e QRZA_API_DOMAIN=api.example.invalid \
  -e QRZA_ADMIN_DOMAIN=admin.example.invalid \
  -e QRZA_FILES_DOMAIN=files.example.invalid \
  -e QRZA_S3_BUCKET=qrza \
  "$image" caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
echo "production configuration is valid"
