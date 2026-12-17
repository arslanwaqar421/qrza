"""Operational commands: ``python -m qrza.cli <command>``.

bootstrap-storage   create the RustFS bucket if it does not exist yet.
"""

import argparse
import sys

from qrza.core.config import get_settings
from qrza.core.storage import ensure_bucket


def _bootstrap_storage() -> int:
    settings = get_settings()
    created = ensure_bucket(settings)
    state = "created" if created else "already exists"
    print(f"bucket {settings.s3_bucket}: {state}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qrza")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("bootstrap-storage", help="Create the object storage bucket if missing")
    args = parser.parse_args(argv)

    if args.command == "bootstrap-storage":
        return _bootstrap_storage()
    return 1  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
