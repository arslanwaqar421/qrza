#!/usr/bin/env bash
# Build an isolated stack, seed it, load it with k6, check the ledger, remove it.
#
#   backend/loadtest/run.sh          # the full profile: most of it is seeding
#   backend/loadtest/run.sh smoke    # a few users for under a minute
#
# KEEP=1 leaves the stack up afterwards. USERS, RATE, RAMP, DURATION and
# THINK_SECONDS override the profile (seconds). See docs/load-test.md.
set -euo pipefail

PROFILE="${1:-full}"
case "$PROFILE" in
  full) SEED_WORKSPACES=100; RAMP_SECONDS="${RAMP:-120}" ;;
  smoke) SEED_WORKSPACES=4; RAMP_SECONDS="${RAMP:-10}" ;;
  *) echo "usage: run.sh [full|smoke]" >&2; exit 2 ;;
esac
export PROFILE

HERE="$(cd "$(dirname "$0")" && pwd)"
RESULTS="$HERE/results"
mkdir -p "$RESULTS"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)-$PROFILE"

# --env-file /dev/null and the fixed project name keep the developer's .env and
# stack out of it.
COMPOSE=(docker compose --env-file /dev/null -f "$HERE/compose.yml" -p qrza-loadtest)

KEY="$(openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 2>/dev/null)"
LOADTEST_JWT_PRIVATE_KEY="$KEY"
LOADTEST_JWT_PUBLIC_KEY="$(printf '%s\n' "$KEY" | openssl pkey -pubout)"
export LOADTEST_JWT_PRIVATE_KEY LOADTEST_JWT_PUBLIC_KEY

SAMPLER=""
cleanup() {
  [ -n "$SAMPLER" ] && kill "$SAMPLER" 2>/dev/null || true
  if [ "${KEEP:-0}" != "1" ]; then
    "${COMPOSE[@]}" --profile tools down --volumes --remove-orphans
  fi
}
trap cleanup EXIT

# Start from nothing: this removes the qrza-loadtest project only.
"${COMPOSE[@]}" --profile tools down --volumes --remove-orphans
"${COMPOSE[@]}" build --quiet api
"${COMPOSE[@]}" up -d --wait postgres redis pgbouncer
"${COMPOSE[@]}" run --rm migrate
"${COMPOSE[@]}" run --rm seed python /loadtest/seed.py \
  --manifest /var/lib/qrza/manifest.json --workspaces "$SEED_WORKSPACES"
"${COMPOSE[@]}" up -d --wait api
"${COMPOSE[@]}" up -d worker beat

python3 "$HERE/sample.py" "$RAMP_SECONDS" "$RESULTS/$STAMP-samples.jsonl" -- "${COMPOSE[@]}" \
  >"$RESULTS/$STAMP-resources.md" &
SAMPLER=$!

status=0
"${COMPOSE[@]}" run --rm --name qrza-loadtest-k6 k6 run /loadtest/k6.js \
  2>&1 | tee "$RESULTS/$STAMP-k6.log" || status=$?

kill "$SAMPLER" && wait "$SAMPLER" || true
SAMPLER=""
cat "$RESULTS/$STAMP-resources.md"

"${COMPOSE[@]}" logs --no-log-prefix api worker >"$RESULTS/$STAMP-server.log"

{
  echo "responses by status in the API log:"
  "${COMPOSE[@]}" logs --no-log-prefix api | grep -oE 'HTTP/1\.1" [0-9]{3}' | awk '{print $2}' | sort | uniq -c
  echo "errors in the API and worker logs:"
  grep -ciE 'traceback|\[error' "$RESULTS/$STAMP-server.log" || true
  echo "expenses, settlements, unpublished outbox events:"
  "${COMPOSE[@]}" exec -T postgres psql -U qrza -d qrza_loadtest -At -c \
    "SELECT (SELECT count(*) FROM qrza.expenses), (SELECT count(*) FROM qrza.settlements),
            (SELECT count(*) FROM qrza.outbox_events WHERE published_at IS NULL)"
  echo "app.ledger_mismatches rows after the run:"
  "${COMPOSE[@]}" exec -T postgres psql -U qrza -d qrza_loadtest -At -c \
    "SELECT count(*) FROM app.ledger_mismatches(20)"
} | tee "$RESULTS/$STAMP-after.txt"

# k6 exits 99 when a threshold is missed: a result to report, not a broken run.
[ "$status" -eq 0 ] || echo "k6 exit status $status (99 means a threshold was missed)"
[ "$status" -eq 0 ] || [ "$status" -eq 99 ]
