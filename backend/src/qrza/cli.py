"""Operational commands: ``python -m qrza.cli <command>``.

bootstrap-db        create the database roles, schemas and extensions (superuser URL).
bootstrap-storage   create the RustFS bucket if it does not exist yet.
update-ip-cities    download the month's IP-to-city database to QRZA_IP_CITY_DB.
payment-keys        show which payment account keys are still in use; fails if one is missing.
reencrypt-payment-accounts
                    queue moving every payment account to the current key, after a rotation.
"""

import argparse
import asyncio
import sys

from qrza.core.config import get_settings
from qrza.core.db import create_engine, create_session_factory
from qrza.core.db_bootstrap import bootstrap_database
from qrza.core.ip_location import IpCityUpdateError, update_ip_cities
from qrza.core.storage import StorageSetupError, ensure_bucket
from qrza.modules.payment_accounts.public import REENCRYPT_QUEUE, REENCRYPT_TASK, key_usage


def _bootstrap_db() -> int:
    result = asyncio.run(bootstrap_database(get_settings()))
    print(f"database {result.database}: roles ready ({', '.join(result.roles)})")
    return 0


def _bootstrap_storage() -> int:
    settings = get_settings()
    try:
        created = ensure_bucket(settings)
    except StorageSetupError as error:
        print(f"bucket {settings.s3_bucket}: {error}", file=sys.stderr)
        return 1
    state = "created" if created else "already exists"
    print(f"bucket {settings.s3_bucket}: {state}")
    return 0


def _update_ip_cities() -> int:
    path = get_settings().ip_city_db
    if path is None:
        print("set QRZA_IP_CITY_DB to the file to keep the database in", file=sys.stderr)
        return 1
    try:
        updated = update_ip_cities(path)
    except IpCityUpdateError as error:
        print(f"{path}: not updated: {error}", file=sys.stderr)
        return 1
    print(f"{path}: {'updated' if updated else 'already up to date'}")
    return 0


async def _key_usage() -> dict[int, int]:
    engine = create_engine(get_settings())
    try:
        return await key_usage(create_session_factory(engine))
    finally:
        await engine.dispose()


def _payment_ring() -> tuple[set[int], int]:
    settings = get_settings()
    return set(settings.payment_account_key_ring), settings.payment_account_current_key_id


def _payment_keys() -> int:
    ring, current = _payment_ring()
    usage = asyncio.run(_key_usage())
    for key_id in sorted(ring | set(usage)):
        accounts = usage.get(key_id, 0)
        if key_id not in ring:
            state = "MISSING from QRZA_PAYMENT_ACCOUNT_KEYS: put it back"
        elif key_id == current:
            state = "current"
        elif accounts:
            state = "old, still needed: run reencrypt-payment-accounts"
        else:
            state = "old, no longer used: can be removed"
        print(f"key {key_id}: {accounts} account{'' if accounts == 1 else 's'} - {state}")
    return 0 if set(usage) <= ring else 1


def _reencrypt_payment_accounts() -> int:
    from qrza.worker import celery_app  # noqa: PLC0415 - only this command needs the broker

    celery_app.send_task(REENCRYPT_TASK, queue=REENCRYPT_QUEUE)
    print("queued: the worker is re-encrypting; run payment-keys to see what is left")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qrza")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("bootstrap-db", help="Create database roles, schemas and extensions")
    commands.add_parser("bootstrap-storage", help="Create the object storage bucket if missing")
    commands.add_parser("update-ip-cities", help="Download the IP-to-city database")
    commands.add_parser("payment-keys", help="Show which payment account keys are still in use")
    commands.add_parser(
        "reencrypt-payment-accounts", help="Move every payment account to the current key"
    )
    args = parser.parse_args(argv)

    if args.command == "bootstrap-db":
        return _bootstrap_db()
    if args.command == "bootstrap-storage":
        return _bootstrap_storage()
    if args.command == "update-ip-cities":
        return _update_ip_cities()
    if args.command == "payment-keys":
        return _payment_keys()
    if args.command == "reencrypt-payment-accounts":
        return _reencrypt_payment_accounts()
    return 1  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
