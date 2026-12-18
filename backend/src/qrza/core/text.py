"""Cleaning of free text that people type (titles, notes, reasons).

Surrounding space is stripped. Control, surrogate, private-use and unassigned
characters are refused, and so are bidirectional embeddings, overrides and
isolates, which can make text read differently from what it holds. Other format
characters stay allowed: Urdu needs the zero-width non-joiner (U+200C) and emoji
sequences the zero-width joiner (U+200D).
"""

import unicodedata

_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_REFUSED_CATEGORIES = frozenset({"Cc", "Cs", "Co", "Cn"})


def _refuse_controls(value: str, allowed: str = "") -> None:
    for ch in value:
        if ch in allowed:
            continue
        if ch in _BIDI_CONTROLS or unicodedata.category(ch) in _REFUSED_CATEGORIES:
            raise ValueError("must not contain control characters")


def clean_text(value: object) -> object:
    """One line of text: stripped, with no control characters. Non-strings pass
    through for the field's own type check."""
    if not isinstance(value, str):
        return value
    value = value.strip()
    _refuse_controls(value)
    return value


def clean_multiline(value: object) -> object:
    """Like ``clean_text`` but keeps line breaks, with "\\r\\n" and "\\r" read as "\\n"."""
    if not isinstance(value, str):
        return value
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    _refuse_controls(value, allowed="\n")
    return value
