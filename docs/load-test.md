# Load test

Measures the planned capacity (docs/decisions.md, item 12): 5,000 users, 500 at
the same time, 20 expense writes a second, p95 under 300 ms for reads and 500 ms
for writes. The kit is in `backend/loadtest/`. It is not part of CI, where shared
runners give unstable timings.

## Run it

Needs Docker and `openssl`; k6 runs from a pinned image.

```bash
backend/loadtest/run.sh          # full profile, about 20 minutes (half of it seeding)
backend/loadtest/run.sh smoke    # 6 users, under a minute of load
```

The stack is its own compose project, `qrza-loadtest`: own volumes, network and
image, no published ports, no `.env`, no SMTP server and push off. The script
removes that project before and after the run and touches nothing else. Raw
output lands in `backend/loadtest/results/` (not committed).

- `KEEP=1` leaves the stack up to look at afterwards.
- `USERS`, `RATE` (expense creates a second), `RAMP`, `DURATION` (both seconds)
  and `THINK_SECONDS` override the profile.

### What it does

The seed makes 100 workspaces of 50 members (5,000 users), each with one
50-person group, four groups of 10 and 200 expenses (20,000 in all). Every
expense goes through the app's posting code as `qrza_app`. Odd workspaces need
the recipient to confirm a settlement, even ones complete it at once. The seed
refuses to run unless `QRZA_ENVIRONMENT` is `local` or `test` and the database
name ends in `_loadtest`.

| Scenario | Full profile | Requests |
| --- | --- | --- |
| Browse | 480 users, pausing 5 to 15 s | dashboard, home, expense list |
| Settle | 20 users | record a 1.00 payment, then confirm it where the policy asks |
| Create | 20 a second, constant arrival | expenses, all four split methods, one in ten with 50 people |
| Sign-in | every user, on first use | `POST /auth/login`, reported apart (Argon2id) |

Load ramps up for 2 minutes and holds for 5. Every virtual user signs in as a
different seeded user and sends its own `X-Forwarded-For`, which the stack
trusts from its own Docker subnet only, so rate limits stay on.

### Against another environment

Not tried yet. `k6.js` takes `BASE_URL` and `MANIFEST`; through `run.sh` the
target is `LOADTEST_BASE_URL`, but the manifest is always the isolated stack's,
so run k6 directly:

```bash
docker run --rm -e BASE_URL=https://staging.example \
  -e MANIFEST=/load/manifest.json \
  -v "$PWD/backend/loadtest/k6.js:/load/k6.js:ro" \
  -v /path/to/manifest.json:/load/manifest.json:ro \
  grafana/k6:1.3.0 run /load/k6.js
```

The environment needs its own test users and a manifest shaped like the one
`seed.py` writes (the seed itself refuses a deployed environment), and must list
the k6 host in `QRZA_TRUSTED_PROXY_IPS`, or the per-IP sign-in limit applies to
the whole run.

## Results, 30 December 2026

**The target is not met.** Errors stay near zero and the ledger stays correct,
but p95 is around 20 s for both reads and writes.

k6 and the whole stack shared one laptop, so **these are not production capacity
numbers**.

| | |
| --- | --- |
| Commit | `afe555f` |
| Command | `backend/loadtest/run.sh` |
| Machine | Apple M1 Pro, 16 GB, on battery (38% to 18%), low power mode off |
| Docker | 28.3.3, 8 CPUs, 7.65 GiB |
| Also running | the development stack's Postgres, PgBouncer and Redis, idle |

### Settings

Repository defaults: 8 Gunicorn workers (one per CPU), a database pool of 10 plus
10 overflow per worker, PgBouncer in transaction mode with 20 server connections
and 500 clients, one Celery worker with concurrency 2, Beat, and an untuned
`postgres:16-alpine`.

What differs from `docker-compose.yml`, or was added:

- The API runs the image's Gunicorn command, not `uvicorn --reload`.
- One JWT key pair per run, shared by the workers.
- `QRZA_TRUSTED_PROXY_IPS` set to the stack's subnet.
- Metrics on (port 9464), and PgBouncer `STATS_USERS` so pools can be sampled.
- No RustFS, ClamAV or report worker: nothing in the scenarios uses them.
- The seed's notification events are marked as delivered before the run.

### Latency

| Request | Count | Rate /s | p50 ms | p95 ms | p99 ms | Errors | p95 target | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Sign-in | 720 | 1.6 | 2021 | 21319 | 23452 | 0.00% | none | |
| Dashboard | 4464 | 14.9 | 1333 | 20150 | 21617 | 0.00% | < 300 | missed |
| Home | 4555 | 15.2 | 2701 | 39664 | 42937 | 0.00% | < 300 | missed |
| Expense list | 4711 | 15.7 | 1677 | 19737 | 21740 | 0.00% | < 300 | missed |
| Expense create | 5841 | 19.5 | 1723 | 19670 | 21419 | 0.03% | < 500 | missed |
| Settlement record | 342 | 1.1 | 1274 | 20205 | 21370 | 0.00% | < 500 | missed |
| Settlement confirm | 171 | 0.6 | 1309 | 19412 | 21029 | 0.00% | < 500 | missed |

Sign-in is measured over the whole run, the rest over the 5 minutes at full load.

- No 429 or 503 on any route.
- The API log has 19,988 responses of 200 and 6,273 of 201. Two expense creates
  got no response (one connection reset, one closed early). The cause was not
  investigated; no Gunicorn worker restarted.
- The create rate fell short: 160 arrivals were dropped. Slow creates also pushed
  k6 to its 200 create users, so up to 696 users were active, not 500.
- Browse users wait for each answer before pausing, so the slow responses cut the
  read load to about a third of what 480 users would send a fast server.
- `app.ledger_mismatches` reports **none** after the run (also none after
  seeding), with 25,839 expenses and 434 settlements.

### First bottleneck: PostgreSQL CPU

Sampled about every 5 s at full load (65 samples):

| Measure | Mean | Max |
| --- | --- | --- |
| PostgreSQL CPU (800% is all 8 CPUs) | 611% | 731% |
| API CPU | 100% | 347% |
| k6 CPU | 13% | 45% |
| PostgreSQL active sessions | 15.0 | 20 |
| of those, running rather than waiting | 14.4 | 20 |
| PgBouncer active server connections (of 20) | 19.1 | 20 |
| PgBouncer waiting clients | 82 | 140 |
| `qrza_db_pool_checked_out` | 58 | 93 |
| Celery queue length, every queue | 0 | 0 |

PostgreSQL takes most of the machine and its sessions are computing, not waiting
on locks or disk. All 20 server connections are held, so requests queue in
PgBouncer and in the API's pools. The API, k6, Redis and the worker are not the
limit. More server connections would not help while the CPU is full.

**Not settled:** which queries cost the CPU. `pg_stat_statements` was not on. One
lead, seen while seeding: after about 12,300 expenses PostgreSQL had made about
24 million scans of the `workspace_members` user index, roughly 1,900 per
expense, which points at row-level security and ledger checks that run once per
row.

For comparison, the smoke profile (6 users, a much smaller seed) has p50 under
100 ms everywhere and meets every target but expense create (p95 767 ms over 61
requests).

### Follow-ups

None of these is done here.

1. Turn on `pg_stat_statements`, rerun, and find the queries behind the CPU,
   starting with the per-row row-level security helpers.
2. After that, size the PgBouncer and API pools again.
3. Rerun on mains power with k6 on another machine, or on staging.
4. Find why the two expense creates lost their connection.
5. Gunicorn logs `Control server error: Permission denied: '/home/qrza'` at
   every start: the image's user has no home directory.
