"""PDF exports: tables on A4 pages, with embedded fonts so Urdu prints as Urdu.

Written with fpdf2. Two free fonts ship in ``fonts/``, both under the SIL Open
Font License 1.1 (free to embed and redistribute; the licences sit beside them):

- Noto Sans Mono, for Latin text and the numbers;
- Noto Nastaliq Urdu, used for any character Noto Sans Mono lacks (Urdu and
  other Arabic-script text).

Only the glyphs a file uses are embedded. Text is shaped with HarfBuzz, so Urdu
letters join and take their proper forms, and laid out with the Unicode
bidirectional algorithm: a cell reads in the direction of its first strong
character, so an Urdu name reads right to left, also beside Latin text.

Each cell is laid out on its own; long cells wrap and long tables continue on
new pages, repeating their header row. Control characters print as spaces, and
bidirectional formatting characters (embeddings, overrides, isolates and marks)
are dropped, so text a person typed cannot reorder what a cell shows, e.g. make
a name read like an amount. A character neither font has (an emoji, say) is
left out; the CSV export keeps every character.
"""

import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from fpdf import FPDF
from fpdf.fonts import FontFace

FONTS = Path(__file__).with_name("fonts")
MARGIN = 40  # points
FONT_SIZE = 9
LINE_HEIGHT = 14  # Nastaliq needs more room than Latin text
HEADER_FILL = (235, 235, 235)
# LRM, RLM, ALM; LRE, RLE, PDF, LRO, RLO; LRI, RLI, FSI, PDI.
_BIDI_CONTROLS = frozenset(
    "\u200e\u200f\u061c\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


class PdfTable(Protocol):
    @property
    def title(self) -> str: ...
    @property
    def header(self) -> tuple[str, ...]: ...
    @property
    def rows(self) -> list[tuple[str, ...]]: ...
    # Columns of numbers, set flush right.
    @property
    def numeric(self) -> frozenset[int]: ...


def clean(text: str) -> str:
    """``text`` with control characters as spaces and bidi formatting characters dropped."""
    return "".join(
        " " if unicodedata.category(ch) == "Cc" else ch for ch in text if ch not in _BIDI_CONTROLS
    )


def _document() -> FPDF:
    pdf = FPDF(unit="pt", format="A4")
    pdf.set_margins(MARGIN, MARGIN)
    pdf.set_auto_page_break(auto=True, margin=MARGIN)
    pdf.add_font("mono", fname=FONTS / "NotoSansMono-Regular.ttf")
    pdf.add_font("urdu", fname=FONTS / "NotoNastaliqUrdu-Regular.ttf")
    pdf.set_font("mono", size=FONT_SIZE)
    pdf.set_fallback_fonts(["urdu"])
    pdf.set_text_shaping(use_shaping_engine=True)
    return pdf


def _line(pdf: FPDF, text: str) -> None:
    pdf.cell(text=clean(text), h=LINE_HEIGHT, new_x="LMARGIN", new_y="NEXT")


def tables_pdf(heading: str, tables: Sequence[PdfTable]) -> bytes:
    """A PDF with ``heading`` and then each table under its title."""
    pdf = _document()
    pdf.add_page()
    _line(pdf, heading)
    for table in tables:
        pdf.ln(LINE_HEIGHT / 2)
        _line(pdf, table.title)
        align = tuple("RIGHT" if i in table.numeric else "LEFT" for i in range(len(table.header)))
        with pdf.table(
            text_align=align,
            line_height=LINE_HEIGHT,
            headings_style=FontFace(emphasis="", fill_color=HEADER_FILL),
        ) as grid:
            for row in (table.header, *table.rows):
                cells = grid.row()
                for value in row:
                    cells.cell(clean(value))
    return bytes(pdf.output())
