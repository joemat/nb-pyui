"""Collapsible sections: a section is a heading of level 1 to 4 plus the lines up to the next heading
of the same or a higher level (H1 ends at the next H1, H2 at the next H1 or H2, and so on). Headings
inside fenced code blocks are ignored. Line indices are 0-based line numbers of the raw page text."""
from __future__ import annotations

import re

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEAD = re.compile(r"^(#{1,4})\s+")
MARK_RE = re.compile(r"[\u25b8\u25be]")  # ▸ collapsed, ▾ expanded


def headings(lines: list[str]) -> dict[int, int]:
    """Map line index -> heading level (1 or 2)."""
    out: dict[int, int] = {}
    fence = None
    for i, ln in enumerate(lines):
        m = _FENCE.match(ln)
        if m:
            if fence is None:
                fence = m.group(1)
            elif m.group(1) == fence:
                fence = None
            continue
        if fence is None:
            h = _HEAD.match(ln)
            if h:
                out[i] = len(h.group(1))
    return out


def section_end(heads: dict[int, int], start: int, total: int) -> int:
    """Index of the first line after the section that starts at heading `start`."""
    level = heads[start]
    for j in range(start + 1, total):
        if j in heads and heads[j] <= level:
            return j
    return total


def hidden_lines(lines: list[str], heads: dict[int, int], collapsed: set[int]) -> set[int]:
    hidden: set[int] = set()
    for i in collapsed:
        if i in heads:
            hidden.update(range(i + 1, section_end(heads, i, len(lines))))
    return hidden


def preview_source(text: str, collapsed: set[int]) -> str:
    """Markdown for the preview: collapsed section bodies are dropped and every heading gets a
    clickable ▸/▾ link (`fold:<line>`) that the preview uses to toggle the section."""
    lines = text.split("\n")
    heads = headings(lines)
    hidden = hidden_lines(lines, heads, collapsed & heads.keys())
    out = []
    for i, ln in enumerate(lines):
        if i in hidden:
            continue
        if i in heads:
            mark = "\u25b8" if i in collapsed else "\u25be"
            ln = _HEAD.sub(lambda m: f"{m.group(1)} [{mark}](fold:{i}) ", ln, count=1)
        out.append(ln)
    return "\n".join(out)


def toc_markdown(text: str, collapsed: set[int]) -> str:
    """Table of contents of the visible H1-H4 headings. Entry n links to `toc:<n>`, where n is the
    heading's position among the visible headings (the preview names its anchors the same way)."""
    lines = text.split("\n")
    heads = headings(lines)
    hidden = hidden_lines(lines, heads, collapsed & heads.keys())
    entries = [(heads[i], _HEAD.sub("", lines[i], count=1).strip())
               for i in sorted(heads) if i not in hidden]
    out, stack = [], []  # stack: levels of the open ancestors
    for n, (level, title) in enumerate(entries):
        while stack and stack[-1] >= level:
            stack.pop()
        out.append(f"{'    ' * len(stack)}- [{title}](toc:{n})")
        stack.append(level)
    return "\n".join(out)
