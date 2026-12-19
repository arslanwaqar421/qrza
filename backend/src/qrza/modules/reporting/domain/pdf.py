"""A minimal PDF writer: pages of monospaced text, so no PDF library is needed.

Text is set in Courier, one of the standard Type 1 fonts every PDF reader has,
so nothing is embedded. It is Latin-1 (WinAnsi): any other character prints as
``?`` and control characters as spaces; lines longer than a page is wide are
cut. Strings are escaped, and the cross-reference table gives each object's
exact byte offset.

Known limitation: with no embedded font, Urdu (and any other non-Latin-1) text,
such as a person's or category's name, prints as ``?`` in a PDF export. The
CSV export keeps full Unicode.
"""

PAGE_WIDTH, PAGE_HEIGHT = 595, 842  # A4, in points
MARGIN = 40
FONT_SIZE = 9
LEADING = 11
LINES_PER_PAGE = (PAGE_HEIGHT - 2 * MARGIN) // LEADING
# Courier is 0.6 em wide.
CHARS_PER_LINE = (PAGE_WIDTH - 2 * MARGIN) * 10 // (FONT_SIZE * 6)

_SPECIAL = frozenset(b"\\()")
_DEL = 0x7F


def _escape(line: str) -> bytes:
    out = bytearray()
    for byte in line[:CHARS_PER_LINE].encode("latin-1", "replace"):
        if byte in _SPECIAL:
            out += b"\\" + bytes([byte])
        elif byte < ord(" ") or byte == _DEL:
            out += b" "
        else:
            out.append(byte)
    return bytes(out)


def _content(lines: list[str]) -> bytes:
    top = PAGE_HEIGHT - MARGIN - FONT_SIZE
    parts = [b"BT", b"/F1 %d Tf" % FONT_SIZE, b"%d TL" % LEADING, b"%d %d Td" % (MARGIN, top)]
    parts += [b"(" + _escape(line) + b") Tj T*" for line in lines]
    parts.append(b"ET")
    return b"\n".join(parts)


def text_pdf(lines: list[str]) -> bytes:
    """A PDF of ``lines``, as many A4 pages as they need (one blank page for none)."""
    pages = [lines[i : i + LINES_PER_PAGE] for i in range(0, len(lines), LINES_PER_PAGE)]
    pages = pages or [[]]
    # 1 catalog, 2 page tree, 3 font, then each page's contents and the page.
    kids = " ".join(f"{5 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
    ]
    for i, page in enumerate(pages):
        stream = _content(page)
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}]"
                f" /Resources << /Font << /F1 3 0 R >> >> /Contents {4 + 2 * i} 0 R >>"
            ).encode()
        )
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)
