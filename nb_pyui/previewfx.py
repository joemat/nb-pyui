"""Post-processing of the preview QTextDocument: coloured #tags and code highlighting."""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import (QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument,
                           QTextFormat, QTextFrameFormat, QTextLength, QTextTable)

from . import folding
from .diagrams import DIAGRAM_DIR

try:
    from pygments import lex
    from pygments.lexers import get_lexer_by_name, guess_lexer
    from pygments.token import Token
    from pygments.util import ClassNotFound
except ImportError:  # pygments is optional
    lex = None

HAVE_PYGMENTS = lex is not None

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


def _highlight_code(doc: QTextDocument, blocks, dark: bool):
    # Qt may split a fenced block into one text block per line; lex them as one unit
    segs = [b.text().replace("\u2028", "\n") for b in blocks]
    text = "\n".join(segs)
    lang = _block_lang(blocks[0]).strip().lower()
    try:
        lexer = get_lexer_by_name(lang) if lang else guess_lexer(text)
    except Exception:
        return
    if not lang and lexer.name.lower() in ("text only", "text"):
        return
    starts, off = [], 0
    for b, sg in zip(blocks, segs):
        starts.append((off, b.position()))
        off += len(sg) + 1
    import bisect
    keys = [o for o, _ in starts]

    def doc_pos(o):
        k = bisect.bisect_right(keys, o) - 1
        return starts[k][1] + (o - starts[k][0])

    pal = _DARK if dark else _LIGHT
    pos = 0
    for tok, val in lex(text, lexer):
        color = _token_color(tok, pal)
        if color and val.strip():
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if tok in Token.Keyword:
                f.setFontWeight(QFont.Weight.Bold)
            if tok in Token.Comment:
                f.setFontItalic(True)
            # apply per line so ranges never cross block boundaries
            o = pos
            for part in val.split("\n"):
                if part.strip():
                    c = QTextCursor(doc)
                    c.setPosition(doc_pos(o))
                    c.setPosition(doc_pos(o) + len(part), QTextCursor.MoveMode.KeepAnchor)
                    c.mergeCharFormat(f)
                o += len(part) + 1
        pos += len(val)


def _is_calc_table(fr: QTextTable) -> bool:
    return (fr.columns() == 2
            and fr.cellAt(0, 0).firstCursorPosition().block().text().strip() == "calc")


def _band_color(dark: bool) -> QColor:
    band = QColor("#ffffff" if dark else "#000000")
    band.setAlpha(14)
    return band


def _band_tables(doc: QTextDocument, dark: bool):
    """Shade every other row of regular tables and give the header row (row 0) an accent tint."""
    band = _band_color(dark)
    head = QColor("#5fd3c8" if dark else "#0b7a75")
    head.setAlpha(40 if dark else 30)
    for fr in doc.rootFrame().childFrames():
        if not isinstance(fr, QTextTable) or _is_calc_table(fr):
            continue
        for r in range(1, fr.rows()):
            if r % 2 == 0:
                continue
            for c in range(fr.columns()):
                cell = fr.cellAt(r, c)
                cf = cell.format()
                cf.setBackground(band)
                cell.setFormat(cf)
        for c in range(fr.columns()):
            cell = fr.cellAt(0, c)
            cf = cell.format()
            cf.setBackground(head)
            cell.setFormat(cf)
            cur = QTextCursor(doc)
            cur.setPosition(cell.firstCursorPosition().position())
            cur.setPosition(cell.lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
            hf = QTextCharFormat()
            hf.setFontWeight(QFont.Weight.Bold)
            cur.mergeCharFormat(hf)


def _style_calc_tables(doc: QTextDocument, dark: bool):
    acc = QColor("#5fd3c8" if dark else "#0b7a75")
    muted = QColor("#8896a8" if dark else "#68768a")
    err = QColor("#ff7b7b" if dark else "#b3261e")
    band = _band_color(dark)
    for fr in doc.rootFrame().childFrames():
        if not isinstance(fr, QTextTable) or not _is_calc_table(fr):
            continue
        fr.removeRows(0, 1)  # drop the header row
        tf = fr.format()
        tf.setBorder(0)
        tf.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_None)
        tf.setCellPadding(7)
        tf.setCellSpacing(0)
        tf.setWidth(QTextLength(QTextLength.Type.PercentageLength, 70))
        fr.setFormat(tf)
        for r in range(fr.rows()):
            left, right = fr.cellAt(r, 0), fr.cellAt(r, 1)
            rtext = right.firstCursorPosition().block().text().strip()
            ltext = left.firstCursorPosition().block().text().strip()
            if r % 2 == 0:
                for cell in (left, right):
                    cf = cell.format()
                    cf.setBackground(band)
                    cell.setFormat(cf)
            lf = QTextCharFormat()
            rf = QTextCharFormat()
            if not rtext and ltext:  # comment line
                lf.setForeground(muted)
                lf.setFontItalic(True)
            elif rtext.startswith("\u26a0"):
                rf.setForeground(err)
            else:
                lf.setForeground(muted)
                rf.setForeground(acc)
                rf.setFontWeight(QFont.Weight.Bold)
                rf.setFontPointSize(doc.defaultFont().pointSizeF() * 1.15 if doc.defaultFont().pointSizeF() > 0 else 12)
            for cell, f in ((left, lf), (right, rf)):
                c = QTextCursor(doc)
                c.setPosition(cell.firstCursorPosition().position())
                c.setPosition(cell.lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
                c.mergeCharFormat(f)
            c = right.firstCursorPosition()
            bf = QTextBlockFormat()
            bf.setAlignment(Qt.AlignmentFlag.AlignRight)
            c.mergeBlockFormat(bf)


INDENT_MARK = "\u2063"
INDENT_PX = 34  # roughly one list level of Qt's markdown import


def _space_blocks(doc: QTextDocument, group, dark: bool, indent: int = 0):
    bg = QColor("#ffffff" if dark else "#000000")
    bg.setAlpha(18 if dark else 12)
    for i, b in enumerate(group):
        c = QTextCursor(b)
        bf = QTextBlockFormat()
        bf.setBackground(bg)
        bf.setLeftMargin(10 + indent)
        bf.setRightMargin(10)
        bf.setTopMargin(12 if i == 0 else 0)
        bf.setBottomMargin(16 if i == len(group) - 1 else 0)
        c.mergeBlockFormat(bf)


def _quote_level(block) -> int:
    prop = getattr(QTextFormat.Property, "BlockQuoteLevel", None)
    if prop is None:
        return 0
    v = block.blockFormat().property(prop)
    return v if isinstance(v, int) else 0


def _style_quote(block, dark: bool, first: bool, last: bool):
    level = _quote_level(block)
    bg = QColor("#5fd3c8" if dark else "#0b7a75")
    bg.setAlpha(22 if dark else 18)
    bf = QTextBlockFormat()
    bf.setBackground(bg)
    bf.setLeftMargin(14 + 22 * level)
    bf.setRightMargin(10)
    bf.setTopMargin(10 if first else 0)
    bf.setBottomMargin(16 if last else 0)
    c = QTextCursor(block)
    c.mergeBlockFormat(bf)
    f = QTextCharFormat()
    f.setForeground(QColor("#a9b6c6" if dark else "#4a5668"))
    f.setFontItalic(True)
    c.select(QTextCursor.SelectionType.BlockUnderCursor)
    c.mergeCharFormat(f)


_HEADING_SCALE = {1: 1.9, 2: 1.6, 3: 1.35, 4: 1.15}
_HEADING_SPACE = {1: 28, 2: 22, 3: 16, 4: 12}


def _style_heading(block, doc: QTextDocument, index: int, dark: bool) -> bool:
    level = block.blockFormat().headingLevel()
    if level not in _HEADING_SCALE:
        return False
    base = doc.defaultFont().pointSizeF()
    f = QTextCharFormat()
    f.setFontPointSize((base if base > 0 else 12) * _HEADING_SCALE[level])
    f.setFontWeight(QFont.Weight.Bold)
    if level <= 2:
        f.setForeground(QColor("#5fd3c8" if dark else "#0b7a75"))
    f.setAnchorNames([f"toc-{index}"])  # target of the table of contents
    c = QTextCursor(block)
    c.select(QTextCursor.SelectionType.BlockUnderCursor)
    c.mergeCharFormat(f)
    bf = QTextBlockFormat()
    bf.setTopMargin(_HEADING_SPACE[level])
    bf.setBottomMargin(6)
    QTextCursor(block).mergeBlockFormat(bf)
    return True



def _space_tables(doc: QTextDocument, dark: bool):
    border = QColor("#3a4350" if dark else "#d0d7de")
    for fr in doc.rootFrame().childFrames():
        if not isinstance(fr, QTextTable):
            continue
        calc = _is_calc_table(fr)
        tf = fr.format()
        tf.setTopMargin(10)
        tf.setBottomMargin(16)
        if not calc:
            tf.setBorder(1)
            tf.setBorderBrush(border)
            tf.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
            tf.setCellPadding(6)
            tf.setCellSpacing(0)
        fr.setFormat(tf)
        if not calc:
            for r in range(fr.rows()):
                for c in range(fr.columns()):
                    cell = fr.cellAt(r, c)
                    cf = cell.format().toTableCellFormat()
                    cf.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
                    cell.setFormat(cf)


def fit_diagrams(doc: QTextDocument, width: int, sizes: dict | None = None) -> None:
    """Scale diagram images (from `.diagrams/`) to `width` px; Qt keeps their aspect ratio.
    `sizes` maps image paths to a `(value, "px" | "%")` width set in the fence; those images
    use it, never wider than the available width."""
    sizes = sizes or {}
    marker = f"/{DIAGRAM_DIR}/"
    block = doc.begin()
    while block.isValid():
        bf = block.blockFormat()
        avail = max(60, width - int(bf.leftMargin() + bf.rightMargin()))
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().isImageFormat():
                img = frag.charFormat().toImageFormat()
                want = avail
                if marker in img.name() and sizes:
                    spec = sizes.get(QUrl(img.name()).toLocalFile())
                    if spec:
                        want = min(avail, max(60, round(avail * spec[0] / 100 if spec[1] == "%" else spec[0])))
                if marker in img.name() and img.width() != want:
                    c = QTextCursor(doc)
                    c.setPosition(frag.position())
                    c.setPosition(frag.position() + frag.length(), QTextCursor.MoveMode.KeepAnchor)
                    img.setWidth(want)
                    c.mergeCharFormat(img)
            it += 1
        block = block.next()


def decorate(doc: QTextDocument, dark: bool) -> None:
    doc.setDocumentMargin(20)
    _band_tables(doc, dark)
    _style_calc_tables(doc, dark)
    _space_tables(doc, dark)
    cur = QTextCursor(doc)
    cur.beginEditBlock()
    block = doc.begin()
    indent = 0
    heading_no = 0
    while block.isValid():
        text0 = block.text()
        if text0 and not text0.strip(INDENT_MARK):
            # marker paragraph: collapse it and indent the following block or table
            indent = len(text0) * INDENT_PX
            c = QTextCursor(block)
            c.select(QTextCursor.SelectionType.BlockUnderCursor)
            mf = QTextCharFormat()
            mf.setFontPointSize(1)
            c.mergeCharFormat(mf)
            bf = QTextBlockFormat()
            bf.setTopMargin(0)
            bf.setBottomMargin(0)
            QTextCursor(block).mergeBlockFormat(bf)
            nxt = block.next()
            if nxt.isValid():
                table = QTextCursor(nxt).currentTable()
                if table is not None:
                    tf = table.format()
                    tf.setLeftMargin(indent)
                    table.setFormat(tf)
                    indent = 0
            block = block.next()
            continue
        if _is_code(block):
            group = [block]
            while block.next().isValid() and _is_code(block.next()):
                block = block.next()
                group.append(block)
            if lex is not None:
                _highlight_code(doc, group, dark)
            _space_blocks(doc, group, dark, indent)
            indent = 0
        else:
            if _style_heading(block, doc, heading_no, dark):
                heading_no += 1
            elif block.textList() is None and block.text().strip() and not _quote_level(block):
                lh = QTextBlockFormat()
                lh.setLineHeight(140, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
                QTextCursor(block).mergeBlockFormat(lh)
            if _quote_level(block) > 0:
                prev, nxt = block.previous(), block.next()
                _style_quote(block, dark, not (prev.isValid() and _quote_level(prev) > 0),
                             not (nxt.isValid() and _quote_level(nxt) > 0))
            if block.textList() is not None and block.text():
                # widen the gap between bullet / checkbox and the item text
                QTextCursor(block).insertText("\u00a0")
            text = block.text()
            if text.strip() == "\ufffc":  # standalone image (diagram)
                c = QTextCursor(block)
                bf = QTextBlockFormat()
                bf.setTopMargin(10)
                bf.setBottomMargin(16)
                bf.setLeftMargin(indent)
                c.mergeBlockFormat(bf)
            for m in folding.MARK_RE.finditer(text):  # section toggles: no link underline
                c = QTextCursor(doc)
                c.setPosition(block.position() + m.start())
                c.setPosition(block.position() + m.end(), QTextCursor.MoveMode.KeepAnchor)
                f = QTextCharFormat()
                f.setFontUnderline(False)
                c.mergeCharFormat(f)
            for m in TAG_RE.finditer(text):
                c = QTextCursor(doc)
                c.setPosition(block.position() + m.start())
                c.setPosition(block.position() + m.end(), QTextCursor.MoveMode.KeepAnchor)
                # leave links and inline code untouched
                fmt = c.charFormat()
                if fmt.isAnchor() or fmt.fontFixedPitch():
                    continue
                f = QTextCharFormat()
                f.setForeground(_tag_color(m.group(1), dark))
                f.setAnchor(True)
                f.setAnchorHref("tag:" + m.group(1))
                f.setFontUnderline(False)
                f.setFontWeight(QFont.Weight.DemiBold)
                c.mergeCharFormat(f)
        indent = 0
        block = block.next()
    cur.endEditBlock()
