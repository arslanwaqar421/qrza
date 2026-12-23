# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

QRZA is a multi-tenant expense-sharing app (split bills, track debts, record
settlements). Monorepo: `backend/` (FastAPI, async SQLAlchemy 2, Alembic, Celery,
PostgreSQL 16, Redis), `admin/` (Next.js), `mobile/` (Expo / React Native).
The README is thorough on environment variables and deployment; read it before
touching settings, auth cookies, storage or SMTP.

Also read `admin/AGENTS.md` and `mobile/AGENTS.md` before working in those apps:
the Next.js and Expo versions have breaking changes compared with training data
(read `admin/node_modules/next/dist/docs/` and the versioned Expo docs; add
mobile packages with `npx expo install`, never `npm install <pkg>`).

## Commands

Full stack: `cp .env.example .env && docker compose up --build` (API on :8000,
Mailpit :8025, RustFS console :9001, Postgres :5432 direct / :6432 PgBouncer).

Backend (run from `backend/`; `QRZA_ENVIRONMENT` must always be set, nothing defaults):

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports                                   # module boundary contracts
QRZA_ENVIRONMENT=test uv run pytest                   # unit only; integration tests skip
QRZA_ENVIRONMENT=test QRZA_RUN_INTEGRATION=1 uv run pytest tests/integration/test_expenses_api.py -k name
uv run alembic revision --autogenerate -m "..."       # then rename/renumber, see Migrations
uv run alembic upgrade head                           # needs QRZA_MIGRATOR_DATABASE_URL
```

Integration tests need compose's postgres, pgbouncer and redis, plus the
`QRZA_DATABASE_URL` / `QRZA_MIGRATOR_DATABASE_URL` / `QRZA_DATABASE_ADMIN_URL` /
`QRZA_REDIS_URL` variables (see `.github/workflows/ci.yml` for a working set).
They connect as `qrza_app` through PgBouncer in transaction mode, like the API.

Admin (`admin/`): `npm run dev`, `npm run lint`, `npm run typecheck`, `npm test`
(Vitest; one file: `npx vitest run path/to/file.test.tsx`), `npm run build`.

Mobile (`mobile/`): `npx expo start`, `npm run lint`, `npm run typecheck`,
`npm test` (Jest; one file: `npx jest __tests__/money.test.ts`).

## Backend architecture

`backend/src/qrza/`:

- `core/` is the shared kernel (settings, db sessions, Problem Details errors,
  money, paging, rate limiting, storage, mail, push). It must never import
  `qrza.modules` (enforced by import-linter).
- `modules/<name>/` are the domain modules (auth, users, tenancy, membership,
  rbac, groups, expenses, debts, settlements, payment_accounts, notifications,
  attachments, comments, recurring, audit, reporting). Each has layers
  `api -> service -> (domain | repo)`, enforced by import-linter; a new module
  must be added to the `containers` list in `pyproject.toml`.
- **Other modules import only from a module's `public.py`.** Its docstring says
  what it exports and why. Exception: `debts/http.py` exports the debts router
  separately to break a groups <-> debts import cycle.
- `main.py` builds the app; module routers are mounted under `/api/v1`.
  `worker.py` is the Celery app; tasks are routed to named queues (mail,
  delivery, file checks, recurring, exports), and `report-worker` and `beat`
  run as separate containers.

### Tenancy and Row-Level Security

Isolation between workspaces is enforced in PostgreSQL, not only in Python:

- The API and workers connect as `qrza_app` (`NOBYPASSRLS`); startup refuses a
  stronger role. Tables are owned by `qrza_owner` with `FORCE ROW LEVEL SECURITY`;
  RLS helper functions are owned by the read-only `qrza_policy` role.
- Get a database session only through `qrza.core.db.tenant_session`, which sets
  `app.user_id`, `app.workspace_id`, `app.access_mode` and `app.oversight` with
  transaction-local `set_config` (safe under PgBouncer transaction pooling).
  Never use session-level `SET`.
- New tables need RLS policies in their migration (see `20261218_0005_ledger.py`
  for the pattern) and an `*_rls.py` integration test alongside the `*_api.py` one.

### Ledger rules (docs/decisions.md)

- Multi-payer expenses are netted per expense: net = paid - own share; debtors
  owe creditors in proportion to each creditor's positive net.
- A participant can leave a group only at zero balance (or after an Owner
  write-off).
- Only the recorder can cancel a pending settlement.
- Expenses are edited and reversed through posting (`expenses/service/posting.py`),
  with revisions, rather than updated in place.

### Conventions

- Errors are RFC 9457 Problem Details (`application/problem+json`) with a stable
  `code` and the request's `X-Request-ID`.
- Money uses `qrza.core.money.Money`: non-negative integer minor units, floats
  refused. Direction lives in debtor/creditor roles, not a sign; signed nets
  are plain `int` minor units. The database stores `numeric(18, 2)`, so only
  currencies with at most two decimals are supported.
- Secrets travel in POST bodies or URL fragments, never query strings (e.g.
  invitation preview is `POST /invitations/preview {token}`; email links put the
  token after `#`).

### Migrations

Files are named `YYYYMMDD_NNNN_slug.py` with sequential four-digit revision ids
(`revision = "0043"`, `down_revision = "0042"`). Migrations are
expand-then-contract: add in one release, remove in a later one. CI runs an
upgrade/downgrade round trip, so every migration needs a working `downgrade`.

## Admin architecture

The browser never holds an API token. `src/app/api/session/*` signs in and keeps
access/refresh tokens in httpOnly SameSite=Strict cookies; `src/app/api/bff/[...path]`
forwards UI calls to the API and adds the bearer token. State-changing calls
must come from the admin origin with `X-QRZA-CSRF: 1`. Server-only code is in
`src/lib/server/`, browser code in `src/lib/client/`.

## Mobile architecture

Expo Router: every file in `src/app/` is a screen (`(app)/` is the signed-in
area); API clients in `src/api/`, session in `src/auth/`. `ios/` and `android/`
are generated; configure native behaviour in `app.config.ts` / `app.json`.

## Specs and decisions

The System Architecture, Database Design and API Specification live in Claude
Docs and are the source for module layout, tables and endpoints. Anything marked
**Proposal** there is not settled until it is recorded in `docs/decisions.md`,
which also overrides the specs where they differ. The spec proposals Arslan
approved are listed there (2026-12-21 entry); check it before treating a spec
detail as open or as final.

## Process

`main` is protected: work on a branch and land through a pull request. CI
(`.github/workflows/ci.yml`) runs all three apps' checks. The repository uses
SHA-256 git object IDs, which is why CI checks out with plain git instead of
`actions/checkout`.
