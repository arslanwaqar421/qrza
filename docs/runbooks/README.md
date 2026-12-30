# Runbooks

Recovery procedures for the self-hosted production machine (SAD 10.2).

| Runbook | When |
|---|---|
| [Deploy](deploy.md) | Setting up the machine, first start, updating to a release, rolling back |
| [Backups](backups.md) | Setting up backups, the weekly off-site copy, the monthly restore drill |
| [Host failure](host-failure.md) | The machine or its main disk is gone: restore on a spare machine |
| [Point-in-time restore](point-in-time-restore.md) | Bad data was written: put the database back to a moment before it |
| [Redis loss](redis-loss.md) | Redis lost its data or will not start |
| [Stuck queues](stuck-queues.md) | Background work (mail, push, file checks, exports, recurring expenses) is not moving |
| [Key rotation](key-rotation.md) | Rotating JWT signing keys, payment-account keys or the backup passphrase |

Targets while self-hosted (SAD 10.2): RPO 5 minutes (WAL archiving with
`archive_timeout=300`), RTO a few hours on a spare machine, no availability target.

Conventions in these runbooks:

- `QRZA_COMPOSE` is the production compose command, including the backup overlay:
  `docker compose -f compose.prod.yml -f ops/compose.backup.yml`, run from the checkout.
- Secrets live only in root-only env files on the host and in the team's password
  manager: the app's `.env` (database passwords, `QRZA_JWT_*`,
  `QRZA_PAYMENT_ACCOUNT_KEYS`, `QRZA_PAYMENT_ACCOUNT_INDEX_KEY`, SMTP, OAuth), the
  pgBackRest env file (`PGBACKREST_REPO1_CIPHER_PASS`) and the bucket backup env file
  (the RustFS key and the rclone crypt password and salt). They are never in git and
  never in the database backups. `docker compose config` prints env-file values, so
  never paste its output anywhere. Losing them loses the backups (passphrase) or the
  stored account numbers (payment keys), so the password-manager copy is part of the
  backup.
