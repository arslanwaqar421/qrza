#!/usr/bin/env bash
# Run pgBackRest inside the postgres container, as postgres, for the qrza stanza.
#
#   ops/backup/pgbackrest.sh backup --type=full
#   ops/backup/pgbackrest.sh check
#   ops/backup/pgbackrest.sh info
#
# QRZA_COMPOSE is the compose command for production, for example
#   "docker compose -f compose.prod.yml -f ops/compose.backup.yml"
# The repository passphrase comes from the container's environment
# (QRZA_PGBACKREST_ENV in ops/compose.backup.yml), never from here.
set -euo pipefail

: "${QRZA_COMPOSE:?set QRZA_COMPOSE to the production compose command}"
read -r -a compose <<<"$QRZA_COMPOSE"

exec "${compose[@]}" exec -T -u postgres postgres pgbackrest --stanza=qrza "$@"
