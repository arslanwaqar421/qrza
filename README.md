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
cp .env.example .env    # optional: every setting has a local default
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
bucket; then `api`, `worker` and `beat` start. The API reloads when
you edit files under `backend/src`.

Stop with `docker compose down` (add `-v` to wipe the database and files).

## Backend

```bash
cd backend
uv sync                          # Python 3.12 and all dependencies into .venv
uv run uvicorn qrza.main:app --reload   # needs Postgres and Redis, e.g. from compose
```

Code lives in `backend/src/qrza`:

- `core/`: the shared kernel (settings, database, error model, logging, request IDs, storage).
- `modules/`: the 14 domain modules from the architecture doc (`auth`, `users`,
  `tenancy`, `membership`, `rbac`, `groups`, `expenses`, `debts`, `settlements`,
  `payment_accounts`, `notifications`, `attachments`, `audit`, `reporting`).
  Each has `api/`, `service/`, `domain/` and `repo/` layers and a `public.py`,
  the only file other modules may import.
- `health/`: `GET /health` and `GET /health/ready`.
- `worker.py`: the Celery app used by the `worker` and `beat` containers.
- `cli.py`: operational commands, for example `python -m qrza.cli bootstrap-storage`.

Errors follow RFC 9457 Problem Details (`application/problem+json`) with a stable
`code` and the request's `X-Request-ID`.

### Checks

```bash
cd backend
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports      # module boundary contracts
uv run pytest            # unit tests
QRZA_RUN_INTEGRATION=1 uv run pytest   # also integration tests; needs compose's postgres and redis
```

### Database roles and tenant context

| Role | Used by | Notes |
| --- | --- | --- |
| `qrza_owner` | Owns every table (no login) | `FORCE ROW LEVEL SECURITY` applies to it too |
| `qrza_migrator` | Alembic | Logs in, then `SET ROLE qrza_owner` |
| `qrza_app` | API and workers, through PgBouncer | `NOBYPASSRLS`; the API refuses to start as anything stronger |
| `qrza_policy` | Owns the RLS helper functions (no login) | `BYPASSRLS`, read-only |
| `qrza_readonly` | Reports and ledger checks | `NOBYPASSRLS` |

`python -m qrza.cli bootstrap-db` creates them with a superuser URL
(`QRZA_DATABASE_ADMIN_URL`); run it once per environment. Code gets a database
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
npm run lint && npm run typecheck && npm run build
```

## Mobile app

```bash
cd mobile
cp .env.example .env
npm install
npx expo start       # open with Expo Go, or press a / i for an emulator
npm run lint && npm run typecheck
```

On a real phone, set `EXPO_PUBLIC_QRZA_API_URL` to your computer's LAN address
(for example `http://192.168.1.20:8000`), because `localhost` is the phone itself.

## How changes land

`main` is protected. Work happens on a branch and reaches `main` through a pull
request. CI (`.github/workflows/ci.yml`, free GitHub-hosted runners) runs on
every pull request:

- Backend: ruff, mypy, import-linter, and pytest against real PostgreSQL and Redis
  (including an Alembic upgrade and downgrade round trip).
- Admin: ESLint, TypeScript and a production build.
- Mobile: ESLint and TypeScript.

## Decisions and specs

Settled decisions are in [docs/decisions.md](docs/decisions.md). The System
Architecture, Database Design and API Specification documents are the source for
module layout, tables and endpoints.

## Not built yet

Next come the tenancy tables and Row-Level Security policies, then the domain
endpoints. Caddy and the production Compose file come with deployment.
