"""Post-processing of the preview QTextDocument: coloured #tags and code highlighting."""
from __future__ import annotations

import re

from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor, QTextDocument, QTextFormat

try:
    from pygments import lex
    from pygments.lexers import get_lexer_by_name, guess_lexer
    from pygments.token import Token
    from pygments.util import ClassNotFound
except ImportError:  # pygments is optional
    lex = None

TAG_RE = re.compile(r"(?<![\w#&/])#([A-Za-z][\w/-]*)")

_DARK = {"kw": "#ff7b9c", "str": "#a5e075", "num": "#ffb26b", "com": "#7f8c9f",
         "name": "#79c0ff", "op": "#c9d1d9", "type": "#5fd3c8"}
_LIGHT = {"kw": "#b0003a", "str": "#2a7a1c", "num": "#9a4d00", "com": "#6a737d",
          "name": "#0550ae", "op": "#24292f", "type": "#0b7a75"}


def _tag_color(tag: str, dark: bool) -> QColor:
    h = sum(ord(c) * (i + 7) for i, c in enumerate(tag.lower())) * 47 % 360
    return QColor.fromHsl(h, 150 if dark else 170, 170 if dark else 75)


def _token_color(tok, pal):
    if tok in Token.Comment:
        return pal["com"]
    if tok in Token.Keyword.Type or tok in Token.Name.Class or tok in Token.Name.Builtin:
        return pal["type"]
    if tok in Token.Keyword or tok in Token.Operator.Word:
        return pal["kw"]
    if tok in Token.String:
        return pal["str"]
    if tok in Token.Number:
        return pal["num"]
    if tok in Token.Name.Function or tok in Token.Name.Decorator or tok in Token.Name.Tag:
        return pal["name"]
    if tok in Token.Operator or tok in Token.Punctuation:
        return pal["op"]
    return None


def _is_code(block) -> bool:
    return block.blockFormat().nonBreakableLines()


def _block_lang(block) -> str:
    prop = getattr(QTextFormat.Property, "BlockCodeLanguage", None)
    if prop is None:
        return ""
    v = block.blockFormat().property(prop)
    return v if isinstance(v, str) else ""


def _highlight_code(doc: QTextDocument, block, dark: bool):
    text = block.text().replace("\u2028", "\n")
    lang = _block_lang(block).strip().lower()
    try:
        lexer = get_lexer_by_name(lang) if lang else guess_lexer(text)
    except ClassNotFound:
        return
    except Exception:
        return
    if not lang and lexer.name.lower() in ("text only", "text"):
        return
    pal = _DARK if dark else _LIGHT
    pos = 0
    cur = QTextCursor(doc)
    for tok, val in lex(text, lexer):
        n = len(val)
        color = _token_color(tok, pal)
        if color and val.strip():
            cur.setPosition(block.position() + pos)
            cur.setPosition(block.position() + pos + n, QTextCursor.MoveMode.KeepAnchor)
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if tok in Token.Keyword:
                f.setFontWeight(QFont.Weight.Bold)
            if tok in Token.Comment:
                f.setFontItalic(True)
            cur.mergeCharFormat(f)
        pos += n


def decorate(doc: QTextDocument, dark: bool) -> None:
    cur = QTextCursor(doc)
    cur.beginEditBlock()
    block = doc.begin()
    while block.isValid():
        if _is_code(block):
            if lex is not None:
                _highlight_code(doc, block, dark)
        else:
            text = block.text()
            for m in TAG_RE.finditer(text):
                c = QTextCursor(doc)
                c.setPosition(block.position() + m.start())
                c.setPosition(block.position() + m.end(), QTextCursor.MoveMode.KeepAnchor)
                # leave links and inline code untouched
                fmt = c.charFormat()
                if fmt.isAnchor() or fmt.fontFixedPitch():
                    continue
                f = QTextCharFormat()
                col = _tag_color(m.group(1), dark)
                f.setForeground(col)
                f.setFontWeight(QFont.Weight.DemiBold)
                c.mergeCharFormat(f)
        block = block.next()
    cur.endEditBlock()
