"""Emoji and UTF-8 special characters for the insert picker (no Qt dependency)."""
from __future__ import annotations

import unicodedata
from functools import lru_cache

# (category, [(first, last) code point ranges]), inclusive
CATEGORIES = [
    ("Smileys", [(0x1F600, 0x1F64F)]),
    ("Emoji", [(0x1F300, 0x1F5FF), (0x1F680, 0x1F6FF), (0x1F900, 0x1F9FF)]),
    ("Symbols", [(0x2600, 0x26FF), (0x2700, 0x27BF)]),
    ("Arrows", [(0x2190, 0x21FF)]),
    ("Math", [(0x2200, 0x22FF)]),
    ("Greek", [(0x0391, 0x03C9)]),
    ("Currency", [(0x20A0, 0x20CF)]),
    ("Typography", [(0x2010, 0x2046), (0x00A0, 0x00BF)]),
    ("Latin", [(0x00C0, 0x017F)]),
    ("Box drawing", [(0x2500, 0x257F)]),
]


@lru_cache(maxsize=1)
def all_symbols() -> tuple[tuple[str, str, str], ...]:
    """Return (character, unicode name, category) for every named code point in the table."""
    out = []
    for category, ranges in CATEGORIES:
        for first, last in ranges:
            for cp in range(first, last + 1):
                name = unicodedata.name(chr(cp), "")
                if name:
                    out.append((chr(cp), name.capitalize(), category))
    return tuple(out)


def filter_symbols(query: str = "", category: str | None = None) -> list[tuple[str, str, str]]:
    """Filter by category and by a case-insensitive query matching the name, category or the character itself."""
    q = query.strip().lower()
    result = []
    for char, name, cat in all_symbols():
        if category and cat != category:
            continue
        if q and q not in name.lower() and q not in cat.lower() and q != char.lower():
            continue
        result.append((char, name, cat))
    return result
