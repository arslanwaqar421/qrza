"""Report export files (CSV and the minimal PDF writer) and the worker's export task,
without a database or network."""

import codecs
import csv
import io
import re
import uuid
from datetime import date
from typing import Any

import pytest
from celery.exceptions import Retry, SoftTimeLimitExceeded
from sqlalchemy.exc import IntegrityError, OperationalError

from qrza import worker
from qrza.core.storage import StorageError
from qrza.modules.reporting.domain.exports import (
    Table,
    download_name,
    report_tables,
    safe_cell,
    to_csv,
    to_pdf,
)
from qrza.modules.reporting.domain.pdf import LINES_PER_PAGE, text_pdf
from qrza.modules.reporting.domain.reports import (
    Breakdown,
    Category,
    GroupReport,
    PaidShare,
    Period,
    Person,
    Spent,
)
from qrza.modules.reporting.public import CeleryExportQueue, ExportJob
from qrza.worker import celery_app

PERIOD = Period(date(2026, 1, 1), date(2026, 12, 18))
GROUP = uuid.uuid4()
REPORT = GroupReport(
    period=PERIOD,
    currency="PKR",
    group_id=GROUP,
    spending=Breakdown(
        Spent(3, 47000),
        [("2026-11", Spent(2, 17000)), ("2026-12", Spent(1, 30000))],
        [(Category(uuid.uuid4(), "=cmd|' /C calc'!A0"), Spent(3, 47000))],
    ),
    people=[
        (Person(uuid.uuid4(), '=HYPERLINK("http://x")'), PaidShare(29000, 18500)),
        (Person(uuid.uuid4(), "-2+3"), PaidShare(18000, 18500)),
        (Person(uuid.uuid4(), "@SUM(A1)"), PaidShare(0, 0)),
        (Person(uuid.uuid4(), "Ali (Jr) \\ علی"), PaidShare(0, 10000)),
        (Person(uuid.uuid4(), None), PaidShare(0, 0)),
    ],
)
JOB = ExportJob(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
KWARGS = {
    "export_id": str(JOB.export_id),
    "user_id": str(JOB.user_id),
    "workspace_id": str(JOB.workspace_id),
}


def check_pdf(data: bytes) -> bytes:
    """Check a PDF's structure (header, every cross-reference offset pointing at
    its object, stream lengths, trailer) and return the text it shows."""
    assert data.startswith(b"%PDF-1.4\n")
    found = re.search(rb"startxref\n(\d+)\n%%EOF\n$", data)
    assert found is not None
    table = data[int(found.group(1)) :]
    assert table.startswith(b"xref\n0 ")
    lines = table.split(b"\n")
    count = int(lines[1].split()[1])
    entries = table[len(lines[0]) + len(lines[1]) + 2 :][: 20 * count]
    assert entries[:20] == b"0000000000 65535 f \n"
    for number in range(1, count):
        entry = entries[20 * number : 20 * (number + 1)]
        assert entry.endswith(b" 00000 n \n"), entry
        assert data[int(entry[:10]) :].startswith(b"%d 0 obj\n" % number)
    assert b"trailer\n<< /Size %d /Root 1 0 R >>" % count in table
    for stream in re.finditer(rb"<< /Length (\d+) >>\nstream\n", data):
        end = stream.end() + int(stream.group(1))
        assert data[end : end + 10] == b"\nendstream"
    return b"\n".join(re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj", data))


def rows(data: bytes) -> list[list[str]]:
    assert data.startswith(codecs.BOM_UTF8)  # so Excel reads it as UTF-8
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def test_a_csv_export_holds_each_table_and_neutralises_formulas() -> None:
    data = to_csv(report_tables("group", REPORT))
    assert b"\r\n" in data
    found = rows(data)
    assert found[:6] == [
        ["Report"],
        ["field", "value"],
        ["scope", "group"],
        ["from", "2026-01-01"],
        ["to", "2026-12-18"],
        ["currency", "PKR"],
    ]
    assert ["group_id", str(GROUP)] in found
    i = found.index(["Totals"])
    assert found[i - 1] == []
    assert found[i : i + 3] == [["Totals"], ["expense_count", "amount"], ["3", "470.00"]]
    i = found.index(["By month"])
    assert found[i + 1 : i + 4] == [
        ["month", "expense_count", "amount"],
        ["2026-11", "2", "170.00"],
        ["2026-12", "1", "300.00"],
    ]
    i = found.index(["By category"])
    assert found[i + 2] == ["'=cmd|' /C calc'!A0", "3", "470.00"]
    i = found.index(["People"])
    assert found[i + 1 :] == [
        ["person", "paid", "share", "net"],
        ['\'=HYPERLINK("http://x")', "290.00", "185.00", "105.00"],
        ["'-2+3", "180.00", "185.00", "-5.00"],  # a server-written amount stays a number
        ["'@SUM(A1)", "0.00", "0.00", "0.00"],
        ["Ali (Jr) \\ علی", "0.00", "100.00", "-100.00"],
        ["(unknown)", "0.00", "0.00", "0.00"],
    ]


@pytest.mark.parametrize(
    ("cell", "written"),
    [
        ("=1+2", "'=1+2"),
        ("+92300", "'+92300"),
        ("-cmd", "'-cmd"),
        ("@A1", "'@A1"),
        ("\tx", "'\tx"),
        ("\rx", "'\rx"),
        ("\nx", "'\nx"),
        ("  =cmd", "'  =cmd"),
        (" \t@A1", "' \t@A1"),
        ("\n+1", "'\n+1"),
        ("  Rent", "  Rent"),
        # Text is neutralised even when it looks like a number: only numeric
        # columns keep numbers (see below).
        ("-12.50", "'-12.50"),
        ("-7", "'-7"),
        ("-١٢", "'-١٢"),  # Arabic-Indic digits
        ("Rent", "Rent"),
        ("", ""),
    ],
)
def test_cells_a_spreadsheet_could_run_get_a_quote(cell: str, written: str) -> None:
    assert safe_cell(cell) == written


def test_a_pdf_export_is_well_formed_and_holds_the_numbers() -> None:
    data = to_pdf(report_tables("group", REPORT))
    shown = check_pdf(data)
    for text in (b"QRZA report", b"470.00", b"-5.00", b"2026-12-18", str(GROUP).encode()):
        assert text in shown
    assert b"=HYPERLINK" in shown
    # Parentheses and backslashes are escaped; what Latin-1 lacks prints as ?.
    assert b"Ali \\(Jr\\) \\\\ ???" in shown
    assert b"/Count 1" in data


def test_long_text_takes_several_pages_and_is_cut_at_the_margin() -> None:
    lines = [f"line {n} " + "x" * 200 for n in range(2 * LINES_PER_PAGE + 1)]
    data = text_pdf(lines)
    shown = check_pdf(data)
    assert b"/Count 3" in data
    assert all(len(line) <= 95 for line in shown.split(b"\n"))
    assert shown.count(b"line ") == len(lines)
    assert check_pdf(text_pdf([])) == b""


def test_control_characters_never_reach_the_pdf() -> None:
    shown = check_pdf(text_pdf(["a\x00b\nc\x7f) Tj ET"]))
    assert shown == b"a b c \\) Tj ET"


def test_the_download_name_is_fixed() -> None:
    assert (
        download_name("personal", PERIOD, "csv") == "qrza-report-personal-2026-01-01-2026-12-18.csv"
    )


def test_the_build_is_queued_with_ids_only() -> None:
    sent: list[tuple[str, dict[str, Any]]] = []

    class FakeCelery:
        def send_task(self, name: str, **options: Any) -> None:
            sent.append((name, options))

    CeleryExportQueue(FakeCelery())._publish(JOB)  # type: ignore[arg-type]
    [(name, options)] = sent
    assert name == "qrza.build_export"
    assert options["kwargs"] == KWARGS
    assert options["queue"] == "reports"
    assert (options["argsrepr"], options["kwargsrepr"]) == ("()", "{...}")


def test_the_export_task_has_its_queue_and_bounded_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = celery_app.tasks["qrza.build_export"]
    assert task.max_retries == worker.EXPORT_MAX_RETRIES == 5
    assert celery_app.conf.task_routes["qrza.build_export"] == {"queue": "reports"}
    assert "reports" in worker.QUEUES
    seen: list[ExportJob] = []

    async def build(job: ExportJob) -> None:
        seen.append(job)

    monkeypatch.setattr(worker, "_export", build)
    assert task.apply(kwargs=KWARGS).state == "SUCCESS"
    assert seen == [JOB]


def test_storage_failures_are_retried_then_fail_the_export(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing(job: ExportJob) -> None:
        raise StorageError("SlowDown")

    failed: list[tuple[ExportJob, str]] = []

    async def fail(job: ExportJob, code: str) -> None:
        failed.append((job, code))

    monkeypatch.setattr(worker, "_export", failing)
    monkeypatch.setattr(worker, "_export_failed", fail)
    task = celery_app.tasks["qrza.build_export"]
    asked: list[dict[str, Any]] = []

    def retry(**options: Any) -> Retry:
        asked.append(options)
        return Retry(exc=options["exc"], when=options["countdown"])

    monkeypatch.setattr(task, "retry", retry)
    assert task.apply(kwargs=KWARGS).state == "RETRY"
    assert failed == []
    assert task.apply(kwargs=KWARGS, retries=5).state == "SUCCESS"  # gave up
    (options,) = asked
    assert (options["argsrepr"], options["kwargsrepr"]) == ("()", "{...}")
    assert failed == [(JOB, "storage_unavailable")]


def test_other_errors_fail_the_export_without_a_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(job: ExportJob) -> None:
        raise ValueError("bug")

    failed: list[str] = []

    async def fail(job: ExportJob, code: str) -> None:
        failed.append(code)

    monkeypatch.setattr(worker, "_export", broken)
    monkeypatch.setattr(worker, "_export_failed", fail)
    task = celery_app.tasks["qrza.build_export"]
    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(task, "retry", lambda **options: asked.append(options))
    assert task.apply(kwargs=KWARGS).state == "FAILURE"
    assert (asked, failed) == ([], ["build_failed"])


@pytest.mark.parametrize(
    "error",
    [
        OperationalError("SELECT 1", {}, ConnectionResetError("closed")),
        OperationalError("SELECT 1", {}, Exception("server closed the connection")),
    ],
)
def test_transient_database_errors_are_retried_then_fail_the_export(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def failing(job: ExportJob) -> None:
        raise error

    failed: list[str] = []

    async def fail(job: ExportJob, code: str) -> None:
        failed.append(code)

    monkeypatch.setattr(worker, "_export", failing)
    monkeypatch.setattr(worker, "_export_failed", fail)
    task = celery_app.tasks["qrza.build_export"]
    asked: list[dict[str, Any]] = []

    def retry(**options: Any) -> Retry:
        asked.append(options)
        return Retry(exc=options["exc"], when=options["countdown"])

    monkeypatch.setattr(task, "retry", retry)
    assert task.apply(kwargs=KWARGS, retries=4).state == "RETRY"
    assert failed == []
    assert task.apply(kwargs=KWARGS, retries=5).state == "SUCCESS"  # gave up
    assert len(asked) == 1
    assert failed == ["build_failed"]


def test_other_database_errors_are_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(job: ExportJob) -> None:
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    failed: list[str] = []

    async def fail(job: ExportJob, code: str) -> None:
        failed.append(code)

    monkeypatch.setattr(worker, "_export", broken)
    monkeypatch.setattr(worker, "_export_failed", fail)
    task = celery_app.tasks["qrza.build_export"]
    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(task, "retry", lambda **options: asked.append(options))
    assert task.apply(kwargs=KWARGS).state == "FAILURE"
    assert (asked, failed) == ([], ["build_failed"])


def test_numbers_are_exempt_by_column_not_by_content() -> None:
    tables = [
        Table(
            "People",
            ("person", "net"),
            [("-5.00", "-5.00"), ("-١٢", "-١٢"), ("=1+2", "=1+2"), ("Ali", "7")],
            frozenset({1}),
        )
    ]
    rows = list(csv.reader(io.StringIO(to_csv(tables).decode("utf-8-sig"), newline="")))
    assert rows[2:] == [
        ["'-5.00", "-5.00"],
        # A numeric column still neutralises whatever is not an ASCII number.
        ["'-١٢", "'-١٢"],
        ["'=1+2", "'=1+2"],
        ["Ali", "7"],
    ]


def test_every_numeric_column_holds_only_server_written_numbers() -> None:
    number = re.compile(r"-?[0-9]+(\.[0-9]+)?", re.ASCII)
    for table in report_tables("group", REPORT):
        for row in table.rows:
            for i in table.numeric:
                assert number.fullmatch(row[i]), (table.title, row)
        if table.title == "People":
            assert table.numeric == frozenset({1, 2, 3})


def test_the_export_task_has_a_time_limit() -> None:
    task = celery_app.tasks["qrza.build_export"]
    assert (task.soft_time_limit, task.time_limit) == (
        worker.EXPORT_SOFT_TIME_LIMIT,
        worker.EXPORT_TIME_LIMIT,
    )
    assert worker.EXPORT_SOFT_TIME_LIMIT < worker.EXPORT_TIME_LIMIT


def test_a_build_past_its_soft_time_limit_fails_the_export(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow(job: ExportJob) -> None:
        raise SoftTimeLimitExceeded

    failed: list[tuple[ExportJob, str]] = []

    async def fail(job: ExportJob, code: str) -> None:
        failed.append((job, code))

    monkeypatch.setattr(worker, "_export", slow)
    monkeypatch.setattr(worker, "_export_failed", fail)
    task = celery_app.tasks["qrza.build_export"]
    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(task, "retry", lambda **options: asked.append(options))
    assert task.apply(kwargs=KWARGS).state == "SUCCESS"
    assert (asked, failed) == ([], [(JOB, "build_timed_out")])
