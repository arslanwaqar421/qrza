# Decisions

Product and engineering decisions that change how QRZA is built. The full specs
(System Architecture, Database Design and API Specification) live in Claude Docs;
anything there marked **Proposal** is not settled until it appears here.

## 2026-12-17: Ledger rules confirmed by Arslan

1. **Multi-payer expenses are netted first.** For each expense, every
   participant's net position is what they paid minus their own share. People
   with a negative net owe the creditors (positive net), split in proportion to
   each creditor's positive net.
2. **Leaving a group needs a zero balance.** A participant cannot leave a group
   while they owe or are owed money in it. They can leave once their balance is
   zero, or after a group Owner records a write-off of the remaining balance.
3. **Only the recorder can cancel a pending settlement.** A settlement that is
   still pending can be cancelled only by the person who recorded it.

Status: not yet written into the Database Design and API Specification docs.

## 2026-12-17: Hosting and services

- No paid services for now. QRZA is self-hosted on the team's own machine with
  Docker Compose, not on AWS. The hosting plan in the architecture doc is
  tentative.
- Object storage is RustFS (S3-compatible), not MinIO. The image version is
  pinned and upgraded deliberately.
- `main` is protected: every change lands through a pull request.

## 2026-12-22: Invitation endpoints

- Revoking an invitation stays `POST {ws}/invitations/{id}/revoke` (it answers
  the revoked invitation); the clients already use it. The API spec's
  `DELETE {ws}/invitations/{id}` is not built.
- An invitation token always travels in a POST body, never in a URL, so it stays
  out of access logs and proxies: the preview is `POST /invitations/preview`
  `{token}`, not `GET /invitations/preview?token=`, as for group invitations.
- `POST {ws}/invitation-links` makes a shareable link; it is the same as
  `POST {ws}/invitations` with `kind: link`, which still works.
- `POST /invitations/reject` ends an email invitation for good. A link is
  shared, so rejecting it changes nothing for anyone else.

## 2026-12-22: Google sign-in

- Google only for now; Sign in with Apple waits for the Apple Developer
  Program. The provider stays in the path (`/auth/oauth/{provider}`), so Apple
  is added without changing the API; any other provider answers 404
  `oauth_provider_not_found`.
- The admin web's `GET /auth/oauth/google/callback` answers the token pair as
  JSON (201 for a new account, else 200), like `POST /auth/oauth/google`,
  instead of setting a refresh cookie and redirecting: the API sets no cookies,
  and the admin is a server (BFF) that keeps the tokens in its own cookies.
- The API binds the web sign-in to the browser that started it. The 302 from
  `GET /auth/oauth/google/authorize` carries a random binding in the
  `X-OAuth-Binding` response header, never in a URL; Redis keeps only its
  SHA-256 with the state. The admin's server calls `/authorize` itself, keeps the
  binding in an HttpOnly cookie, and sends it back in the `X-OAuth-Binding`
  request header when it calls the callback with the `code` and `state` Google
  sent back. A missing or wrong binding gets the same 401 `oauth_failed` and
  uses up the state, so a leaked redirect URL (history, a proxy log, an
  extension) signs nobody in and cannot be raced.
- Every failure to trust Google's answer (token, nonce, state or code) gets the
  same 401 `oauth_failed`. A new account needs an email Google verified (403
  `email_not_verified` otherwise) and starts with that email verified.

## 2026-12-23: Transactional outbox

How `qrza.outbox_events` (migration 0045) departs from DB design 6.6 and the
SAD's retry rule, and why:

- No `payload` column. Every event names its aggregate (`aggregate_id`) and
  the consumer reads the current row as the recipient, under row-level
  security. No notification text or personal data is copied into a second
  table, and a worker never acts on a stale copy.
- The row carries `user_id` (the recipient). RLS needs an owner, and
  qrza_policy may not write. So the relay claims and stamps each recipient's
  rows as that user, and only they can see or change them. `workspace_id` is
  kept as well.
- The row carries `available_at` (when it may be tried again after a failed
  publish) and `processed_at`. The consumer reads `processed_at` before it
  works and stamps it once the work is done. So a second publish of the same
  event does nothing, and a worker that dies midway still leaves the event
  for its redelivered task.
- One partial index, `(user_id, id) WHERE published_at IS NULL`, instead of
  an index over the whole table. The relay only ever looks for unpublished
  rows, per recipient and in order, and that index stays small.
- The relay retries without limit, waiting `2^attempts` seconds between
  tries, up to 300 s. The SAD says "5 tries from 10 s". A failed publish means
  the broker is unreachable, and the event is committed work that must not be
  dropped. The task the relay queues still has its own bounded retries (push
  and mail: 5 tries).

## 2026-12-23: Clean-up jobs

- Retention, which no spec fixes: notifications are deleted once read and over
  30 days old, and unread ones are kept. Outbox events are deleted 3 days after
  they were published. Both were chosen by the product owner.
- Expired exports and abandoned uploads are deleted with their objects, not
  marked `expired`.
- Invitations past their expiry are marked `expired`, never deleted, so the
  audit trail keeps them.
- `qrza_app` still never deletes. Deleting is done only by four SECURITY
  DEFINER functions owned by the new `qrza_janitor` role (NOLOGIN, BYPASSRLS,
  DELETE on those four tables only). Each one encodes its own rule and works
  only in the workspace in context.
