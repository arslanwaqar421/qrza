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

Status: written into the Database Design and API Specification docs on 2026-12-24.

## 2026-12-17: Hosting and services

- No paid services for now. QRZA is self-hosted on the team's own machine with
  Docker Compose, not on AWS. The hosting plan in the architecture doc is
  tentative.
- Object storage is RustFS (S3-compatible), not MinIO. The image version is
  pinned and upgraded deliberately.
- `main` is protected: every change lands through a pull request.

## 2026-12-21: Spec proposals approved by Arslan

Arslan signed off the open-decision sections of all three specs (SAD section 11
items 1 to 12, Database Design section 11, API Specification section 12). These
proposals are settled. Where an entry dated elsewhere in this file says
otherwise, that entry wins; the overrides are noted below.

1. **Roles.** The permission matrix in API Specification section 3.2. Admin can
   do everything except transfer ownership, archive the workspace or change the
   Owner's role. Viewer is read-only and can never reveal a payment account.
2. **Private groups.** Oversight is off by default. Only the Owner turns it on
   (workspace settings). Then Owners and Admins can read, but not change, groups
   they are not in, and every such read is audited.
3. **Leaving with open balances.** Blocked with `member_has_open_balances` until
   balances are zero. Who may write off a remaining balance is set by the
   2026-12-17 ledger rules: a group Owner.
4. **Several payers.** Each debtor's negative net is spread across creditors in
   proportion to each creditor's positive net, rounded by largest remainder
   (also in the 2026-12-17 ledger rules).
5. **Pending settlements.** The recipient can reject one; there is no
   auto-expiry. Who can cancel is set by the 2026-12-17 ledger rules: only the
   person who recorded it.
6. **Account validation.** Pakistani IBAN: 24 characters, `PK`, 2 check digits,
   4-letter bank code, 16 digits, mod-97 check, bank code matching the provider.
   Mobile wallets: the 11-digit number `03XXXXXXXXX`. Other banks: the
   provider's own pattern.
7. **Currency.** A workspace's base currency can change until its first expense,
   then it is locked. A different currency needs a new workspace.
8. **Payment account protection.** Numbers are encrypted in the application
   (AES-256-GCM), with a blind index to catch duplicates and the last 4 digits in
   plain text for masking. Responses are masked; full numbers come only from an
   audited reveal, limited to 10 an hour per caller. As built, the keys come
   from a key ring in configuration (`QRZA_PAYMENT_ACCOUNT_KEYS`, see the README)
   rather than a data key wrapped by a master-key file.
9. **Data retention.** Financial records stay for the life of the workspace.
   Account deletion has a 30-day grace period, then the profile is anonymised
   ("Deleted user") and contact data and payment accounts are erased; debts and
   history stay. Audit events are kept 2 years. Still needs legal review before
   launch.
10. **Missed recurring expenses.** Catch up at most 30 days back, idempotent per
    template and date; after 3 failed tries the occurrence is marked failed and
    the creator gets a `recurring_failed` notice.
11. **Mandatory notifications.** Security and ownership-transfer notices cannot
    be switched off.
12. **Performance.** First load test: 5,000 users, 500 concurrent, 20 expense
    writes per second; p95 of 300 ms for reads and 500 ms for writes. Rate limits
    as in API Specification section 1.5.
13. **Personal workspaces.** Owner only. Others join its groups as external
    participants; member and invitation endpoints answer
    `personal_workspace_restricted`.
14. **Creditor records a payment.** Allowed; it completes at once under either
    settlement policy.
15. **Attachments.** JPEG, PNG and WEBP only, 10 MB per file, 10 per expense,
    3 per settlement.
16. **API host.** `api.qrza.app` is a placeholder until a domain is chosen.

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
- An email invitation is mailed to the invitee (2026-12-25), as a group
  invitation is: our own words and the link, never the workspace's or the
  inviter's name. The inviter still sees the link once, to share another way.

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

## 2026-12-24: Linking Google from the admin web

- `POST /auth/identities` takes an ID token with a server nonce, which only the
  apps can produce. The admin web links with the Authorization Code flow and
  PKCE instead: `POST /auth/identities/{provider}/authorize` answers
  `authorization_url` and the `X-OAuth-Binding` header, and
  `POST /auth/identities/{provider}/finish` takes `{code, state}` with that
  header. It uses the web sign-in's redirect URI.
- A link state is kept apart from sign-in states and names the user who started
  it, as well as the browser. Neither kind works at the other's endpoint.
- Finishing answers 400 `oauth_failed`, not the sign-in routes' 401: the caller
  is signed in, and the admin server takes a 401 there for a lost session.
- Both need a sign-in in the last five minutes, checked before the state is used
  up at finish.
- `GET /auth/identities` lists the caller's linked providers and `has_password`,
  so a client can tell that unlinking would be refused.

## 2026-12-25: Deleting an account

Arslan's answer on #155 (option 1): settle first, then cancel-only access.

- `POST /me/deletion-request` answers 202 `{deletion_at}`, 30 days later. It needs
  a sign-in in the last five minutes, no open balance or pending settlement (409
  `member_has_open_balances`) and no active organization workspace owned (409
  `last_owner`), and ends every session.
- `DELETE /me/deletion-request` is not built: nobody has a bearer token after the
  request. Signing in during the 30 days answers 409 `account_deletion_requested`
  with a 10 minute single-use `cancellation_ticket`, which
  `POST /auth/cancel-deletion {ticket}` redeems for a new session, as reactivation
  does. Afterwards signing in is the generic 401.
- Others see such a person as deactivated (same flag, same `user_deactivated`), and
  cannot tell the two apart. The database also refuses any new debt or settlement
  with them, so nobody is left owing a "Deleted user".
- After the 30 days an hourly job anonymises the account: the name becomes "Deleted
  user"; email, phone, password, linked sign-ins, sessions, devices, payment
  accounts, notifications and preferences are erased, and their address on
  invitations is replaced. An account with an open balance is held back and tried
  again on every pass; nothing is written off automatically.
- Kept: everything in the ledger, memberships, comments and attachments. Audit
  events are not rewritten, so their summaries keep the name as it was at the time,
  as do other people's notifications until they are purged. Backups keep the data
  until they expire. These belong in the legal review item 9 of 2026-12-21 asks for.
- `qrza_janitor` now also deletes from the personal tables above and updates `users`
  and the two invitation tables, through `app.anonymize_account` only.

## 2026-12-25: Notice when a refresh token is reused

- Reuse still ends the whole session family. The person now also gets a mandatory
  `security` notification saying a device was signed out and what to do; it names
  no device or address.

## 2026-12-25: Re-encrypting payment accounts after a key rotation

#202 was deferred on 2026-12-23 until a key is rotated; Recky asked for it now, so
that it is ready before one has to be.

- Run by hand, never by Beat: `qrza.cli reencrypt-payment-accounts` queues the task
  and `qrza.cli payment-keys` shows how many accounts each key still seals.
  Deactivated accounts move too.
- It runs as `qrza_app` through three SECURITY DEFINER functions that answer only with
  no user in context. The database sees ciphertext only; the keys stay in the app.
  `qrza_janitor` may now update the ciphertext and key id of payment accounts.
- It is not an edit by the owner: version, last change and the duplicate check stay.
- An account that does not open is left alone and alerted on; the others still move.

## 2026-12-25: Profile pictures, workspace logos and group images

The specs could not be opened while this was built, so these follow the existing
upload conventions. They are open to change.

- They use the receipts' upload flow with three more purposes: `avatar`,
  `workspace_logo` and `group_image`. A profile picture is uploaded in the person's
  personal workspace, because it belongs to no organization.
- `PUT` and `DELETE` on `/me/avatar`, `{ws}/logo` and `{ws}/groups/{id}/image` set and
  remove one. The person, an Owner or Admin, and a group manager may do so.
- Only one small WEBP (at most 384 pixels) is kept, never the original. Profile and
  group pictures are cut to the centre square; logos stay whole.
- `GET /pictures/{id}` sends the bytes and may be cached, as an id never changes its
  picture. A profile picture is visible to people sharing a workspace or group with its
  owner, a logo to members, a group image to participants (and through oversight).
  Anyone else gets the same 404 as for an id that does not exist.
- A picture nothing uses any more is deleted by the hourly clean-up, at the earliest a
  day after it was uploaded. Deleting an account removes its picture.
- Changing a logo or group image is audited; changing a profile picture is not, as it
  concerns no workspace.

## 2026-12-25: Bank and wallet logos

- The apps carry the logo files themselves, by provider `code`. `logo_key` stays unused.
- Only logos Wikimedia Commons lists as public domain are included (15 of 21, sources in
  `admin/public/providers/SOURCES.md`). The other six show their short name until their
  owners' artwork is cleared.

## 2026-12-25: Guests take a full part in their group

Asked for by Recky. A guest is an external participant: in one group by invitation, no
member of its workspace.

- Groups of a personal workspace can be shared with guests, as item 13 of 2026-12-21
  already said. The workspace itself still takes no members. Because every personal
  workspace is called "Personal", a guest sees "<Owner>'s personal workspace".
- A guest reads the group's balances, debts and payments, records, confirms, rejects
  and cancels payments as a member does, previews a split, reads an expense's history,
  and attaches receipts and payment proof. Leaving still needs a zero balance.
- A guest still cannot edit or reverse an expense, not even one they added, write off a
  debt, or read reports, recurring expenses, the member list or anything else of the
  workspace. `GET /workspaces/{id}` still answers 404 to them.
- A guest sees payment proof only for payments they made or got: it may show bank
  details. The payments themselves are the group's, as they are for members.
- Being a party to an old debt or payment no longer shows it to someone who has left
  the workspace and come back as a guest of another group, nor do their old uploads.
- `GET /me/shared-groups` lists the groups the caller is a guest of, across workspaces,
  with who shared each, its currency and settlement policy, and the caller's own net.
  Both apps show it on their home screen as "Shared with you", and only when there are
  any.

## 2026-12-25: The mobile app's new look, and one home across workspaces

Recky approved the design (Home, Group and Add expense, light and dark).

- `GET /me/home` answers the home screen in one call: what the caller owes and is
  owed, the payments waiting for them to confirm, and every group they are in, as a
  member or a guest, with their own net. `GET /me/activity` pages what happened in
  those groups. Each workspace is read in its own transaction as the caller, so
  row-level security decides what counts, and oversight is never on.
- Totals are per currency and never added together. As in `/balances/me`, they are
  netted per person inside a workspace, never between workspaces.
- The app follows the phone's light or dark setting. Recky picked the Orange colours.
  Each setting has five (background, text, buttons, "owed to you" and "you owe") in
  `mobile/src/ui/theme.ts`, and the app works out every other colour from those.

## 2026-12-25: The admin site's new look

Recky approved the design (light and dark, with the Orange colours of the mobile app).

- Every colour is one CSS variable in `admin/src/app/globals.css`, written once as
  `light-dark(light, dark)`. The site follows the system's setting; the switch in the
  menu keeps another choice in a `qrza-theme` cookie, so the server's first paint is
  already right. The cookie holds only `light` or `dark`.
- No animation library. Movement is CSS and React's `<ViewTransition>`, and stops for
  anyone who asks their system for less of it. Fonts are served by the site itself.
- Questions and confirmations are in-page dialogs (`dialogs` in
  `admin/src/lib/client/dialogs.ts`), never `window.confirm` or `window.prompt`.
- A group's payments, people and settings have pages of their own. Notifications about
  a payment open the payments page.
- Home shows the payments waiting for the user to confirm. Its spending chart is only
  for Owners and Admins, who may read the workspace's report.

## 2026-12-25: City of a signed-in device

`GET /auth/sessions` also answers `city` and `country` (English names, null when
unknown), the "IP city" the API spec asks for and #205 left out.

- The place comes from DB-IP's City Lite database, a free file on our own disk
  that the worker renews each month. No address is sent to a lookup service.
  MaxMind's GeoLite2 was the alternative; it needs an account and a licence key.
- Nothing new is stored. The session already keeps the address of its last
  sign-in or refresh; the city is looked up each time the list is shown and is
  erased with the session. So there is no migration and no new retention rule.
- An address says roughly where the internet provider is, so the screens say
  "Near Lahore, Pakistan" and that it may be off. Neighbourhoods the file names
  ("Karachi (Civil Lines)") are cut to the city. The address itself still is not
  shown.
- DB-IP's licence (CC BY 4.0) asks for a link to db-ip.com where a place is shown.
  Keep it on both screens.
- It is off until `QRZA_IP_CITY_DB` is set; a private address has no city.

## 2026-12-28: Settling up is easier

Recky asked for these after a check of the app against the plan (#279, #280, #281).

- A Viewer records, confirms, rejects and cancels payments on debts they are part of.
  They can be put on an expense, so they can owe or be owed; before, they could neither
  pay nor leave. This overrides the "Viewer is read-only" rows for settlements in the
  approved matrix. A Viewer still adds no expense, uploads nothing (payment proof too)
  and sees nobody's payment account: the apps tell them to ask where to pay.
- One payment can cover several debts between the same two people, owed the same way.
  `POST /settlements/batch` takes up to 50 `{debt_id, amount}` and an Idempotency-Key and
  records all or none. Each debt keeps a settlement of its own, as PRD 9.1 asks. The apps
  ask for one amount and spread it over the oldest bills first, and say which it pays.
  Money owed the other way is never offset: it is recorded separately.
- `POST /settlements/batch/{confirm,reject,cancel}` answers several, all or none. Payments
  recorded together have the same `created_at`; the apps show those as one.
- The other person gets one notification for payments recorded or answered together, with
  the total and `data.count`.
- Someone added to a group by another person is notified and can open it. It uses the
  `invitation` category, which nothing used; the apps call it "Added to a group". Joining
  by accepting an invitation, creating a group or being handed one sends nothing.
- What a guest may do stays as decided on 2026-12-25; #282 asks whether to open it up.

## 2026-12-30: Welcome mail and notice of an unfamiliar sign-in

- A welcome is mailed once an address is verified. A sign-in to an existing account
  (password, Google, reactivating, cancelling a deletion) mails the verified address
  unless it is recognised. Both are plain text with no QRZA link, email only, and
  cannot be turned off.
- Recognised means an earlier session of the same user, used in the last 90 days,
  matches on both the device (same browser and system, whatever the version; an
  agent naming neither must be identical) and the location (same IP address, or same
  known city and country). Live, expired, `logout` and `deactivated` sessions count;
  `password_change`, `logout_all`, `reuse_detected`, `admin` and `device_removed`
  ones do not. Only sessions created before the new one count, so sign-ins made at
  the same time cannot vouch for each other. A session already ended by logging out
  keeps counting after a later password change or logout-all.
- Signing out another device now stores `revoked_reason` `device_removed`, so it is
  not familiar through that session. An older session of the same device that ended
  by logging out still counts.
- Nothing else new is stored: the comparison reads what sessions already keep, and
  cities are looked up when it runs.
- Limits: the same kind of device in the same city is not noticed, and travelling can
  cause an extra notice.

## 2026-12-30: Refused access in the audit log

SAD 5.3 asks for `security.access_denied` events, sampled per user (#286).

- Counted: a 403 `forbidden` or `oversight_disabled` to an active member or guest
  on a workspace route, and a payment account reveal refused because the caller
  does not owe that person (still answered 404). Not counted: 401s, other 404s
  and other answers. Outsiders never write into a workspace's log.
- Stored: the caller, the request id, and `{kind, method, route, code}` with the
  route template. No group, person or account id, query or body, because Owners
  and Admins read the log and an id could reveal a group they cannot open.
- Limits, fixed: one event an hour for the same user, workspace, method, route
  and code, and 20 an hour for one user in one workspace.
- The event is written after the answer. If Redis or the database fails, or the
  process dies first, it is lost and the answer is unchanged.
