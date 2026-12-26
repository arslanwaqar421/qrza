# Observability

Phase 1 of SAD 10.1: errors, metrics, request IDs across tasks, and the nightly
ledger reconciliation. Everything is self-hosted, optional, and off until its
setting is given. Nothing is sent anywhere by default.

| Signal | How | Setting |
|---|---|---|
| Logs | structlog JSON on stdout, `request_id` on every line, tasks included | `QRZA_LOG_JSON=true` |
| Errors | GlitchTip (Sentry-compatible), API and worker | `QRZA_SENTRY_DSN`, `QRZA_RELEASE` |
| Metrics | Prometheus, from the API's Gunicorn master on its own port | `QRZA_METRICS_PORT`, `QRZA_METRICS_BIND` |
| Ledger health | Nightly `qrza.reconcile_ledger` task; a mismatch is an error log and a GlitchTip alert | Runs whenever Beat does |

Not yet: OpenTelemetry traces (optional at first in the SAD), outbox-lag metrics
(after the transactional outbox lands), task-age metrics, Grafana dashboards, and
error reporting from the Expo app and the admin dashboard (follow-ups).

## Data that leaves

- **GlitchTip** is the only new outbound destination, and only when
  `QRZA_SENTRY_DSN` is set; point it at the self-hosted GlitchTip. Every event is
  rebuilt from an allowlist (`qrza.core.telemetry.scrub`): exception type and
  module, stack frames (file, function, line, source line), release, environment
  and the request ID. Exception messages (which can quote data, such as an email in
  a database error), local variables, request headers, bodies and query strings,
  users, breadcrumbs and extra context are all dropped. No performance traces or
  profiles are sent.
- **Metrics** carry no user, workspace or request data: routes are labelled by
  their template (`/api/v1/workspaces/{workspace_id}/expenses`), never the raw path.
  The port binds to `127.0.0.1` by default. To let Prometheus scrape it, set
  `QRZA_METRICS_BIND` to the API's address on the private Docker network (or
  `0.0.0.0` inside the container) and never publish the port on the host.
- **IP-to-city database**: with `QRZA_IP_CITY_DB` set, the worker downloads a file
  from `download.db-ip.com` each month. Looking an address up happens on our own
  disk; no address is sent or logged.
- **Reconciliation** reports counts and debt or revision ids only.

## Metrics

| Metric | What |
|---|---|
| `qrza_http_requests_total{method,route,status}` | Requests answered |
| `qrza_http_request_duration_seconds{method,route}` | Latency histogram (p50, p95, p99 with `histogram_quantile`) |
| `qrza_db_pool_checked_out` | Database connections in use, summed over workers |
| `qrza_celery_queue_length{queue}` | Messages waiting per Celery queue, read from Redis at scrape time |
| `qrza_celery_broker_up` | Whether Redis answered that read |

`ops/observability/prometheus.yml` scrapes the API, and
`ops/observability/alerts.yml` holds the initial alerts: 5xx above 1% for 5
minutes, p95 above 500 ms for 15 minutes, a critical-queue backlog for over 2
minutes (standing in for task age), and the broker down. Prometheus and Grafana
run on the private network with no published ports.

## Nightly reconciliation

At 03:15 UTC Beat queues `qrza.reconcile_ledger` on the `scheduled` queue. It
calls `app.ledger_mismatches` (migration 0050), which recomputes, across all
workspaces, every debt's outstanding amount from its ledger entries and every
revision's payer and split totals. It answers only with no user in context, and
only with a count and up to 20 ids per kind. Any mismatch is logged as
`ledger_mismatch` and sent to GlitchTip as an error, which should page someone.
A mismatch means the ledger's own checks were bypassed or are wrong: stop writes
to the affected group if needed, and investigate from the ids.

## Request IDs

Every request gets an `X-Request-ID` (the client's, when well formed). It is on
every log line and error event of that request and rides in the headers of every
Celery task the request queues (`qrza_request_id`), so a task's log lines carry
the same ID.
