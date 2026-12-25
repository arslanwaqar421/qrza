"""Finding the city of an address, and keeping the database file up to date."""

import gzip
import io
import os
import time
import urllib.error
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import IO

import pytest
from structlog.testing import capture_logs

from qrza import cli, worker
from qrza.core import ip_location
from qrza.core.config import Settings
from qrza.core.ip_location import IpCities, IpCityUpdateError, Place, update_ip_cities
from tests.mmdb import place, write_mmdb

LAHORE = Place("Lahore", "Pakistan")
DECEMBER = datetime(2026, 12, 25, 13, tzinfo=UTC)
JANUARY = datetime(2027, 1, 1, 0, 30, tzinfo=UTC)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "ip-city.mmdb"


@pytest.fixture
def database(path: Path) -> Path:
    write_mmdb(
        path,
        {
            "39.32.0.0/16": place("Lahore", "Pakistan"),
            "39.33.0.0/16": place("Karachi (Civil Lines)", "Pakistan"),
            "39.34.0.0/16": place(None, "Pakistan"),
            "39.35.0.0/16": place("", "Pakistan"),
            "39.36.0.0/16": {"city": "not a map"},
            "10.0.0.0/8": place("Nowhere", "Nowhere"),
            "2400:adc5::/32": place("Multan", "Pakistan"),
        },
    )
    return path


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("39.32.1.2", LAHORE),
        ("::ffff:39.32.1.2", LAHORE),
        ("39.33.1.2", Place("Karachi", "Pakistan")),
        ("39.34.1.2", Place(None, "Pakistan")),
        ("39.35.1.2", Place(None, "Pakistan")),
        ("39.36.1.2", Place()),
        ("2400:adc5::1", Place("Multan", "Pakistan")),
        ("8.8.8.8", Place()),  # not in the file
        ("10.1.2.3", Place()),  # private, whatever the file says
        ("127.0.0.1", Place()),
        ("not an address", Place()),
        ("", Place()),
        (None, Place()),
    ],
)
def test_locate(database: Path, address: str | None, expected: Place) -> None:
    assert IpCities(database).locate(address) == expected


def test_without_a_setting_or_a_file_places_are_unknown(path: Path) -> None:
    assert IpCities(None).locate("39.32.1.2") == Place()
    assert IpCities(path).locate("39.32.1.2") == Place()


def test_a_new_file_is_used_without_a_restart(path: Path) -> None:
    cities = IpCities(path)
    assert cities.locate("39.32.1.2") == Place()
    write_mmdb(path, {"39.32.0.0/16": place("Lahore", "Pakistan")})
    assert cities.locate("39.32.1.2") == LAHORE
    newer = path.with_suffix(".new")
    write_mmdb(newer, {"39.32.0.0/16": place("Multan", "Pakistan")})
    newer.replace(path)
    assert cities.locate("39.32.1.2") == Place("Multan", "Pakistan")
    path.unlink()
    assert cities.locate("39.32.1.2") == Place()


def test_a_damaged_file_is_reported_once_and_without_the_address(path: Path) -> None:
    path.write_bytes(b"not a database")
    cities = IpCities(path)
    with capture_logs() as logs:
        assert cities.locate("39.32.1.2") == Place()
        assert cities.locate("39.32.1.2") == Place()
    assert [entry["event"] for entry in logs] == ["ip_city_db_unreadable"]
    assert "39.32" not in str(logs)


class Releases:
    """Stands in for DB-IP: a gzipped database per month, 404 for the others."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.error: Exception | None = None
        self.asked: list[str] = []

    def release(self, month: str, city: str, database_type: str = "DBIP-City-Lite") -> None:
        made = self.scratch / "made.mmdb"
        write_mmdb(made, {"39.32.0.0/16": place(city, "Pakistan")}, database_type)
        self.files[month] = gzip.compress(made.read_bytes())

    scratch: Path

    def open(self, url: str) -> IO[bytes]:
        assert url.startswith("https://download.db-ip.com/free/dbip-city-lite-")
        month = url.removesuffix(".mmdb.gz")[-7:]
        self.asked.append(month)
        if self.error:
            raise self.error
        if month not in self.files:
            raise urllib.error.HTTPError(url, 404, "Not Found", Message(), None)
        return io.BytesIO(self.files[month])


@pytest.fixture
def releases(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Releases:
    fake = Releases()
    fake.scratch = tmp_path_factory.mktemp("releases")
    monkeypatch.setattr(ip_location, "_open", fake.open)
    return fake


def city(path: Path) -> str | None:
    return IpCities(path).locate("39.32.1.2").city


def test_update_downloads_once_a_month(path: Path, releases: Releases) -> None:
    releases.release("2026-12", "Lahore")
    assert update_ip_cities(path, DECEMBER) is True
    assert city(path) == "Lahore"
    assert update_ip_cities(path, DECEMBER) is False
    assert releases.asked == ["2026-12"]

    # January's is not out yet: December's stays, and each pass looks again.
    assert update_ip_cities(path, JANUARY) is False
    assert city(path) == "Lahore"
    releases.release("2027-01", "Multan")
    assert update_ip_cities(path, JANUARY) is True
    assert city(path) == "Multan"
    assert releases.asked == ["2026-12", "2027-01", "2027-01"]
    assert os.listdir(path.parent) == [path.name]


def test_the_first_download_takes_last_months_when_this_months_is_not_out(
    tmp_path: Path, releases: Releases
) -> None:
    path = tmp_path / "new" / "folder" / "ip-city.mmdb"
    releases.release("2026-12", "Lahore")
    assert update_ip_cities(path, JANUARY) is True
    assert city(path) == "Lahore"
    # It still counts as December's, so January's replaces it once it is out.
    releases.release("2027-01", "Multan")
    assert update_ip_cities(path, JANUARY) is True
    assert city(path) == "Multan"


def _http_500() -> Exception:
    return urllib.error.HTTPError("https://x", 500, "Oops", Message(), None)


@pytest.mark.parametrize("problem", ["http", "network", "truncated", "not gzip", "other database"])
def test_a_failed_update_keeps_the_file_in_use(
    path: Path, releases: Releases, problem: str
) -> None:
    releases.release("2026-12", "Lahore")
    update_ip_cities(path, DECEMBER)
    releases.release("2027-01", "Multan", "DBIP-ASN-Lite")
    if problem == "http":
        releases.error = _http_500()
    elif problem == "network":
        releases.error = TimeoutError()
    elif problem == "truncated":
        releases.files["2027-01"] = releases.files["2027-01"][:-20]
    elif problem == "not gzip":
        releases.files["2027-01"] = b"<html>"
    with pytest.raises(IpCityUpdateError):
        update_ip_cities(path, JANUARY)
    assert city(path) == "Lahore"
    assert os.listdir(path.parent) == [path.name]


def test_an_endless_download_is_cut_off(
    path: Path, releases: Releases, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ip_location, "MAX_DATABASE_BYTES", 100)
    releases.release("2026-12", "Lahore")
    with pytest.raises(IpCityUpdateError, match="too large"):
        update_ip_cities(path, DECEMBER)
    assert os.listdir(path.parent) == []


def test_parts_of_a_killed_download_are_removed(path: Path, releases: Releases) -> None:
    old, live = (path.with_name(f"{path.name}.{name}.part") for name in ("old", "live"))
    for part in (old, live):
        part.write_bytes(b"half")
    day_ago = time.time() - 86400
    os.utime(old, (day_ago, day_ago))
    releases.release("2026-12", "Lahore")
    update_ip_cities(path, DECEMBER)
    assert not old.exists()
    assert live.exists()  # another process may still be writing it


def test_beat_checks_for_a_release_hourly_on_the_scheduled_queue() -> None:
    entry = worker.celery_app.conf.beat_schedule["ip-cities"]
    assert entry["task"] == "qrza.update_ip_cities"
    assert entry["schedule"] == 3600
    assert entry["options"] == {"queue": "scheduled", "expires": 3600}
    assert worker.celery_app.conf.task_routes["qrza.update_ip_cities"] == {"queue": "scheduled"}
    assert "qrza.update_ip_cities" in worker.celery_app.tasks


def _configure(monkeypatch: pytest.MonkeyPatch, path: Path | None) -> None:
    changed = worker.settings.model_copy(update={"ip_city_db": path})
    monkeypatch.setattr(worker, "settings", changed)
    monkeypatch.setattr(cli, "get_settings", lambda: changed)


def test_the_task_updates_and_survives_a_failure(
    path: Path, releases: Releases, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch, None)
    worker.update_ip_city_database()
    assert releases.asked == []  # off: nothing is downloaded

    _configure(monkeypatch, path)
    releases.error = TimeoutError()
    with capture_logs() as logs:
        worker.update_ip_city_database()
        releases.error = None
        releases.release(f"{datetime.now(UTC):%Y-%m}", "Lahore")
        worker.update_ip_city_database()
    assert [entry["event"] for entry in logs] == ["ip_city_db_update_failed", "ip_city_db_updated"]
    assert city(path) == "Lahore"


def test_the_command(
    path: Path,
    releases: Releases,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _configure(monkeypatch, None)
    assert cli.main(["update-ip-cities"]) == 1
    assert "QRZA_IP_CITY_DB" in capsys.readouterr().err

    _configure(monkeypatch, path)
    releases.error = _http_500()
    assert cli.main(["update-ip-cities"]) == 1
    assert "HTTP 500" in capsys.readouterr().err
    releases.error = None
    releases.release(f"{datetime.now(UTC):%Y-%m}", "Lahore")
    assert cli.main(["update-ip-cities"]) == 0
    assert cli.main(["update-ip-cities"]) == 0
    assert "already up to date" in capsys.readouterr().out


def test_a_blank_setting_is_off(settings: Settings) -> None:
    assert settings.ip_city_db is None
    assert Settings(environment=settings.environment, ip_city_db="  ").ip_city_db is None  # type: ignore[arg-type]
