# Redis loss

Redis holds nothing authoritative: PostgreSQL is the record. It holds

- the Celery broker queues (`critical`, `notifications`, `files`, `reports`,
  `scheduled`) and task results (kept an hour),
- rate-limit counters.

So the fix is to bring Redis back, empty if need be, and restart what uses it.

1. Try to start it as it was: `$QRZA_COMPOSE up -d redis`. It reloads its
   append-only file. If the file is corrupt, move it aside and start empty.
2. Restart the users of Redis so they reconnect cleanly:
   `$QRZA_COMPOSE restart api worker file-worker report-worker beat`.
3. Check: `https://<api name>/health` is OK and the worker logs show them consuming.

What an empty Redis means:

- Rate limits start again from zero. Harmless.
- Tasks that were queued and not yet run are gone:
  - Notifications keep their inbox row; ones whose push or email had not gone out
    have `sent_at` empty and are not sent again. Once the transactional outbox is
    deployed (SAD 7.1), events not yet published are relayed again on their own;
    events published but not yet processed (`published_at` set, `processed_at`
    empty) still need re-queueing (follow-up: a re-queue command).
  - Report exports that were building end as failed (`build_timed_out`); people ask
    for them again.
  - Uploads waiting for their file check stay unchecked; they can be uploaded again.
  - Recurring expenses are not lost: Beat runs the recurring job again on its
    schedule and it picks up what is due.
