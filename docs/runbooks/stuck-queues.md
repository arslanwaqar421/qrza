# Stuck queues

Background work is not moving: mails or pushes do not arrive, uploads stay
"checking", exports never finish, or recurring expenses are late.

Queues (`qrza.worker`): `critical` (mail), `notifications` (push and email
delivery) and `scheduled` (recurring expenses) on the main worker, `files` (upload
checks) on `file-worker` and `reports` (exports) on `report-worker`.

1. Are the workers and Beat running?
   `$QRZA_COMPOSE ps worker file-worker report-worker beat` and
   `$QRZA_COMPOSE logs --tail=200 worker file-worker report-worker beat`.
   A worker that exits at start may be refusing an unsafe database role (its log
   says so); fix `QRZA_DATABASE_URL` rather than the check.
2. What are the workers doing?
   ```sh
   $QRZA_COMPOSE exec worker celery -A qrza.worker inspect active
   $QRZA_COMPOSE exec worker celery -A qrza.worker inspect reserved
   ```
3. How deep is each queue? With the Redis broker each queue is a list:
   ```sh
   $QRZA_COMPOSE exec redis sh -c 'for q in critical notifications files scheduled reports; do echo "$q $(redis-cli -a "$REDIS_PASSWORD" --no-auth-warning LLEN $q)"; done'
   ```
   (`REDIS_PASSWORD` as set for the Redis service; never paste it into chat or
   tickets.)
4. Common causes:
   - A dependency is down: SMTP relay, Expo Push, ClamAV or RustFS. Tasks retry
     with backoff; fix the dependency and they drain.
   - One task hangs a worker process: restart the worker
     (`$QRZA_COMPOSE restart worker`, or `file-worker` or `report-worker`). Tasks are
     acknowledged late, so the ones it was running go back on the queue.
   - Beat is down: recurring expenses stop being generated; restart `beat`.
   - The `reports` worker is down or slow: only exports wait; mail and push are
     unaffected by design.
5. Only as a last resort, and only for `reports`, purge the queue
   (`celery -A qrza.worker purge -Q reports`); those exports end as failed and
   people ask again. Do not purge the other queues: their tasks are not created
   again.
