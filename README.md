# QRZA

QRZA by WAMO Labs: a multi-tenant expense-sharing app for Pakistan. Split bills,
track who owes whom and record settlements.

This repository is a monorepo:

| Folder | What it is | Stack |
| --- | --- | --- |
| `backend/` | API, Celery workers and migrations | Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, Celery, Redis, PostgreSQL 16 |
| `admin/` | Workspace admin dashboard | Next.js, TypeScript |
| `mobile/` | End-user app for Android and iOS | React Native, Expo, TypeScript |
| `docs/` | Decisions that change how QRZA is built | Markdown |

Everything runs on free, open-source software on our own machine: PostgreSQL,
Redis, RustFS for S3-compatible file storage and Mailpit to catch email locally.

## Run it locally

You need Docker with Compose. Node 22 and [uv](https://docs.astral.sh/uv/) are
only needed to work on the apps outside Docker.

```bash
cp .env.example .env    # sets QRZA_ENVIRONMENT=local, which has no default
docker compose up --build
```

| Service | Address |
| --- | --- |
| API | http://localhost:8000 (interactive docs at `/docs`) |
| Liveness / readiness | http://localhost:8000/health, http://localhost:8000/health/ready |
| RustFS console | http://localhost:9001 (credentials from `.env`) |
| Mailpit inbox | http://localhost:8025 |
| PostgreSQL | `localhost:5432` (direct), `localhost:6432` (PgBouncer, what the API uses) |
| Redis | `localhost:6379` |

On start, the one-off `migrate` service creates the database roles
(`qrza.cli bootstrap-db`), runs `alembic upgrade head` and creates the storage
bucket; then `api`, `worker`, `report-worker` and `beat` start. The API reloads when
you edit files under `backend/src`.

Stop with `docker compose down` (add `-v` to wipe the database and files).

## Backend

```bash
cd backend
uv sync                          # Python 3.12 and all dependencies into .venv
uv run uvicorn qrza.main:app --reload   # needs Postgres and Redis, e.g. from compose
```

Settings come from `QRZA_*` environment variables, or from the repository's
`.env` (copied from `.env.example`) and then `backend/.env`. `QRZA_ENVIRONMENT`
(`local`, `test`, `staging` or `production`) must always be set; nothing
defaults to `local`. Staging and production also need, among others:

- `QRZA_JWT_PRIVATE_KEY`, `QRZA_JWT_PUBLIC_KEY`; during a key rotation also
  `QRZA_JWT_PREVIOUS_PUBLIC_KEY` with `QRZA_JWT_PREVIOUS_PUBLIC_KEY_EXPIRES_AT`
  (ISO 8601 with a time zone; the old key stops verifying then). An expiry
  more than an hour ahead is refused at startup.
- `QRZA_REDIS_URL` with a password (`redis://:password@host:6379/0`).
- `QRZA_PAYMENT_ACCOUNT_KEYS`: the key ring that encrypts payment account
  numbers at rest, `id:key,id:key`, each key 32 random bytes, base64
  (`openssl rand -base64 32`), ids 1 to 32767; and `QRZA_PAYMENT_ACCOUNT_KEY_ID`,
  the id of the key new numbers are sealed with (optional while the ring holds
  one key). To rotate, add a key under a new id and point the id at it. Each
  row remembers its key, so keep every old key in the ring (and backed up)
  while rows sealed with it exist. `python -m qrza.cli reencrypt-payment-accounts`
  moves them to the current key and `payment-keys` shows when an old one can go
  (`docs/runbooks/key-rotation.md`).
- `QRZA_PAYMENT_ACCOUNT_INDEX_KEY`: 32 random bytes, base64, different from the
  keys above, which keys the duplicate-account check. It does not rotate:
  never change it once accounts exist.
- `QRZA_S3_ACCESS_KEY`, `QRZA_S3_SECRET_KEY`: the local defaults are refused.
- `QRZA_S3_PUBLIC_URL`: the https base (scheme, host, port) of object storage
  as phones and browsers reach it, used in the presigned upload and download
  URLs. Leave it unset when `QRZA_S3_ENDPOINT_URL` is itself that https address;
  set it when the API reaches storage at an internal address. The bucket's
  CORS must allow the admin origin to POST uploads from a browser. The URL
  must be https when deployed (staging and production refuse anything else). The
  reverse proxy in front of RustFS should add `X-Content-Type-Options: nosniff`
  to every response, so browsers never guess a download's type. Clients
  upload under `uploads/` and the worker copies each file out of there before
  checking it. A file whose type checks out is then scanned by ClamAV (the
  `clamav` service, `QRZA_CLAMAV_HOST`). Staging and production refuse to
  start any process (API, workers, beat) without `QRZA_CLAMAV_HOST`, because
  the settings check is global, so set it everywhere even though only the
  worker connects to it. Anything ClamAV finds quarantines the file. If
  ClamAV does not answer, the check is retried
  and the file stays unserved. A file that passes is re-encoded with Pillow,
  which drops EXIF (GPS included) and all other metadata. The clean copy is what is served. Its
  SHA-256 is stored in `files.sha256`, and a 512 px thumbnail is written under
  `thumbs/`. The clean copy may be a little larger than the upload; its size is
  what is recorded and counted, and a file that then puts the workspace over
  its quota is quarantined. A check is stopped after 60 s (soft limit, the file is
  quarantined) or 75 s (hard limit: the process is killed and the task is
  requeued; from the third delivery of the same check the file is quarantined
  unchecked). A check that dies
  while decoding leaves a Redis mark, so the redelivered task quarantines the
  file instead of decoding it again.
  In production the `files` queue has a worker of its own (`file-worker`), with a
  memory limit, so a hostile image never shares a process with mail or delivery.
  The `report-worker` writes report exports under `exports/`.
  Profile pictures, workspace logos and group pictures are kept under
  `pictures/` as one small WEBP each, and served by `GET /api/v1/pictures/{id}`
  to the people allowed to see them; they never get a public URL.
  `python -m qrza.cli bootstrap-storage` sets lifecycle rules that expire
  `uploads/` and `exports/` after a day (if the storage does not support
  lifecycle rules it logs a warning, and leftovers must be cleaned by hand).
  The hourly clean-up job deletes upload rows whose window passed without a
  completed upload, and expired exports, with their objects.
  Known limitation of report exports: PDFs use a built-in Latin-1 font
  (Courier) with nothing embedded, so Urdu and other non-Latin names print as
  `?` there. CSV exports keep full Unicode (UTF-8 with a byte order mark, so
  Excel reads Urdu correctly).
- `QRZA_TRUSTED_PROXY_IPS`: the reverse proxies (addresses or networks, comma
  separated) whose `X-Forwarded-For` gunicorn trusts. Empty trusts none; `*` is
  refused.
- `QRZA_IP_CITY_DB`: the file that holds DB-IP's free IP-to-city database, which
  puts a city next to each signed-in device. Optional; unset, no city is shown.
  The `scheduled` worker downloads it (about 60 MB, unpacked to 125 MB, from
  `https://download.db-ip.com`) and checks hourly for the month's new release;
  the API only reads it, so both need the same volume (`/var/lib/qrza` in the
  image; the API can mount it read-only). `python -m qrza.cli update-ip-cities`
  fetches it at once. No address leaves the server. The city can only be right
  when the API sees people's own addresses: set `QRZA_TRUSTED_PROXY_IPS`, and
  `QRZA_ADMIN_FORWARD_CLIENT_IP` for the admin (below).
- `QRZA_CORS_ORIGINS`: exact origins; `*` is refused.
- `QRZA_SMTP_HOST` and `QRZA_SMTP_FROM` (the sender address), with
  `QRZA_SMTP_USERNAME` and `QRZA_SMTP_PASSWORD` if the server needs them;
  `QRZA_SMTP_SECURITY` is `starttls` (default, port 587) or `ssl` (port 465),
  and `QRZA_SMTP_PORT` overrides the port. `none` (plain text) is refused
  outside local and test. Without a host, local runs send no mail.
- `QRZA_APP_BASE_URL`: an https base for the links in mails
  (`{base}/verify-email#token=...`, `{base}/reset-password#token=...`). The token
  is in the fragment, so it never reaches a server or a Referer header; the app
  reads it from there and posts it to the API. Notification emails link to
  `{base}/notifications`.
- Push notifications go through Expo's push service and are on by default in
  staging and production (`QRZA_PUSH_ENABLED=false` turns them off; local and
  test runs default to off and never call Expo). `QRZA_EXPO_PUSH_URL` defaults
  to `https://exp.host/--/api/v2/push/send` and must be https when deployed;
  `QRZA_EXPO_ACCESS_TOKEN` is optional, needed only if the Expo project
  requires access tokens for push.
- Google sign-in (off when unset): `QRZA_GOOGLE_CLIENT_IDS`, the OAuth client
  IDs (comma separated) whose ID tokens the apps may send. For the admin web's
  code flow, `QRZA_GOOGLE_WEB_CLIENT_ID`, `QRZA_GOOGLE_WEB_CLIENT_SECRET` and
  `QRZA_GOOGLE_WEB_REDIRECT_URI` (https when deployed), all three or none; the
  admin's server passes the `X-OAuth-Binding` header from the start to the
  callback (docs/decisions.md). The
  API fetches Google's public keys from `https://www.googleapis.com` and
  exchanges codes at `https://oauth2.googleapis.com`.

Optional: `QRZA_PASSWORD_HASH_CONCURRENCY` (default 4 per process) and
`QRZA_PASSWORD_HASH_WAIT_SECONDS` (default 5) bound password hashing; past the
wait a sign-in gets 503. `QRZA_MAX_REQUEST_BODY_BYTES` (default 65536) caps a
request body; anything bigger gets 413 before it is parsed.

Code lives in `backend/src/qrza`:

- `core/`: the shared kernel (settings, database, error model, logging, request IDs, storage).
- `modules/`: the 16 domain modules (`auth`, `users`, `tenancy`, `membership`,
  `rbac`, `groups`, `expenses`, `debts`, `settlements`, `payment_accounts`,
  `notifications`, `attachments`, `comments`, `recurring`, `audit`, `reporting`).
  Each has `api/`, `service/`, `domain/` and `repo/` layers and a `public.py`,
  the only file other modules may import.
- `health/`: `GET /health` and `GET /health/ready`.
- `worker.py`: the Celery app used by the `worker`, `report-worker` and `beat` containers.
  Notification delivery goes through a transactional outbox (`core/outbox.py`,
  table `outbox_events`): the event is written in the transaction that caused
  it, and the `qrza.relay_outbox` task (nudged after the commit, at most once a
  second, and run by `beat` every 5 seconds) queues the delivery.
  The hourly `qrza.clean_up` task (`core/cleanup.py`, `scheduled` queue) works
  through each workspace as the system. It deletes notifications read and over
  30 days old, uploads still pending after their window, ready exports past
  their expiry (with their objects), and outbox events published over 3 days
  ago. It also marks pending invitations past their expiry `expired`.
  The hourly `qrza.anonymize_accounts` task (`core/anonymize.py`, `scheduled`
  queue) erases the personal data of accounts whose deletion was requested 30
  days ago and that owe or are owed nothing. **It cannot be undone.** Watch for
  `anonymize_held_back` and `anonymize_failed` in the worker's log.
- `cli.py`: operational commands, for example `python -m qrza.cli bootstrap-storage`.

Errors follow RFC 9457 Problem Details (`application/problem+json`) with a stable
`code` and the request's `X-Request-ID`.

### Checks

```bash
cd backend
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports      # module boundary contracts
QRZA_ENVIRONMENT=test uv run pytest    # unit tests
QRZA_ENVIRONMENT=test QRZA_RUN_INTEGRATION=1 uv run pytest   # also integration tests; needs compose's postgres and redis
```

### Database roles and tenant context

| Role | Used by | Notes |
| --- | --- | --- |
| `qrza_owner` | Owns every table (no login) | `FORCE ROW LEVEL SECURITY` applies to it too |
| `qrza_migrator` | Alembic | Logs in, then `SET ROLE qrza_owner` |
| `qrza_app` | API and workers, through PgBouncer | `NOBYPASSRLS`; the API refuses to start as anything stronger |
| `qrza_policy` | Owns the RLS helper functions (no login) | `BYPASSRLS`, read-only |
| `qrza_janitor` | Owns the clean-up, account-erasing and re-encryption functions (no login) | `BYPASSRLS`; `DELETE` on ten tables, column-level `UPDATE` on people, invitations and payment account ciphertext; never the ledger |
| `qrza_readonly` | Reports and ledger checks | `NOBYPASSRLS` |

`python -m qrza.cli bootstrap-db` creates them with a superuser URL
(`QRZA_DATABASE_ADMIN_URL`); run it once per environment, and again before
migrating when a new role appears (migration 0046 needs `qrza_janitor`). Code gets a database
session only through `qrza.core.db.tenant_session`, which writes `app.user_id`,
`app.workspace_id`, `app.access_mode` and `app.oversight` with transaction-local
`set_config`, so nothing leaks across PgBouncer's shared connections.

### Migrations

```bash
cd backend
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head      # needs QRZA_MIGRATOR_DATABASE_URL
```

Migrations are expand-then-contract: add first, remove a release later.

## Admin dashboard

```bash
cd admin
cp .env.example .env.local
npm install
npm run dev          # http://localhost:3000
npm run lint && npm run typecheck && npm test && npm run build
```

The browser never holds an API token. Sign-in goes through the admin server
(`/api/session/*`), which keeps the access and refresh tokens in httpOnly,
SameSite=Strict cookies (`__Host-` and Secure in production) and forwards the
UI's calls to the API through `/api/bff/*`, adding the bearer token there.
State-changing calls must come from the admin's own origin with the
`X-QRZA-CSRF: 1` header. Settings (server-side only, see `admin/.env.example`):
`QRZA_API_URL`, `QRZA_ADMIN_ORIGIN`, `QRZA_ADMIN_FORWARD_CLIENT_IP` and
`QRZA_ADMIN_GOOGLE_SIGN_IN`.

The `qrza-admin` image runs the standalone server as a non-root user on port
3000. The build needs no settings; all of them are read when the container
starts, so one image serves every environment. `GET /api/health` is its health
check (it does not check the API). With a read-only root filesystem it needs a
tmpfs at `/app/.next/cache`.

```bash
docker build -t qrza-admin admin
docker run --rm -p 3000:3000 \
  --read-only --tmpfs /app/.next/cache:uid=10001,gid=10001 \
  -e QRZA_API_URL=http://host.docker.internal:8000 \
  -e QRZA_ADMIN_ORIGIN=https://admin.example.pk \
  qrza-admin
```

On Linux, add `--add-host host.docker.internal:host-gateway`, or point
`QRZA_API_URL` at wherever the API runs. The image serves plain http, so put it
behind a TLS-terminating reverse proxy to sign in (see below).

In production:

- Serve the admin over HTTPS only. Its cookies are Secure with the `__Host-`
  prefix, so they are dropped over plain http.
- Set `QRZA_ADMIN_ORIGIN` to the public origin (e.g. `https://admin.example.pk`)
  when a reverse proxy terminates TLS, so the CSRF origin check compares the
  browser's `Origin` with the address users actually open.
- `QRZA_ADMIN_FORWARD_CLIENT_IP=true` must go with the API's
  `QRZA_TRUSTED_PROXY_IPS` listing the admin server's address, and the admin
  must be reachable only through the reverse proxy. Otherwise every admin
  request reaches the API from one IP, and all admins share the API's sign-in
  and refresh rate limits; their signed-in devices would show the admin server's
  city instead of their own.

## Mobile app

```bash
cd mobile
cp .env.example .env
npm install
npx expo start       # open with Expo Go, or press a / i for an emulator
npm run lint && npm run typecheck && npm test
```

On a real phone, set `EXPO_PUBLIC_QRZA_API_URL` to your computer's LAN address
(for example `http://192.168.1.20:8000`), because `localhost` is the phone itself.

## How changes land

`main` is protected. Work happens on a branch and reaches `main` through a pull
request. CI (`.github/workflows/ci.yml`, free GitHub-hosted runners) runs on
every pull request:

- Backend: ruff, mypy, import-linter, and pytest against real PostgreSQL and Redis
  (including an Alembic upgrade and downgrade round trip).
- Admin: ESLint, TypeScript, Vitest unit tests and a production build.
- Mobile: ESLint, TypeScript, Jest and an Android release bundle.

## Decisions and specs

Settled decisions are in [docs/decisions.md](docs/decisions.md). The System
Architecture, Database Design and API Specification documents are the source for
module layout, tables and endpoints.

## Production

`compose.prod.yml`, with Caddy (`ops/caddy/Caddyfile`) in front and the backup
overlay `ops/compose.backup.yml`, runs QRZA on one machine. Settings are in
`ops/env.production.example`;
[docs/runbooks/deploy.md](docs/runbooks/deploy.md) covers setup, updates and
rollback.
