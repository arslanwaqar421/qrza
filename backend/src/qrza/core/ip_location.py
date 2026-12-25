"""Roughly where an IP address is, from a database file on our own disk.

People see the city next to each of their signed-in devices, so a sign-in they
do not recognise stands out. No address is ever sent anywhere to find it: the
API reads DB-IP's free City Lite database (CC BY 4.0, a new release each month;
the screens that show a place credit DB-IP) from ``QRZA_IP_CITY_DB``. Nothing
found is stored or logged; a place is looked up again whenever it is shown.

``update_ip_cities`` downloads the current month's release, from the worker
(run by Beat, hourly; it does nothing once the file is up to date) or with
``python -m qrza.cli update-ip-cities``. The new file replaces the old one in one
step and the API picks it up on its next lookup, without a restart. While the
setting is unset or the file is missing or damaged, places are simply unknown.

The file's modification time is set to the first day of the month it was
released for, which is how the next run knows whether it is current.
"""

import gzip
import http.client
import ipaddress
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO

import maxminddb

from qrza.core.logging import get_logger

IP_CITIES_TASK = "qrza.update_ip_cities"
IP_CITIES_QUEUE = "scheduled"
IP_CITIES_EVERY_SECONDS = 3600
# The worker process is ended if a download hangs on for longer than this.
IP_CITIES_TIME_LIMIT = 900

DOWNLOAD_URL = "https://download.db-ip.com/free/dbip-city-lite-{month:%Y-%m}.mmdb.gz"
DOWNLOAD_TIMEOUT_SECONDS = 30.0
# About 125 MB unpacked in 2026; far more than that is not the database.
MAX_DATABASE_BYTES = 1024 * 1024 * 1024
_CHUNK_BYTES = 1024 * 1024
_PART_SUFFIX = ".part"
_NOT_FOUND = 404

# "Karachi (Civil Lines)": a neighbourhood is more than an address can tell.
_NEIGHBOURHOOD = re.compile(r"\s*\(.*\)\s*$")

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Place:
    """English names, each None when unknown."""

    city: str | None = None
    country: str | None = None


UNKNOWN = Place()


def _name(record: object, key: str) -> str | None:
    """``record[key]["names"]["en"]``, whatever shape the file turns out to have."""
    for step in (key, "names", "en"):
        record = record.get(step) if isinstance(record, dict) else None
    return record.strip() or None if isinstance(record, str) else None


class IpCities:
    """Looks places up in the database file, reopening it when it is replaced."""

    def __init__(self, path: Path | None) -> None:
        self._path = path
        self._version: tuple[int, int] | None = None
        self._reader: maxminddb.Reader | None = None

    def _current(self) -> maxminddb.Reader | None:
        if self._path is None:
            return None
        try:
            stat = self._path.stat()
        except OSError:
            self._version = self._reader = None
            return None
        version = (stat.st_ino, stat.st_mtime_ns)
        if version != self._version:
            # Remembered even when it cannot be opened, so a damaged file is
            # reported once, not on every lookup.
            self._version = version
            self._reader = None
            try:
                self._reader = maxminddb.open_database(self._path)
            except (OSError, ValueError, maxminddb.InvalidDatabaseError) as error:
                log.warning("ip_city_db_unreadable", error=type(error).__name__)
        return self._reader

    def locate(self, address: str | None) -> Place:
        """The place of a public address; unknown for a private or missing one."""
        if not address:
            return UNKNOWN
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return UNKNOWN
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        reader = self._current() if ip.is_global else None
        if reader is None:
            return UNKNOWN
        try:
            record = reader.get(ip)
        except (ValueError, maxminddb.InvalidDatabaseError) as error:
            log.warning("ip_city_lookup_failed", error=type(error).__name__)
            return UNKNOWN
        city = _name(record, "city")
        return Place(
            city=(_NEIGHBOURHOOD.sub("", city) or None) if city else None,
            country=_name(record, "country"),
        )


class IpCityUpdateError(RuntimeError):
    """The database could not be updated; the file in use, if any, is untouched."""


class _NotReleasedError(IpCityUpdateError):
    """DB-IP has no file for that month (yet)."""


def _open(url: str) -> IO[bytes]:
    # Python's own User-Agent is refused by some CDNs.
    request = urllib.request.Request(url, headers={"User-Agent": "ip-city-update/1.0"})  # noqa: S310
    response: IO[bytes] = urllib.request.urlopen(  # noqa: S310 - a fixed https URL
        request, timeout=DOWNLOAD_TIMEOUT_SECONDS
    )
    return response


def _download(month: datetime, target: IO[bytes]) -> None:
    try:
        with (
            _open(DOWNLOAD_URL.format(month=month)) as response,
            gzip.GzipFile(fileobj=response) as unpacked,
        ):
            size = 0
            while chunk := unpacked.read(_CHUNK_BYTES):
                size += len(chunk)
                if size > MAX_DATABASE_BYTES:
                    raise IpCityUpdateError("the download is too large")
                target.write(chunk)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == _NOT_FOUND:
            raise _NotReleasedError(f"no release for {month:%Y-%m}") from None
        raise IpCityUpdateError(f"HTTP {error.code}") from None
    except (OSError, EOFError, zlib.error, http.client.HTTPException) as error:
        raise IpCityUpdateError(type(error).__name__) from None


def _check(path: Path) -> None:
    try:
        with maxminddb.open_database(path) as reader:
            if "City" in reader.metadata().database_type:
                return
    except (OSError, ValueError, maxminddb.InvalidDatabaseError) as error:
        raise IpCityUpdateError(type(error).__name__) from None
    raise IpCityUpdateError("the download is not a city database")


def _remove_leftovers(path: Path) -> None:
    """Parts left by a process that was killed mid-download (never a live one)."""
    for part in path.parent.glob(f"{path.name}.*{_PART_SUFFIX}"):
        if part.stat().st_mtime < time.time() - 2 * IP_CITIES_TIME_LIMIT:
            part.unlink(missing_ok=True)


def _install(path: Path, month: datetime) -> None:
    handle, name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=_PART_SUFFIX, dir=path.parent)
    part = Path(name)
    try:
        with os.fdopen(handle, "wb") as target:
            _download(month, target)
        _check(part)
        part.chmod(0o644)
        os.utime(part, (month.timestamp(), month.timestamp()))
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def update_ip_cities(path: Path, now: datetime | None = None) -> bool:
    """Bring the file up to this month's release; False when there was nothing to
    do. On the first days of a month the release may not be out: last month's
    file stays in use then, or is fetched if there is none at all."""
    month = (now or datetime.now(UTC)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        exists = path.exists()
        if exists and path.stat().st_mtime >= month.timestamp():
            return False
        _remove_leftovers(path)
        try:
            _install(path, month)
        except _NotReleasedError:
            if exists:
                return False
            _install(path, (month - timedelta(days=1)).replace(day=1))
    except OSError as error:
        raise IpCityUpdateError(type(error).__name__) from None
    return True
