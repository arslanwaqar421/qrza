# Key rotation

All keys are environment variables in the root-only `.env` on the host (or the
pgBackRest env file), copied to the password manager. Never put a key in git, a
ticket or chat. After each change, restart what reads it
(`$QRZA_COMPOSE up -d api worker file-worker report-worker beat`) and update the
password-manager copy.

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

Rotate when a key may have leaked, or as planned. The app stays up, and accounts
stay readable throughout.

1. **Add the new key.** Make it with `openssl rand -base64 32` and append it to the
   ring as `,<id>:<key>` under the next id. Keep the old key.
2. **Make it current.** Set `QRZA_PAYMENT_ACCOUNT_KEY_ID` to the new id and restart
   `api`, `worker`, `file-worker`, `report-worker` and `beat` together. New accounts
   now use it. Do not go on until all of them run with the new settings: an API without the new key cannot read the
   accounts step 3 moves.
3. **Move the existing accounts:**
   ```sh
   $QRZA_COMPOSE exec worker python -m qrza.cli reencrypt-payment-accounts
   ```
   This queues the `qrza.reencrypt_payment_accounts` task. If it is interrupted, run
   it again: it carries on from where it stopped, and running it twice does no harm.
4. **Check** until no account is left on the old key:
   ```sh
   $QRZA_COMPOSE exec worker python -m qrza.cli payment-keys
   ```
   ```
   key 1: 0 accounts - old, no longer used: can be removed
   key 2: 1840 accounts - current
   ```
5. **Remove the old key** from `QRZA_PAYMENT_ACCOUNT_KEYS` and restart the same
   services again. Run `payment-keys` once more: it fails if an account still needs a key that
   is not in the ring.
6. **Keep the old key in the password manager** until every database backup from
   before step 4 has expired, off-site copies included. A restored older backup needs
   it: put it back in the ring, then repeat steps 3 to 5.

If the task finds accounts it cannot open, it leaves them as they are, moves the rest,
logs `payment_accounts_reencryption_incomplete` with counts per key id and sends an
alert. `payment-keys` then says `MISSING`: put that key back from the password manager
and run step 3 again. If the key is in the ring and the accounts still do not open,
their data was changed: do not remove the key, and look at the backups.

After a leak, re-encrypting protects the live database only. Whoever holds the old key
can still read any copy of the database made before step 4.

`QRZA_PAYMENT_ACCOUNT_INDEX_KEY` (the duplicate-account check) is never rotated:
changing it lets duplicates through.

## Backup passphrase

pgBackRest (2.58 in the image) cannot change the passphrase of an existing
repository. To rotate it, start a new repository with the new passphrase, take a
full backup into it, and keep the old repository and its passphrase until its
backups are older than 14 days, then delete it. Do this with
`repo2-*` settings in `ops/postgres/pgbackrest.conf` as a planned change; the
off-site drives then hold the new repository after their next copy.
