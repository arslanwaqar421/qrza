"""Operational commands: ``python -m qrza.cli <command>``.

bootstrap-db        create the database roles, schemas and extensions (superuser URL).
bootstrap-storage   create the RustFS bucket if it does not exist yet.
"""

import argparse
import asyncio
import sys

from qrza.core.config import get_settings
from qrza.core.db_bootstrap import bootstrap_database
from qrza.core.storage import StorageSetupError, ensure_bucket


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qrza")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("bootstrap-db", help="Create database roles, schemas and extensions")
    commands.add_parser("bootstrap-storage", help="Create the object storage bucket if missing")
    args = parser.parse_args(argv)

    if args.command == "bootstrap-db":
        return _bootstrap_db()
    if args.command == "bootstrap-storage":
        return _bootstrap_storage()
    return 1  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
