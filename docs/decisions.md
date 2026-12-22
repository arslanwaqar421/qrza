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
