# Deploy

Set up the production machine, start QRZA on it, update it and roll it back.
The stack is `compose.prod.yml` with the backup overlay
`ops/compose.backup.yml` (SAD 8.1 to 8.3). Only Caddy listens on the host, on 80
and 443, and serves three names: the API, the admin dashboard and the files host
(presigned uploads and downloads).

## Prepare the host

- Ubuntu Server LTS, 4 cores, 8 GB RAM, an SSD, and a second disk for backups.
  Encrypt the disk that will hold the data (choose it at installation): it holds
  the bucket (SAD 7.3).
- SSH with keys only: add your key, then in `/etc/ssh/sshd_config` set
  `PasswordAuthentication no`, `KbdInteractiveAuthentication no` and
  `PermitRootLogin no`, and `systemctl restart ssh`. Keep the first session open
  until a second one works.
- Firewall, with your local network in place of the example:
  ```sh
  ufw default deny incoming
  ufw allow from 192.168.1.0/24 to any port 22 proto tcp
  ufw allow 80/tcp
  ufw allow 443/tcp
  ufw enable
  ```
  Docker opens published ports past `ufw`; in this stack that is Caddy's 80 and
  443 only. Never add `ports:` to another service.
- `apt install fail2ban unattended-upgrades`; fail2ban watches SSH by default.
- Docker Engine with the compose plugin, from Docker's apt repository, and `git`.
- The second disk, mounted and owned as in [Backups](backups.md) step 1.
- The checkout: clone the repository to `/srv/qrza` and check out the commit to
  deploy. It uses SHA-256 object IDs, so `git` must be 2.42 or newer.

## Names and ports

1. Make three names that point at your public address. With
   [DuckDNS](https://www.duckdns.org) (free), add for example `qrza-api`,
   `qrza-admin` and `qrza-files`, and keep them updated with DuckDNS's cron
   script (its token is a secret: root-only file). Any domain you own works too:
   three A (and AAAA) records.
2. On the router, forward TCP 80 and 443 to the machine, and give the machine a
   fixed address on your network.

If your provider blocks incoming ports or uses carrier-grade NAT, Tailscale
Funnel can give one public HTTPS name. This setup needs three names, so that is
not built: it would mean changing the Caddyfile and the URLs. Plain Tailscale is
enough for private testing.

## Secrets

```sh
cd /srv/qrza
install -m 0600 -o root -g root ops/env.production.example .env
```

Fill in `.env` with an editor, following the comment on each value; set the three
names and `QRZA_RELEASE` (`git rev-parse --short=12 HEAD`). Then make the two
backup env files ([Backups](backups.md) steps 2 and 3; the bucket copy's key can
be the app's `QRZA_S3_ACCESS_KEY`). Copy all three files into the password
manager. Do not `source` them or export their values: a shell variable overrides
`.env`.

Run the commands below as root, from `/srv/qrza`, with:

```sh
export QRZA_COMPOSE="docker compose -f compose.prod.yml -f ops/compose.backup.yml"
export QRZA_BACKUP_DIR=/srv/qrza-backup
export QRZA_PGBACKREST_ENV=/etc/qrza/pgbackrest.env
export QRZA_BUCKET_BACKUP_ENV=/etc/qrza/bucket-backup.env
```

`$QRZA_COMPOSE config --quiet` names any required value still missing.

## RustFS key

The app never uses RustFS's root account. `ops/rustfs/create-app-user.sh` creates
the user in `QRZA_S3_ACCESS_KEY` with a policy that covers its bucket only; it
needs `rustfs` running (next section). To replace the key, put a new pair in
`.env`, run the script again, `$QRZA_COMPOSE up -d`, update the bucket backup env
file, then remove the old user.

## First start

```sh
$QRZA_COMPOSE build
$QRZA_COMPOSE up -d --wait rustfs
ops/rustfs/create-app-user.sh
$QRZA_COMPOSE up -d
```

`migrate` creates the database roles, the tables and the bucket, and the API and
workers start once it has succeeded (`$QRZA_COMPOSE logs migrate` if not). The
first start of `clamav` downloads its signatures and takes several minutes;
`file-worker` waits for it.

Then finish the backups ([Backups](backups.md) steps 5 to 8), and check:

- `curl https://<api name>/health` answers `{"status":"ok"}`, and
  `/health/ready` answers 404.
- Sign in on `https://<admin name>`. Make the first account in the mobile app,
  built with `EXPO_PUBLIC_QRZA_API_URL=https://<api name>`.
- Add a receipt to an expense and open it again (the files host, both ways).
- `$QRZA_COMPOSE ps`: everything is healthy (`beat` has no health check).

A certificate that does not arrive (`$QRZA_COMPOSE logs caddy`) usually means a
name does not point here or port 80 or 443 is not forwarded.

## Update to a new release

```sh
ops/backup/pgbackrest.sh backup --type=full
git fetch && git checkout <commit>
git rev-parse --short=12 HEAD     # the new QRZA_RELEASE
```

Note the old `QRZA_RELEASE`, set the new one in `.env`, remove
`QRZA_SKIP_MIGRATIONS` if it is there, add any new value from
`ops/env.production.example`, then:

```sh
$QRZA_COMPOSE build
$QRZA_COMPOSE up -d
$QRZA_COMPOSE up -d --force-recreate caddy   # reads a changed Caddyfile
$QRZA_COMPOSE ps
```

Migrations run before the new API and workers start. Keep the previous release's
images (no `docker image prune -a`): they are the way back.

## Roll back to the previous image

Migrations are expand-then-contract, so the previous release runs on the newer
schema. This goes back one release, not further.

1. In `.env`, set `QRZA_RELEASE` to the previous value and `QRZA_SKIP_MIGRATIONS=1`
   (the old image does not know the newer revisions, so `migrate` would fail).
2. ```sh
   $QRZA_COMPOSE up -d --no-build
   $QRZA_COMPOSE ps
   ```

Leave the checkout where it is, unless the fault is in `compose.prod.yml` or the
Caddyfile: then check out the previous commit, keep `QRZA_SKIP_MIGRATIONS=1`, run
step 2 and then `$QRZA_COMPOSE up -d --force-recreate caddy`. Bad data written by the faulty release is another matter:
[Point-in-time restore](point-in-time-restore.md).

## Changing a setting

Edit `.env`, then `$QRZA_COMPOSE up -d`: services whose values changed are
recreated. After editing the Caddyfile,
`$QRZA_COMPOSE up -d --force-recreate caddy`.

## Staging

The same files under another project name with its own env file, for example
`docker compose -p qrza-staging --env-file staging.env -f compose.prod.yml`, with
its own names and secrets, `QRZA_ENVIRONMENT=staging` and synthetic data only.
It cannot share ports 80 and 443 with production, so set `QRZA_HTTP_PORT`,
`QRZA_HTTPS_PORT`, the subnet and the two addresses (see the example file).
Let's Encrypt only checks on 80 and 443, so it also needs
`QRZA_CADDY_GLOBAL_OPTION=local_certs`, and devices and the admin container must
then trust Caddy's own CA; without that, uploads through the admin fail.
