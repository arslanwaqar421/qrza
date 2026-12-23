# Key rotation

All keys are environment variables in the root-only `.env` on the host (or the
pgBackRest env file), copied to the password manager. Never put a key in git, a
ticket or chat. After each change, restart what reads it
(`$QRZA_COMPOSE up -d api worker beat`) and update the password-manager copy.

## JWT signing keys (every 90 days, SAD 9)

Access tokens are ES256 (P-256) and live 15 minutes.

1. Make a new pair:
   ```sh
   openssl ecparam -name prime256v1 -genkey -noout | openssl pkcs8 -topk8 -nocrypt -out new-private.pem
   openssl ec -in new-private.pem -pubout -out new-public.pem
   ```
2. In `.env`: move the current public key to `QRZA_JWT_PREVIOUS_PUBLIC_KEY`, set
   `QRZA_JWT_PREVIOUS_PUBLIC_KEY_EXPIRES_AT` to about 20 minutes from now (at least
   the 15-minute token lifetime; production refuses more than an hour ahead), and
   put the new pair in `QRZA_JWT_PRIVATE_KEY` and `QRZA_JWT_PUBLIC_KEY`.
3. Restart the API. Tokens signed with the old key keep working until they expire;
   refresh tokens are not affected.
4. After the expiry time, remove both `QRZA_JWT_PREVIOUS_*` settings and restart
   again. Shred the PEM files.

If the private key leaked, skip the overlap (leave `QRZA_JWT_PREVIOUS_*` unset):
every access token stops working at once and clients refresh.

## Payment-account encryption keys

`QRZA_PAYMENT_ACCOUNT_KEYS` is a ring `id:base64,id:base64`; each stored account
number records the id of the key that sealed it.

1. Add a new key with the next id: `openssl rand -base64 32`, appended as
   `,<id>:<key>`.
2. Set `QRZA_PAYMENT_ACCOUNT_KEY_ID` to the new id and restart. New and changed
   accounts are sealed with it; older rows still open with their own key.
3. Keep every old key in the ring. There is no re-encryption job yet (SAD 9.2,
   follow-up), so removing a key makes the rows it sealed unreadable.

`QRZA_PAYMENT_ACCOUNT_INDEX_KEY` (the duplicate-account check) is never rotated:
changing it lets duplicates through.

## Backup passphrase

pgBackRest (2.58 in the image) cannot change the passphrase of an existing
repository. To rotate it, start a new repository with the new passphrase, take a
full backup into it, and keep the old repository and its passphrase until its
backups are older than 14 days, then delete it. Do this with
`repo2-*` settings in `ops/postgres/pgbackrest.conf` as a planned change; the
off-site drives then hold the new repository after their next copy.
