#!/usr/bin/env bash
# Give the app its own RustFS user (QRZA_S3_ACCESS_KEY / QRZA_S3_SECRET_KEY),
# allowed only what it does with its own bucket (docs/runbooks/deploy.md).
# Run once from the checkout, as root, with rustfs already up; running it again
# sets the same user and policy.
#
#   QRZA_COMPOSE="docker compose -f compose.prod.yml" ops/rustfs/create-app-user.sh [env file]
set -euo pipefail

cd "$(dirname "$0")/../.."
: "${QRZA_COMPOSE:?set QRZA_COMPOSE to the production compose command}"
read -r -a compose <<<"$QRZA_COMPOSE"
env_file=${1:-.env}

value() {
  local found
  found=$(sed -n "s/^$1=//p" "$env_file" | tail -n 1)
  if [ -z "$found" ]; then
    echo "$1 is not set in $env_file" >&2
    exit 1
  fi
  printf '%s' "$found"
}

# Assigned first, so that a missing value stops the script here.
root_key=$(value RUSTFS_ACCESS_KEY)
root_secret=$(value RUSTFS_SECRET_KEY)
app_key=$(value QRZA_S3_ACCESS_KEY)
app_secret=$(value QRZA_S3_SECRET_KEY)
bucket=$(value QRZA_S3_BUCKET)

rustfs=$("${compose[@]}" ps -q rustfs)
if [ -z "$rustfs" ]; then
  echo "rustfs is not running: $QRZA_COMPOSE up -d --wait rustfs" >&2
  exit 1
fi

# rc (RustFS's client) joins the rustfs container's network. The keys reach it
# through the environment, not the command line.
ROOT_KEY=$root_key ROOT_SECRET=$root_secret APP_KEY=$app_key APP_SECRET=$app_secret \
  BUCKET=$bucket docker run --rm --network "container:$rustfs" \
  -e ROOT_KEY -e ROOT_SECRET -e APP_KEY -e APP_SECRET -e BUCKET \
  --entrypoint sh rustfs/rc:v0.1.37 -euc '
    rc alias set local http://127.0.0.1:9000 "$ROOT_KEY" "$ROOT_SECRET" >/dev/null
    cat >/tmp/policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "s3:CreateBucket",
        "s3:ListBucket",
        "s3:GetBucketLocation",
        "s3:PutBucketLifecycle"
      ],
      "Resource": ["arn:aws:s3:::$BUCKET"]
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": ["arn:aws:s3:::$BUCKET/*"]
    }
  ]
}
EOF
    rc admin policy create local qrza-app /tmp/policy.json
    rc admin user add local "$APP_KEY" "$APP_SECRET"
    rc admin policy attach local qrza-app --user "$APP_KEY"
  '
echo "the app's RustFS user is ready, limited to bucket $bucket"
