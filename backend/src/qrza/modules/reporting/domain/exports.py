"""A report as a file: the tables an export holds, written as CSV or PDF.

Every export starts with a ``Report`` table (scope, period, currency) followed
by the report's own tables: totals, by month and by category, then the people
(group), what was settled and what is open (personal), or the open balances
(workspace). Amounts are decimal text in the workspace currency, as the API
writes them.

CSV is UTF-8, keeping every character (Urdu included), and starts with a byte
order mark so Excel reads it as UTF-8; a header row per table and a blank line
between tables. A cell a spreadsheet could take as a formula (starting, before
or after any leading whitespace, with ``=``, ``+``, ``-``, ``@``, a tab, a
carriage return or a line feed) gets a leading ``'``. Which cells are exempt is
decided by column, never by what a cell holds: only a table's ``numeric``
columns, which hold amounts and counts the server wrote (``-5.00``), keep a
plain ASCII number as it is; every other cell, all user text included (names,
categories), is always neutralised, even when it looks like a number.

PDF is Latin-1 only (see ``pdf``): Urdu and other non-Latin text prints as ``?``.
"""

import csv
import io
import re
from dataclasses import dataclass
from decimal import Decimal

from qrza.core.money import currency_exponent
from qrza.modules.reporting.domain.pdf import text_pdf
from qrza.modules.reporting.domain.reports import (
    Breakdown,
    Category,
    GroupReport,
    PaidShare,
    Period,
    PersonalReport,
    Spent,
    WorkspaceReport,
)

SCOPES = ("personal", "group", "workspace")
CONTENT_TYPES = {"csv": "text/csv; charset=utf-8", "pdf": "application/pdf"}
MAX_EXPORT_BYTES = 5 * 1024 * 1024
# Exports one person may have queued or running in a workspace. One queued or
# running for longer than OPEN_EXPORT_MINUTES (a worker that died) no longer
# counts, is shown as failed with BUILD_TIMED_OUT and is never built.
MAX_OPEN_EXPORTS = 3
OPEN_EXPORT_MINUTES = 60
DOWNLOAD_URL_SECONDS = 300
# Why a build failed, as error_code.
ACCESS_LOST = "access_lost"
TOO_LARGE = "export_too_large"
STORAGE_UNAVAILABLE = "storage_unavailable"
BUILD_FAILED = "build_failed"
BUILD_TIMED_OUT = "build_timed_out"
REPORT_TIMEOUT = "report_timeout"

Report = PersonalReport | GroupReport | WorkspaceReport

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")
# A number as the server writes one: ASCII digits only (``\d`` would also match
# Arabic-Indic and other Unicode digits).
_NUMBER = re.compile(r"-?[0-9]+(\.[0-9]+)?", re.ASCII)
_PDF_COLUMN = 40  # widest PDF column, in characters


@dataclass(frozen=True, slots=True)
class Table:
    title: str
    header: tuple[str, ...]
    rows: list[tuple[str, ...]]
    # Indexes of the columns that hold amounts or counts the server wrote; every
    # other column may hold user text.
    numeric: frozenset[int] = frozenset()


def _numeric(*columns: int) -> frozenset[int]:
    return frozenset(columns)


def download_name(scope: str, period: Period, file_format: str) -> str:
    """The fixed file name a download is served as (no user text in it)."""
    return f"qrza-report-{scope}-{period.start.isoformat()}-{period.end.isoformat()}.{file_format}"


def amount(units: int, currency: str) -> str:
    text = str(Decimal(abs(units)).scaleb(-currency_exponent(currency)))
    return f"-{text}" if units < 0 else text


def _category(category: Category) -> str:
    return category.name or "(none)"


def _paid_share(value: PaidShare, currency: str) -> tuple[str, str, str]:
    return amount(value.paid, currency), amount(value.share, currency), amount(value.net, currency)


def _spent(value: Spent, currency: str) -> tuple[str, str]:
    return str(value.expenses), amount(value.amount, currency)


def _paid_share_tables(spending: Breakdown[PaidShare], currency: str) -> list[Table]:
    head = ("paid", "share", "net")
    return [
        Table("Totals", head, [_paid_share(spending.total, currency)], _numeric(0, 1, 2)),
        Table(
            "By month",
            ("month", *head),
            [(m, *_paid_share(v, currency)) for m, v in spending.by_month],
            _numeric(1, 2, 3),
        ),
        Table(
            "By category",
            ("category", *head),
            [(_category(c), *_paid_share(v, currency)) for c, v in spending.by_category],
            _numeric(1, 2, 3),
        ),
    ]


def _spent_tables(spending: Breakdown[Spent], currency: str) -> list[Table]:
    head = ("expense_count", "amount")
    return [
        Table("Totals", head, [_spent(spending.total, currency)], _numeric(0, 1)),
        Table(
            "By month",
            ("month", *head),
            [(m, *_spent(v, currency)) for m, v in spending.by_month],
            _numeric(1, 2),
        ),
        Table(
            "By category",
            ("category", *head),
            [(_category(c), *_spent(v, currency)) for c, v in spending.by_category],
            _numeric(1, 2),
        ),
    ]


def report_tables(scope: str, report: Report) -> list[Table]:
    currency = report.currency
    about: list[tuple[str, ...]] = [
        ("scope", scope),
        ("from", report.period.start.isoformat()),
        ("to", report.period.end.isoformat()),
        ("currency", currency),
    ]
    if isinstance(report, PersonalReport):
        owed, owe = report.owed_to_me, report.i_owe
        paid, received = report.settled_paid, report.settled_received
        body = [
            *_paid_share_tables(report.spending, currency),
            Table(
                "Settled",
                ("paid", "received"),
                [(amount(paid, currency), amount(received, currency))],
                _numeric(0, 1),
            ),
            Table(
                "Outstanding",
                ("owed_to_me", "i_owe", "net"),
                [(amount(owed, currency), amount(owe, currency), amount(owed - owe, currency))],
                _numeric(0, 1, 2),
            ),
        ]
    elif isinstance(report, GroupReport):
        about.append(("group_id", str(report.group_id)))
        body = [
            *_spent_tables(report.spending, currency),
            Table(
                "People",
                ("person", "paid", "share", "net"),
                [
                    (p.display_name or "(unknown)", *_paid_share(v, currency))
                    for p, v in report.people
                ],
                _numeric(1, 2, 3),
            ),
        ]
    else:
        body = [
            *_spent_tables(report.spending, currency),
            Table(
                "Open balances",
                ("amount",),
                [(amount(report.open_balances, currency),)],
                _numeric(0),
            ),
        ]
    return [Table("Report", ("field", "value"), about), *body]


def safe_cell(value: str) -> str:
    """The cell, with a leading ``'`` if a spreadsheet could run it as a formula.
    For text: it never lets a value through because it looks like a number."""
    if value.startswith(_FORMULA_START) or value.lstrip().startswith(_FORMULA_START):
        return f"'{value}"
    return value


def _number_cell(value: str) -> str:
    """A cell of a numeric column: an amount or count the server wrote stays a
    number; anything else in it is still neutralised."""
    return value if _NUMBER.fullmatch(value) else safe_cell(value)


def _row(table: Table, row: tuple[str, ...]) -> list[str]:
    return [
        _number_cell(cell) if i in table.numeric else safe_cell(cell) for i, cell in enumerate(row)
    ]


def to_csv(tables: list[Table]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    for i, table in enumerate(tables):
        if i:
            writer.writerow([])
        writer.writerow([safe_cell(table.title)])
        writer.writerow([safe_cell(cell) for cell in table.header])
        for row in table.rows:
            writer.writerow(_row(table, row))
    return out.getvalue().encode("utf-8-sig")


def _cell(value: str) -> str:
    return value if len(value) <= _PDF_COLUMN else value[: _PDF_COLUMN - 1] + "~"


def to_pdf(tables: list[Table]) -> bytes:
    lines = ["QRZA report", ""]
    for table in tables:
        rows = [tuple(_cell(c) for c in row) for row in (table.header, *table.rows)]
        widths = [max(len(row[i]) for row in rows) for i in range(len(table.header))]
        lines.append(table.title)
        for n, row in enumerate(rows):
            lines.append("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip())
            if n == 0:
                lines.append("  ".join("-" * w for w in widths))
        lines.append("")
    return text_pdf(lines)


def render(file_format: str, tables: list[Table]) -> bytes:
    return to_pdf(tables) if file_format == "pdf" else to_csv(tables)
