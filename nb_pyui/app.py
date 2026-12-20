"""Qt front end for nb (https://xwmx.github.io/nb/)."""
from __future__ import annotations

import mimetypes
import os
import re
import shlex
import shutil
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

from PySide6.QtCore import (QBuffer, QByteArray, QMimeData, QPoint, QProcess, QRect, QSettings, QSize, Qt, QTimer,
                            QUrl, Signal)
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QFontDatabase, QGuiApplication,
                           QIcon, QImage, QImageReader, QKeySequence, QPageSize, QPainter, QPalette, QPdfWriter,
                           QShortcut, QSyntaxHighlighter, QTextBlockUserData, QTextCharFormat, QTextCursor,
                           QTextDocument)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                               QTabWidget, QTextBrowser, QTextEdit, QToolButton, QTreeWidget, QTreeWidgetItem,
                               QTreeWidgetItemIterator, QVBoxLayout, QWidget)

import threading

from . import config, core, diagrams, export, folding, previewfx
from .symbols import CATEGORIES, filter_symbols

AUTOSAVE_MS = config.get("editor", "autosave_ms")
RECENT_STEP = 20
ROLE = Qt.ItemDataRole.UserRole
ROLE_KIND = Qt.ItemDataRole.UserRole + 1
ROLE_LINE = Qt.ItemDataRole.UserRole + 2
ZOOM_STEPS = [0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.4]


def is_dark() -> bool:
    pal = QGuiApplication.palette()
    return pal.window().color().lightness() < 128


THEMES = ["dark", "light", "system"]
_SYSTEM_PALETTE = None


def apply_theme(app, mode: str) -> None:
    """dark/light force a Fusion palette; system keeps the platform look."""
    global _SYSTEM_PALETTE
    if _SYSTEM_PALETTE is None:
        _SYSTEM_PALETTE = QPalette(app.palette())
        _SYSTEM_STYLE[0] = app.style().objectName()
    if mode == "system":
        if _SYSTEM_STYLE[0]:
            app.setStyle(_SYSTEM_STYLE[0])
        app.setPalette(_SYSTEM_PALETTE)
        return
    app.setStyle("Fusion")
    if mode == "light":
        app.setPalette(app.style().standardPalette())
        return
    p = QPalette()
    c = QColor
    for role, col in [(QPalette.Window, "#252525"), (QPalette.WindowText, "#e6e6e6"),
                      (QPalette.Base, "#1e1e1e"), (QPalette.AlternateBase, "#2a2a2a"),
                      (QPalette.Text, "#e6e6e6"), (QPalette.Button, "#303030"),
                      (QPalette.ButtonText, "#e6e6e6"), (QPalette.ToolTipBase, "#303030"),
                      (QPalette.ToolTipText, "#e6e6e6"), (QPalette.Highlight, "#2a7f78"),
                      (QPalette.HighlightedText, "#ffffff"), (QPalette.Link, "#5fd3c8"),
                      (QPalette.PlaceholderText, "#8896a8"), (QPalette.BrightText, "#ff7b7b")]:
        p.setColor(role, c(col))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, c("#7a7a7a"))
    app.setPalette(p)


_SYSTEM_STYLE = [""]


# ----------------------------------------------------------------- editor widgets

SHORTCUTS = [
    ("Ctrl+S", "Save now"),
    ("Ctrl+E", "Edit the page with the system editor ($VISUAL / $EDITOR), reload on close"),
    ("Ctrl+R / F5", "Reload the page from disk"),
    ("Ctrl+N", "New page"),
    ("Ctrl+Shift+N", "New task"),
    ("Ctrl+Shift+S", "Git sync (commit, pull --rebase, push)"),
    ("Ctrl+Shift+P", "Toggle preview (Editor / Split)"),
    ("F2", "Rename the current file"),
    ("Ctrl+F", "Find in page"),
    ("F3 / Ctrl+G", "Find next"),
    ("Shift+F3 / Ctrl+Shift+G", "Find previous"),
    ("Esc", "Close the find bar"),
    ("Ctrl+Shift+X", "Toggle the checkbox on the current line"),
    ("Ctrl+Shift+E", "Insert an emoji or special character at the cursor"),
    ("Ctrl+= / Ctrl+-", "Increase / decrease text size"),
    ("Alt+Left / Alt+Right", "History back / forward"),
    ("Ctrl+Shift+T", "Cycle theme"),
    ("Tab / Shift+Tab", "Indent / outdent (editor)"),
    ("Up / Down (Files tab)", "Select the previous / next page and open it"),
    ("Delete (Files tab)", "Delete the selected page or folder"),
    ("F1", "Show this list"),
]


class MarkdownHighlighter(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        self.rebuild()

    def rebuild(self):
        dark = is_dark()
        acc = QColor("#5fd3c8" if dark else "#0b7a75")
        muted = QColor("#8896a8" if dark else "#68768a")
        code = QColor("#ffb26b" if dark else "#9a4d00")

        def fmt(color=None, bold=False, italic=False, strike=False, bg=None):
            f = QTextCharFormat()
            if color:
                f.setForeground(color)
            if bg:
                f.setBackground(bg)
            if bold:
                f.setFontWeight(QFont.Weight.Bold)
            f.setFontItalic(italic)
            f.setFontStrikeOut(strike)
            return f

        self.f_head = fmt(acc, bold=True)
        self.f_code = fmt(code)
        self.f_quote = fmt(muted, italic=True)
        self.f_wiki = fmt(acc, bg=QColor("#173a3a" if dark else "#d8f0ee"))
        self.f_muted = fmt(muted)
        self.rules = [
            (re.compile(r"\*\*[^*\n]+\*\*|__[^_\n]+__"), fmt(bold=True)),
            (re.compile(r"(?<![*\w])\*[^*\n]+\*(?!\*)|(?<![_\w])_[^_\n]+_(?!\w)"), fmt(italic=True)),
            (re.compile(r"~~[^~\n]+~~"), fmt(strike=True)),
            (re.compile(r"`[^`\n]+`"), self.f_code),
            (re.compile(r"!?\[[^\]\n]*\]\([^)\n]*\)"), fmt(acc)),
            (re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s)?"), self.f_muted),
        ]
        self.rehighlight()

    def highlightBlock(self, text):
        in_code = self.previousBlockState() == 1
        if re.match(r"^\s*(```|~~~)", text):
            self.setCurrentBlockState(0 if in_code else 1)
            self.setFormat(0, len(text), self.f_code)
            return
        if in_code:
            self.setCurrentBlockState(1)
            self.setFormat(0, len(text), self.f_code)
            return
        self.setCurrentBlockState(0)
        if re.match(r"^#{1,6}\s", text):
            self.setFormat(0, len(text), self.f_head)
            return
        if text.lstrip().startswith(">"):
            self.setFormat(0, len(text), self.f_quote)
            return
        for rx, f in self.rules:
            for m in rx.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), f)
        for m in re.finditer(r"\[\[[^\[\]\n]+\]\]", text):
            self.setFormat(m.start(), m.end() - m.start(), self.f_wiki)


FOLD_W = 16  # gutter column for the ▸/▾ section markers


class _FoldMark(QTextBlockUserData):
    """Stored on a heading block; `collapsed` hides the section below it."""

    def __init__(self):
        super().__init__()
        self.collapsed = False


class LineNumbers(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.number_width(), 0)

    def paintEvent(self, ev):
        self.editor.paint_numbers(ev)

    def mousePressEvent(self, ev):
        pos = ev.position().toPoint()
        if pos.x() < FOLD_W:
            cur = self.editor.cursorForPosition(self.editor.viewport().mapFromGlobal(self.mapToGlobal(pos)))
            if cur.blockNumber() in self.editor.heads:
                self.editor.toggle_fold(cur.blockNumber())
                return
        super().mousePressEvent(ev)


class SymbolDialog(QDialog):
    """Searchable grid of emoji and UTF-8 special characters; `chosen` is set on pick."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Insert emoji / special character")
        self.resize(640, 480)
        self.chosen = None
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search by name, e.g. heart, arrow, euro", clearButtonEnabled=True)
        self.search.setAccessibleName("Search symbols")
        self.cat = QComboBox()
        self.cat.addItem("All categories", None)
        for name, _ in CATEGORIES:
            self.cat.addItem(name, name)
        row.addWidget(self.search, 1)
        row.addWidget(self.cat)
        lay.addLayout(row)
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setMovement(QListWidget.Movement.Static)
        self.grid.setGridSize(QSize(52, 52))
        self.grid.setUniformItemSizes(True)
        font = self.grid.font()
        font.setPointSize(18)
        self.grid.setFont(font)
        lay.addWidget(self.grid, 1)
        self.hint = QLabel()
        self.hint.setEnabled(False)
        lay.addWidget(self.hint)
        self.search.textChanged.connect(self.fill)
        self.search.returnPressed.connect(self.pick_first)
        self.cat.currentIndexChanged.connect(self.fill)
        self.grid.itemActivated.connect(self.pick)
        self.fill()
        self.search.setFocus()

    def fill(self):
        items = filter_symbols(self.search.text(), self.cat.currentData())
        self.grid.clear()
        for char, name, _ in items:
            it = QListWidgetItem(char)
            it.setToolTip(f"{char}  {name}")
            self.grid.addItem(it)
        self.hint.setText(f"{len(items)} symbols · double-click or Enter to insert")

    def pick_first(self):
        if self.grid.count():
            self.grid.setCurrentRow(0)
            self.pick(self.grid.currentItem())

    def pick(self, item):
        if item is not None:
            self.chosen = item.text()
            self.accept()


class Editor(QPlainTextEdit):
    attach_requested = Signal(list, int)  # [(name, mime, bytes)], cursor position
    save_requested = Signal()
    find_requested = Signal()
    folds_changed = Signal()

    def __init__(self):
        super().__init__()
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setTabStopDistance(2 * self.fontMetrics().horizontalAdvance(" "))
        self.numbers = LineNumbers(self)
        self.heads: dict[int, int] = {}  # line -> level of H1-H4 headings
        self.collapsed: set[int] = set()  # lines of collapsed headings
        self.blockCountChanged.connect(self.update_margin)
        self.updateRequest.connect(self.update_numbers)
        self.textChanged.connect(self.refresh_folds)
        self.update_margin()
        self.highlighter = MarkdownHighlighter(self.document())
        self.set_zoom(1.0)

    def set_zoom(self, u: float):
        f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        f.setPointSizeF(max(6.0, 10.5 * u))
        self.setFont(f)
        self.setTabStopDistance(2 * self.fontMetrics().horizontalAdvance(" "))
        self.update_margin()

    # line numbers
    def number_width(self):
        return FOLD_W + 12 + self.fontMetrics().horizontalAdvance("9") * len(str(max(1, self.blockCount())))

    def update_margin(self):
        self.setViewportMargins(self.number_width(), 0, 0, 0)

    def update_numbers(self, rect, dy):
        if dy:
            self.numbers.scroll(0, dy)
        else:
            self.numbers.update(0, rect.y(), self.numbers.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self.update_margin()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        cr = self.contentsRect()
        self.numbers.setGeometry(QRect(cr.left(), cr.top(), self.number_width(), cr.height()))

    def paint_numbers(self, ev):
        p = QPainter(self.numbers)
        pal = self.palette()
        p.fillRect(ev.rect(), pal.alternateBase().color())
        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        h = self.fontMetrics().height()
        while block.isValid() and top <= ev.rect().bottom():
            n = block.blockNumber()
            if block.isVisible() and bottom >= ev.rect().top():
                if n in self.heads:
                    p.setPen(pal.link().color())
                    mark = "\u25b8" if n in self.collapsed else "\u25be"
                    p.drawText(0, top, FOLD_W, h, Qt.AlignmentFlag.AlignCenter, mark)
                p.setPen(pal.placeholderText().color())
                p.drawText(0, top, self.numbers.width() - 6, h, Qt.AlignmentFlag.AlignRight, str(n + 1))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())

    # folding: H1-H4 sections can be collapsed from the gutter or the preview
    def refresh_folds(self):
        doc = self.document()
        lines = self.toPlainText().split("\n")
        self.heads = folding.headings(lines)
        marked = {}
        b = doc.begin()
        while b.isValid():
            d = b.userData()
            if isinstance(d, _FoldMark) and d.collapsed:
                marked[b.blockNumber()] = d
            b = b.next()
        cur = self.textCursor().blockNumber()
        for i, d in list(marked.items()):
            # a heading that is no longer one, or a section the cursor was pushed into (e.g. Enter
            # at the end of a collapsed heading), gets expanded
            if i not in self.heads or i < cur < folding.section_end(self.heads, i, len(lines)):
                d.collapsed = False
                del marked[i]
        self.collapsed = set(marked)
        hidden = folding.hidden_lines(lines, self.heads, self.collapsed)
        doc_changed = False
        b = doc.begin()
        while b.isValid():
            vis = b.blockNumber() not in hidden
            if b.isVisible() != vis:
                b.setVisible(vis)
                doc_changed = True
            b = b.next()
        if doc_changed:
            doc.markContentsDirty(0, doc.characterCount())
            self.viewport().update()
            self.numbers.update()

    def toggle_fold(self, line: int):
        block = self.document().findBlockByNumber(line)
        if not block.isValid() or line not in self.heads:
            return
        d = block.userData()
        if not isinstance(d, _FoldMark):
            d = _FoldMark()
            block.setUserData(d)
        d.collapsed = not d.collapsed
        if d.collapsed:
            # keep the cursor visible: move it onto the heading if it sits inside the section
            cur = self.textCursor().blockNumber()
            if line < cur < folding.section_end(self.heads, line, self.document().blockCount()):
                self.setTextCursor(QTextCursor(block))
        self.refresh_folds()
        self.folds_changed.emit()

    # keys
    def keyPressEvent(self, ev):
        k, mods = ev.key(), ev.modifiers()
        ctrl = bool(mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier))
        if ctrl and k == Qt.Key.Key_S:
            self.save_requested.emit()
            return
        if ctrl and k == Qt.Key.Key_F:
            self.find_requested.emit()
            return
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not ctrl:
            if self.continue_list():
                return
        if k == Qt.Key.Key_Tab and not ctrl:
            self.indent(1)
            return
        if k == Qt.Key.Key_Backtab:
            self.indent(-1)
            return
        super().keyPressEvent(ev)

    def continue_list(self) -> bool:
        c = self.textCursor()
        if c.hasSelection():
            return False
        line = c.block().text()
        m = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(\[[ xX]\]\s+)?(.*)$", line)
        if not m or c.positionInBlock() < len(line):
            return False
        indent, mark, box, rest = m.groups()
        c.beginEditBlock()
        if not rest and not box:  # empty item ends the list
            c.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
            c.removeSelectedText()
        else:
            if mark[0].isdigit():
                mark = str(int(mark[:-1]) + 1) + mark[-1]
            c.insertText("\n" + indent + mark + " " + ("[ ] " if box else ""))
        c.endEditBlock()
        self.setTextCursor(c)
        return True

    def indent(self, direction: int):
        c = self.textCursor()
        if direction > 0 and not c.hasSelection():
            c.insertText("  ")
            return
        doc = self.document()
        start = doc.findBlock(c.selectionStart())
        end = doc.findBlock(c.selectionEnd())
        if end.position() == c.selectionEnd() and end != start:
            end = end.previous()
        c.beginEditBlock()
        b = start
        while b.isValid():
            bc = QTextCursor(b)
            if direction > 0:
                bc.insertText("  ")
            else:
                t = b.text()
                n = min(2, len(t) - len(t.lstrip(" ")))
                bc.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, n)
                bc.removeSelectedText()
            if b == end:
                break
            b = b.next()
        c.endEditBlock()

    # attachments
    def canInsertFromMimeData(self, src):
        return src.hasUrls() or src.hasImage() or super().canInsertFromMimeData(src)

    def insertFromMimeData(self, src):
        files = []
        if not src.text().strip() or (src.hasUrls() and all(u.isLocalFile() for u in src.urls())):
            for u in src.urls():
                if u.isLocalFile() and Path(u.toLocalFile()).is_file():
                    p = Path(u.toLocalFile())
                    files.append((p.name, mimetypes.guess_type(p.name)[0] or "", p.read_bytes()))
            if not files and src.hasImage() and not src.text().strip():
                img = src.imageData()
                if isinstance(img, QImage) and not img.isNull():
                    ba = QByteArray()
                    buf = QBuffer(ba)
                    buf.open(QBuffer.OpenModeFlag.WriteOnly)
                    img.save(buf, "PNG")
                    files.append(("", "image/png", bytes(ba)))
        if files:
            self.attach_requested.emit(files, self.textCursor().position())
        else:
            super().insertFromMimeData(src)


# -------------------------------------------------------------------- main window

class FileTree(QTreeWidget):
    """Files tree that reports drops instead of moving items itself."""
    dropped = Signal(object, object)  # dragged item, target item
    navigated = Signal(object)  # current item after an Up/Down key press
    delete_requested = Signal(object)  # current item after a Delete key press

    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)

    def keyPressEvent(self, ev):
        super().keyPressEvent(ev)
        if ev.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.navigated.emit(self.currentItem())
        elif ev.key() == Qt.Key.Key_Delete:
            self.delete_requested.emit(self.currentItem())

    def dropEvent(self, e):
        src = self.currentItem()
        target = self.itemAt(e.position().toPoint())
        e.ignore()
        if src is not None and target is not None:
            self.dropped.emit(src, target)


class FavTree(QTreeWidget):
    """Favorites tree that reports reorder drops instead of moving items itself."""
    reordered = Signal(object, object, bool)  # dragged item, target item, insert after target

    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)

    def dropEvent(self, e):
        src = self.currentItem()
        target = self.itemAt(e.position().toPoint())
        after = self.dropIndicatorPosition() == QAbstractItemView.DropIndicatorPosition.BelowItem
        e.ignore()
        if src is not None and target is not None and src is not target:
            self.reordered.emit(src, target, after)


class PreviewBrowser(QTextBrowser):
    """Preview that scales diagrams to the window width and can copy them to the clipboard."""

    diagram_sizes: dict = {}

    def fit_diagrams(self):
        doc = self.document()
        previewfx.fit_diagrams(doc, self.viewport().width() - 2 * round(doc.documentMargin()),
                               getattr(self, "diagram_sizes", None))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_diagrams()

    def diagram_at(self, pos) -> str | None:
        c = self.cursorForPosition(pos)
        marker = f"/{diagrams.DIAGRAM_DIR}/"
        for p in (c.position() - 1, c.position()):
            it = c.block().begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.position() <= p < frag.position() + frag.length() \
                        and frag.charFormat().isImageFormat():
                    name = frag.charFormat().toImageFormat().name()
                    return name if marker in name else None
                it += 1
        return None

    def copy_diagram(self, name: str):
        path = QUrl(name).toLocalFile()
        reader = QImageReader(path)
        if path.endswith(".svg"):  # rasterise vectors at twice their size for crisp pasting
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(QSize(size.width() * 2, size.height() * 2))
        img = reader.read()
        if img.isNull():
            self.window().toast("Could not copy the diagram")
            return
        mime = QMimeData()
        mime.setImageData(img)
        if path.endswith(".svg"):
            mime.setData("image/svg+xml", QByteArray(Path(path).read_bytes()))
        QApplication.clipboard().setMimeData(mime)
        self.window().toast("Diagram copied to clipboard")

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu(event.pos())
        name = self.diagram_at(event.pos())
        if name:
            menu.addSeparator()
            act = menu.addAction("Copy diagram")
            act.triggered.connect(lambda *_: self.copy_diagram(name))
        menu.exec(event.globalPos())


class _CenteredInputDialog(QInputDialog):
    """QInputDialog that centers itself over its owner window after the window manager has shown it."""

    def __init__(self, owner: QWidget):
        super().__init__(owner)
        self._owner = owner
        self.setMinimumSize(640, 320)
        self.resize(640, 320)

    def showEvent(self, event):
        super().showEvent(event)
        frame = self.frameGeometry()
        frame.moveCenter(self._owner.frameGeometry().center())
        self.move(frame.topLeft())


class MainWindow(QMainWindow):
    diagram_done = Signal()
    sync_done = Signal(str, bool)

    def __init__(self, store: core.Store):
        super().__init__()
        self.store = store
        self._diag_pending: set = set()
        self._diag_failed: dict = {}
        self.diagram_done.connect(self.on_diagram_done)
        self.settings = QSettings("nb-pyui", "nb-pyui")
        self.items: list[dict] = []
        self.notebooks: list[str] = []
        self.cur: dict | None = None
        self.password: str | None = None
        self.passwords: dict[str, str] = {}
        self.last_password: str | None = None
        self.mtime: str | None = None
        self.dirty = False
        self.loading = False
        self.auto_blocked = False
        self.history: list[tuple[str, str]] = []
        self.hpos = -1
        self.context = {"nb": "", "folder": ""}
        self.expanded: set[str] = set(self.setting("open", [], list))
        self.search_res: dict | None = None
        self.tab_before_search = 0
        self.recent_count = max(1, int(config.get("view", "recent_count")))
        self.name_mode = self.setting("nameMode", config.get("view", "name_mode"), str)
        self.fav_sort = self.setting("favSort", config.get("view", "favorites_sort"), str)
        self.fav_closed: set[str] = set(self.setting("favClosed", [], list))
        self.ask_name = self.setting("askName", True, bool)
        self.zoom = float(self.setting("ui", 1.0, float))

        self.setWindowTitle("nb")
        self.resize(1280, 800)
        self.build_ui()
        self.autosave_timer = QTimer(self, singleShot=True, interval=AUTOSAVE_MS)
        self.autosave_timer.timeout.connect(lambda: self.save(auto=True))
        self.preview_timer = QTimer(self, singleShot=True, interval=180)
        self.preview_timer.timeout.connect(self.render_preview)
        self.search_timer = QTimer(self, singleShot=True, interval=250)
        self.search_timer.timeout.connect(self.run_search)
        self.apply_zoom()
        self.reload_tree(initial=True)
        self.set_mode(self.setting("mode", "split", str))
        self.update_actions()

    # --- settings
    def setting(self, key, default, typ=None):
        v = self.settings.value(key, default)
        if typ is bool:
            return v if isinstance(v, bool) else str(v).lower() == "true"
        if typ is list:
            return [] if v in (None, "") else (v if isinstance(v, list) else [v])
        if typ is float:
            try:
                return float(v)
            except (TypeError, ValueError):
                return default
        return v

    def put(self, key, value):
        self.settings.setValue(key, value)

    # --- ui construction
    def build_ui(self):
        split = QSplitter()
        self.setCentralWidget(split)

        side = QWidget()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(6, 6, 6, 6)
        top = QHBoxLayout()
        title = QLabel("<b>nb</b>")
        self.root_label = QLabel(str(self.store.root).replace(str(Path.home()), "~"))
        self.root_label.setEnabled(False)
        self.root_label.setToolTip(str(self.store.root))
        top.addWidget(title)
        top.addWidget(self.root_label, 1)
        for text, tip, fn in (("A−", "Smaller text", lambda: self.step_zoom(-1)),
                              ("A+", "Larger text", lambda: self.step_zoom(1)),
                              ("↻", "Reload the notebook list", lambda: self.reload_tree())):
            b = QToolButton(text=text, toolTip=tip)
            b.clicked.connect(fn)
            top.addWidget(b)
        sl.addLayout(top)
        self.filter = QLineEdit(placeholderText="Search all notes (full text)", clearButtonEnabled=True)
        self.filter.setAccessibleName("Full-text search")
        self.filter.textChanged.connect(lambda _: self.search_timer.start())
        self.filter.returnPressed.connect(self.run_search)
        sl.addWidget(self.filter)
        row = QHBoxLayout()
        for text, kind in (("＋ Page", "page"), ("＋ Task", "todo"), ("＋ Folder", "folder")):
            b = QPushButton(text, toolTip={"page": "New page (Ctrl+N)", "todo": "New task (Ctrl+Shift+N)"}.get(kind, ""))
            b.clicked.connect(lambda _=False, k=kind: self.new_item(k))
            row.addWidget(b)
        sl.addLayout(row)
        self.ctx_label = QLabel()
        self.ctx_label.setEnabled(False)
        sl.addWidget(self.ctx_label)

        self.tabs = QTabWidget()
        self.recent = self.make_tree()
        self.files = self.make_tree(files=True)
        self.favs = self.make_tree(favs=True)
        self.tasks = self.make_tree()
        self.tabs.addTab(self.recent, "Recent")
        self.tabs.addTab(self.files, "Files")
        self.tabs.addTab(self.favs, "Favorites")
        self.tabs.addTab(self.tasks, "Tasks")
        self.tabs.setCurrentIndex(["recent", "files", "favorites", "tasks"].index(config.get("view", "start_tab")))
        show = QHBoxLayout()
        show.addWidget(QLabel("Show"))
        self.name_combo = QComboBox()
        self.name_combo.addItem("Title", "title")
        self.name_combo.addItem("File name", "file")
        self.name_combo.setCurrentIndex(0 if self.name_mode == "title" else 1)
        self.name_combo.currentIndexChanged.connect(self.on_name_mode)
        show.addWidget(self.name_combo, 1)
        self.sort_combo = QComboBox()
        for label, v in (("Manual", "manual"), ("Name", "title"), ("Last modified", "modified")):
            self.sort_combo.addItem("Favorites: " + label, v)
        self.sort_combo.setCurrentIndex(max(0, self.sort_combo.findData(self.fav_sort)))
        self.sort_combo.currentIndexChanged.connect(self.on_fav_sort)
        show.addWidget(self.sort_combo, 1)
        sl.addLayout(show)
        sl.addWidget(self.tabs, 1)
        split.addWidget(side)

        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(6, 6, 6, 6)
        bar = QHBoxLayout()
        self.b_back = QToolButton(text="←", toolTip="Back to the previous page")
        self.b_fwd = QToolButton(text="→", toolTip="Forward")
        self.b_back.clicked.connect(lambda: self.history_go(-1))
        self.b_fwd.clicked.connect(lambda: self.history_go(1))
        self.dot = QLabel("●")
        self.dot.setToolTip("Unsaved changes")
        self.dot.setStyleSheet("color:#9a4d00")
        self.dot.hide()
        self.path_label = QLabel("No page selected")
        self.path_label.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.status = QLabel()
        self.status.setEnabled(False)
        self.b_reload = QToolButton(text="↻", toolTip="Reload this page from disk (Ctrl+R / F5)")
        self.b_reload.clicked.connect(self.reload_page)
        self.b_rename = QToolButton(text="✎", toolTip="Rename this file (F2)")
        self.b_rename.clicked.connect(self.rename_current)
        self.b_ext = QToolButton(text="⌨", toolTip="Edit with system editor (Ctrl+E); reloads when it closes")
        self.b_ext.clicked.connect(self.edit_external)
        self.ext_proc = None
        self.b_sync = QToolButton(text="⇅", toolTip="Git sync: commit, pull --rebase and push this notebook (Ctrl+Shift+S)")
        self.b_sync.clicked.connect(self.git_sync)
        self.sync_done.connect(self.on_sync_done)
        self.b_help = QToolButton(text="?", toolTip="Keyboard shortcuts (F1)")
        self.b_help.clicked.connect(self.show_shortcuts)
        self.b_export = QToolButton(text="⇩", toolTip="Export this page")
        self.b_export.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.export_menu = QMenu(self)
        self.export_menu.aboutToShow.connect(self.fill_export_menu)
        self.b_export.setMenu(self.export_menu)
        for w in (self.b_back, self.b_fwd, self.dot):
            bar.addWidget(w)
        bar.addWidget(self.path_label, 1)
        for w in (self.status, self.b_sync, self.b_reload, self.b_ext, self.b_rename, self.b_export, self.b_help):
            bar.addWidget(w)
        ml.addLayout(bar)

        bar2 = QHBoxLayout()
        self.mode_btns = {}
        for text, m in (("Editor", "edit"), ("Split", "split"), ("Preview", "view")):
            b = QPushButton(text, checkable=True, autoExclusive=True)
            b.setToolTip("Toggle preview: Ctrl+Shift+P")
            b.clicked.connect(lambda _=False, mm=m: self.set_mode(mm))
            self.mode_btns[m] = b
            bar2.addWidget(b)
        bar2.addStretch(1)
        self.auto_box = QCheckBox("Auto-save", toolTip="Save automatically shortly after you stop typing")
        self.auto_box.setChecked(self.setting("auto", True, bool))
        self.auto_box.toggled.connect(self.on_auto)
        bar2.addWidget(self.auto_box)
        self.b_find = QToolButton(text="🔍", toolTip="Find in page (Ctrl/Cmd+F)")
        self.b_find.clicked.connect(self.toggle_find)
        self.b_symbol = QToolButton(text="☺", toolTip="Insert emoji or special character (Ctrl+Shift+E)")
        self.b_symbol.clicked.connect(self.insert_symbol)
        self.b_attach = QToolButton(text="📎", toolTip="Attach a file or image (you can also paste or drop files into the editor)")
        self.b_attach.clicked.connect(self.attach_dialog)
        self.b_fav = QToolButton(text="☆", toolTip="Add to favorites")
        self.b_fav.clicked.connect(self.toggle_fav_current)
        self.b_save = QPushButton("Save", toolTip="Save (Ctrl+S)")
        self.b_save.clicked.connect(lambda: self.save())
        self.b_delete = QPushButton("Delete")
        self.b_delete.clicked.connect(self.delete_current)
        for w in (self.b_find, self.b_symbol, self.b_attach, self.b_fav, self.b_save, self.b_delete):
            bar2.addWidget(w)
        ml.addLayout(bar2)

        self.empty = QLabel("<b>Nothing open</b><br>Pick a page or task from the list, "
                            "or create one with Page or Task.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ml.addWidget(self.empty, 1)

        self.panes = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.find_bar = QWidget()
        fb = QHBoxLayout(self.find_bar)
        fb.setContentsMargins(0, 0, 0, 0)
        self.find_input = QLineEdit(placeholderText="Find in page", clearButtonEnabled=True)
        self.find_case = QToolButton(text="Aa", checkable=True, toolTip="Match case")
        self.find_re = QToolButton(text=".*", checkable=True, toolTip="Regular expression")
        self.find_case.setChecked(self.setting("findCase", False, bool))
        self.find_re.setChecked(self.setting("findRe", False, bool))
        self.find_count = QLabel()
        b_prev = QToolButton(text="↑", toolTip="Previous match (Shift+Enter)")
        b_next = QToolButton(text="↓", toolTip="Next match (Enter)")
        b_close = QToolButton(text="✕", toolTip="Close (Esc)")
        for w in (self.find_input, self.find_case, self.find_re, self.find_count, b_prev, b_next, b_close):
            fb.addWidget(w, 1 if w is self.find_input else 0)
        self.find_bar.hide()
        self.find_input.textChanged.connect(lambda _: self.update_find(jump=True))
        self.find_case.toggled.connect(lambda v: (self.put("findCase", v), self.update_find(jump=True)))
        self.find_re.toggled.connect(lambda v: (self.put("findRe", v), self.update_find(jump=True)))
        self.find_input.returnPressed.connect(lambda: self.find_step(1))
        b_next.clicked.connect(lambda: self.find_step(1))
        b_prev.clicked.connect(lambda: self.find_step(-1))
        b_close.clicked.connect(self.close_find)
        ll.addWidget(self.find_bar)
        self.editor = Editor()
        self.editor.textChanged.connect(self.on_text_changed)
        self.editor.attach_requested.connect(self.on_attach_requested)
        self.editor.save_requested.connect(lambda: self.save(force=True))
        self.editor.find_requested.connect(self.open_find)
        self.editor.verticalScrollBar().valueChanged.connect(self.sync_scroll)
        ll.addWidget(self.editor, 1)
        self.panes.addWidget(left)
        self.preview = PreviewBrowser()
        self.preview.setOpenLinks(False)
        self.preview.setOpenExternalLinks(False)
        self.preview.anchorClicked.connect(self.on_anchor)
        self.editor.folds_changed.connect(self.render_preview)
        self.panes.addWidget(self.preview)
        self.panes.setSizes([600, 600])
        ml.addWidget(self.panes, 1)
        split.addWidget(main)
        split.setSizes([320, 960])
        split.setStretchFactor(1, 1)

        QShortcut(QKeySequence("Ctrl+Shift+T"), self, self.cycle_theme)
        QShortcut(QKeySequence("F2"), self, self.rename_current)
        QShortcut(QKeySequence("F3"), self, lambda: self.find_step(1, open_=True))
        QShortcut(QKeySequence("Shift+F3"), self, lambda: self.find_step(-1, open_=True))
        QShortcut(QKeySequence("Ctrl+G"), self, lambda: self.find_step(1, open_=True))
        QShortcut(QKeySequence("Ctrl+Shift+G"), self, lambda: self.find_step(-1, open_=True))
        QShortcut(QKeySequence("Ctrl+S"), self, lambda: self.save(force=True))
        QShortcut(QKeySequence("Ctrl+E"), self, self.edit_external)
        QShortcut(QKeySequence("F1"), self, self.show_shortcuts)
        QShortcut(QKeySequence("Ctrl+Shift+S"), self, self.git_sync)
        QShortcut(QKeySequence("Ctrl+Shift+P"), self, lambda: self.set_mode("split" if self.mode == "edit" else "edit"))
        QShortcut(QKeySequence("Ctrl+R"), self, self.reload_page)
        QShortcut(QKeySequence("F5"), self, self.reload_page)
        QShortcut(QKeySequence("Ctrl+N"), self, lambda: self.new_item("page"))
        QShortcut(QKeySequence("Ctrl+Shift+N"), self, lambda: self.new_item("todo"))
        QShortcut(QKeySequence("Ctrl+Shift+X"), self, self.toggle_checkbox_line)
        QShortcut(QKeySequence("Ctrl+Shift+E"), self, self.insert_symbol)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self.find_input, self.close_find)
        QShortcut(QKeySequence("Ctrl+="), self, lambda: self.step_zoom(1))
        QShortcut(QKeySequence("Ctrl+-"), self, lambda: self.step_zoom(-1))
        QShortcut(QKeySequence("Alt+Left"), self, lambda: self.history_go(-1))
        QShortcut(QKeySequence("Alt+Right"), self, lambda: self.history_go(1))
        QApplication.instance().applicationStateChanged.connect(
            lambda s: s == Qt.ApplicationState.ApplicationActive and self.reload_tree())

    def make_tree(self, files=False, favs=False) -> QTreeWidget:
        t = FileTree() if files else FavTree() if favs else QTreeWidget()
        if files:
            t.dropped.connect(self.on_drop)
            t.navigated.connect(self.on_file_navigated)
            t.delete_requested.connect(self.on_file_delete_requested)
        if favs:
            t.reordered.connect(self.on_fav_drop)
        t.setHeaderHidden(True)
        t.setUniformRowHeights(True)
        t.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        t.customContextMenuRequested.connect(lambda pos, tt=t: self.tree_menu(tt, pos))
        t.itemClicked.connect(self.on_item_clicked)
        t.itemActivated.connect(self.on_item_clicked)
        t.itemExpanded.connect(lambda it: self.on_expand(it, True))
        t.itemCollapsed.connect(lambda it: self.on_expand(it, False))
        return t

    # --- helpers
    def toast(self, msg: str, ms: int = 2500):
        self.statusBar().showMessage(msg, ms)

    def error(self, e: Exception):
        self.toast(str(e) or e.__class__.__name__, 6000)

    def input_dialog(self, title: str, label: str, text: str = "", *, items: list[str] | None = None,
                     editable: bool = False, password: bool = False) -> tuple[str, bool]:
        """Show a QInputDialog centered over the app window, large enough to read comfortably."""
        dlg = _CenteredInputDialog(self)
        dlg.setWindowTitle(title)
        dlg.setLabelText(label)
        if items is None:
            dlg.setInputMode(QInputDialog.InputMode.TextInput)
            dlg.setTextValue(text)
            if password:
                dlg.setTextEchoMode(QLineEdit.EchoMode.Password)
        else:
            dlg.setInputMode(QInputDialog.InputMode.TextInput)
            dlg.setComboBoxItems(items)
            dlg.setComboBoxEditable(editable)
            dlg.setTextValue(text or ("" if editable else (items[0] if items else "")))
        ok = dlg.exec() == QDialog.DialogCode.Accepted
        return dlg.textValue(), ok

    def display(self, it: dict) -> str:
        return it["title"] if self.name_mode == "title" and it.get("title") else it["name"]

    def icon_text(self, it: dict) -> str:
        if it["type"] == "folder":
            return "📁"
        if it.get("enc"):
            return "🔒"
        if it["type"] == "todo":
            return "☑" if it["done"] else "☐"
        return "📄"

    def find_item(self, nb, path):
        return next((i for i in self.items if i["nb"] == nb and i["path"] == path), None)

    def update_context_label(self):
        if self.context["nb"]:
            f = self.context["folder"]
            self.ctx_label.setText(f"New items go to {self.context['nb']}:{f + '/' if f else ''}")
        else:
            self.ctx_label.setText("")

    # --- tree population
    def reload_tree(self, initial=False):
        try:
            self.notebooks = self.store.notebooks()
            self.items = self.store.all_items()
        except Exception as e:
            self.error(e)
            return
        if initial:
            cur = self.store.current()
            nb = cur if cur in self.notebooks else (self.notebooks[0] if self.notebooks else "")
            self.context = {"nb": nb, "folder": ""}
            if nb:
                self.expanded.add(nb)
        elif self.context["nb"] not in self.notebooks:
            self.context = {"nb": self.notebooks[0] if self.notebooks else "", "folder": ""}
        self.update_context_label()
        self.populate()
        self.update_fav_button()

    def populate(self):
        self.populate_recent()
        self.populate_files()
        self.populate_favs()
        self.populate_tasks()
        self.tabs.setTabText(2, f"Favorites ({sum(1 for i in self.items if i.get('fav'))})"
                             if any(i.get("fav") for i in self.items) else "Favorites")

    def populate_tasks(self):
        t = self.tasks
        t.clear()
        vis = self.visible_paths()
        tasks = [i for i in self.items if i["type"] == "todo"
                 and (vis is None or f"{i['nb']}:{i['path']}" in vis)]
        tasks.sort(key=lambda i: (i["done"], -i["mtime"], i["path"]))
        open_n = sum(1 for i in tasks if not i["done"])
        self.tabs.setTabText(3, f"Tasks ({open_n})" if open_n else "Tasks")
        if not tasks:
            t.addTopLevelItem(QTreeWidgetItem(["No tasks." if vis is None else "No matches."]))
            return
        for it in tasks:
            t.addTopLevelItem(self.make_item(it, secondary=True))

    def visible_paths(self):
        return set(self.search_res["paths"]) if self.search_res else None

    def make_item(self, it, secondary=False, time=False) -> QTreeWidgetItem:
        text = f"{self.icon_text(it)} {self.display(it)}"
        if it.get("fav"):
            text += " ★"
        if secondary:
            text += f"   {it['nb']}:{it['path']}"
        if time:
            text += f"   · {core.relative_time(it['mtime'])}"
        w = QTreeWidgetItem([text])
        w.setData(0, ROLE, it)
        w.setData(0, ROLE_KIND, "item")
        if it["type"] == "todo" and it["done"]:
            f = w.font(0)
            f.setStrikeOut(True)
            w.setFont(0, f)
        if time:
            w.setToolTip(0, datetime.fromtimestamp(it["mtime"]).strftime("%c"))
        if self.cur and self.cur["nb"] == it["nb"] and self.cur["path"] == it["path"]:
            f = w.font(0)
            f.setBold(True)
            w.setFont(0, f)
        return w

    def populate_recent(self):
        t = self.recent
        t.clear()
        vis = self.visible_paths()
        pages = [i for i in self.items if i["type"] != "folder"
                 and (vis is None or f"{i['nb']}:{i['path']}" in vis)]
        pages.sort(key=lambda i: (-i["mtime"], i["path"]))
        if not pages:
            t.addTopLevelItem(QTreeWidgetItem(["No pages yet." if vis is None else "No matches."]))
            return
        for it in pages[:self.recent_count]:
            t.addTopLevelItem(self.make_item(it, secondary=True, time=True))
        rest = len(pages) - self.recent_count
        if rest > 0:
            more = QTreeWidgetItem([f"Show more ({rest} more)"])
            more.setData(0, ROLE_KIND, "more")
            t.addTopLevelItem(more)

    def populate_files(self):
        t = self.files
        t.blockSignals(True)
        t.clear()
        if self.search_res is not None:
            self.populate_search_results()
            t.blockSignals(False)
            return
        for nb in self.notebooks:
            root = QTreeWidgetItem([f"📓 {nb}"])
            f = root.font(0)
            f.setBold(True)
            root.setFont(0, f)
            root.setData(0, ROLE, {"nb": nb, "path": "", "type": "notebook", "name": nb})
            root.setData(0, ROLE_KIND, "notebook")
            t.addTopLevelItem(root)
            nodes = {"": root}
            by_parent: dict[str, list[dict]] = {}
            for it in self.items:
                if it["nb"] != nb:
                    continue
                parent = it["path"].rsplit("/", 1)[0] if "/" in it["path"] else ""
                by_parent.setdefault(parent, []).append(it)

            def fill(parent_path, parent_node):
                kids = by_parent.get(parent_path, [])
                folders = sorted((k for k in kids if k["type"] == "folder"), key=lambda k: k["name"].casefold())
                pages = sorted((k for k in kids if k["type"] != "folder"),
                               key=lambda k: self.display(k).casefold())
                for k in folders:
                    n = QTreeWidgetItem([f"📁 {k['name']}"])
                    n.setData(0, ROLE, k)
                    n.setData(0, ROLE_KIND, "folder")
                    parent_node.addChild(n)
                    nodes[k["path"]] = n
                    fill(k["path"], n)
                for k in pages:
                    parent_node.addChild(self.make_item(k))

            fill("", root)
            for path, n in [("", root)] + [(p, n) for p, n in nodes.items() if p]:
                key = nb if not path else f"{nb}:{path}"
                n.setExpanded(key in self.expanded)
        self.select_current_file()
        t.blockSignals(False)

    def select_current_file(self):
        """Re-select the open page after the tree was rebuilt so arrow keys continue from it."""
        if not self.cur:
            return
        it = QTreeWidgetItemIterator(self.files)
        while it.value():
            w = it.value()
            d = w.data(0, ROLE)
            if (w.data(0, ROLE_KIND) == "item" and d and d["nb"] == self.cur["nb"]
                    and d["path"] == self.cur["path"]):
                self.files.setCurrentItem(w)
                self.files.scrollToItem(w)
                return
            it += 1

    def populate_search_results(self):
        t, res = self.files, self.search_res
        n = res["total"]
        head = f"{n} file{'s' if n != 1 else ''} found" + (", showing the first 300" if res["truncated"] else "")
        if res.get("error"):
            head = res["error"]
        t.addTopLevelItem(QTreeWidgetItem([head]))
        if not res["results"] and not res.get("error"):
            t.addTopLevelItem(QTreeWidgetItem(["No file contains all of these words."]))
        has_enc = False
        for r in res["results"]:
            has_enc |= r["enc"]
            w = self.make_item(r, secondary=True)
            w.setData(0, ROLE_LINE, r["snippets"][0]["line"] if r["snippets"] else 0)
            for s in r["snippets"]:
                c = QTreeWidgetItem([f"{s['line'] + 1:>5}  {s['text']}"])
                c.setData(0, ROLE, r)
                c.setData(0, ROLE_KIND, "item")
                c.setData(0, ROLE_LINE, s["line"])
                w.addChild(c)
            w.setExpanded(True)
            t.addTopLevelItem(w)
        if has_enc:
            t.addTopLevelItem(QTreeWidgetItem(["🔒 Encrypted pages can only be found by their name."]))

    def fav_groups(self):
        vis = self.visible_paths()
        favs = [i for i in self.items if i.get("fav") and (vis is None or f"{i['nb']}:{i['path']}" in vis)]
        groups: dict[str, list[dict]] = {}
        for i in favs:
            groups.setdefault(i["group"], []).append(i)
        for g, lst in groups.items():
            if self.fav_sort == "title":
                lst.sort(key=lambda i: self.display(i).casefold())
            elif self.fav_sort == "modified":
                lst.sort(key=lambda i: -i["mtime"])
            else:
                lst.sort(key=lambda i: (i["order"] is None, i["order"] or 0, self.display(i).casefold()))
        names = sorted((g for g in groups if g), key=str.casefold) + ([""] if "" in groups else [])
        return names, groups

    def populate_favs(self):
        t = self.favs
        t.blockSignals(True)
        t.clear()
        manual = self.fav_sort == "manual" and self.search_res is None
        t.setDragEnabled(manual)
        t.setAcceptDrops(manual)
        names, groups = self.fav_groups()
        if not names:
            msg = ("No favorites match the filter." if self.search_res is not None else
                   "No favorites yet. Use ☆ on a page in the Files tab or in the header.")
            t.addTopLevelItem(QTreeWidgetItem([msg]))
            t.blockSignals(False)
            return
        show_heads = len(names) > 1 or names[0] != ""
        for g in names:
            parent = t.invisibleRootItem()
            if show_heads:
                h = QTreeWidgetItem([f"{(g or 'No group').upper()}  ({len(groups[g])})"])
                h.setData(0, ROLE_KIND, "group")
                h.setData(0, ROLE, {"group": g})
                f = h.font(0)
                f.setBold(True)
                h.setFont(0, f)
                t.addTopLevelItem(h)
                parent = h
            for it in groups[g]:
                parent.addChild(self.make_item(it, secondary=True))
            if show_heads:
                parent.setExpanded(g not in self.fav_closed)
        t.blockSignals(False)

    def on_expand(self, it, open_):
        if it.treeWidget() is self.favs:
            g = (it.data(0, ROLE) or {}).get("group")
            if g is not None:
                (self.fav_closed.discard if open_ else self.fav_closed.add)(g)
                self.put("favClosed", sorted(self.fav_closed))
            return
        if it.treeWidget() is not self.files or self.search_res is not None:
            return
        d = it.data(0, ROLE)
        if not d or d["type"] not in ("notebook", "folder"):
            return
        key = d["nb"] if not d["path"] else f"{d['nb']}:{d['path']}"
        (self.expanded.add if open_ else self.expanded.discard)(key)
        self.put("open", sorted(self.expanded))

    def on_name_mode(self):
        self.name_mode = self.name_combo.currentData()
        self.put("nameMode", self.name_mode)
        self.populate()

    def on_fav_sort(self):
        self.fav_sort = self.sort_combo.currentData()
        self.put("favSort", self.fav_sort)
        self.populate_favs()

    def on_file_navigated(self, w: QTreeWidgetItem | None):
        if w is None or w.data(0, ROLE_KIND) != "item":
            return
        self.on_item_clicked(w)
        d = w.data(0, ROLE)
        if d and not (self.cur and self.cur["nb"] == d["nb"] and self.cur["path"] == d["path"]):
            # the page could not be opened (e.g. unsaved changes were not resolved): keep the selection on the open page
            self.select_current_file()

    def on_file_delete_requested(self, w: QTreeWidgetItem | None):
        if w is None or w.data(0, ROLE_KIND) not in ("item", "folder"):
            return
        d = w.data(0, ROLE)
        if not d:
            return
        nxt = self.next_file_after_delete(w, d)
        if self.delete_item(self.find_item(d["nb"], d["path"]) or d) and nxt:
            self.open_page(nxt["nb"], nxt["path"])

    def next_file_after_delete(self, w: QTreeWidgetItem, d: dict) -> dict | None:
        """Nearest visible file below the deleted entry (above if none), skipping anything inside it."""
        def doomed(x: QTreeWidgetItem) -> bool:
            xd = x.data(0, ROLE) or {}
            p = xd.get("path", "")
            return xd.get("nb") == d["nb"] and (p == d["path"] or p.startswith(d["path"] + "/"))

        def find(step):
            x = step(w)
            while x is not None and (x.data(0, ROLE_KIND) != "item" or doomed(x)):
                x = step(x)
            return x

        target = find(self.files.itemBelow) or find(self.files.itemAbove)
        return target.data(0, ROLE) if target else None

    def on_item_clicked(self, w: QTreeWidgetItem, _col=0):
        kind = w.data(0, ROLE_KIND)
        if kind == "more":
            self.recent_count += RECENT_STEP
            self.populate_recent()
            return
        d = w.data(0, ROLE)
        if kind in ("notebook", "folder"):
            self.context = {"nb": d["nb"], "folder": d["path"]}
            self.update_context_label()
            if w.treeWidget() is self.files:
                w.setExpanded(not w.isExpanded())
            return
        if kind != "item" or not d:
            return
        line = w.data(0, ROLE_LINE)
        if (self.cur and self.cur["nb"] == d["nb"] and self.cur["path"] == d["path"] and line is None):
            return
        if self.open_page(d["nb"], d["path"], line=line) and line is not None and self.search_res:
            self.jump_to_line(line)
            if self.mode != "view" and self.search_res["terms"]:
                self.open_find(text=self.search_res["terms"][0], focus=False)

    # --- context menus
    def tree_menu(self, tree, pos: QPoint):
        w = tree.itemAt(pos)
        if not w:
            return
        kind, d = w.data(0, ROLE_KIND), w.data(0, ROLE)
        m = QMenu(self)
        if kind in ("notebook", "folder"):
            m.addAction("New page here", lambda: self.new_item("page", d["nb"], d["path"]))
            m.addAction("New task here", lambda: self.new_item("todo", d["nb"], d["path"]))
            m.addAction("New folder here", lambda: self.new_item("folder", d["nb"], d["path"]))
            if kind == "folder":
                m.addSeparator()
                m.addAction("Rename…", lambda: self.rename_item(d))
                m.addAction("Move…", lambda: self.move_dialog(d))
                m.addAction("Delete…", lambda: self.delete_item(d))
        elif kind == "item" and d:
            it = self.find_item(d["nb"], d["path"]) or d
            m.addAction("Open", lambda: self.open_page(it["nb"], it["path"]))
            if it["type"] == "todo" and not it.get("enc"):
                m.addAction("Mark as open" if it["done"] else "Mark as done",
                            lambda: self.toggle_todo(it))
            if not it.get("enc"):
                m.addAction("Remove from favorites" if it.get("fav") else "Add to favorites",
                            lambda: self.set_favorite(it, not it.get("fav")))
            if it.get("fav"):
                m.addAction("Set group…", lambda: self.set_group(it))
                if tree is self.favs and self.fav_sort == "manual" and self.search_res is None:
                    m.addAction("Move up", lambda: self.move_fav(it, -1))
                    m.addAction("Move down", lambda: self.move_fav(it, 1))
            m.addSeparator()
            m.addAction("Rename…", lambda: self.rename_item(it))
            m.addAction("Move…", lambda: self.move_dialog(it))
            m.addAction("Delete…", lambda: self.delete_item(it))
        if m.actions():
            m.exec(tree.viewport().mapToGlobal(pos))

    # --- search
    def run_search(self):
        self.search_timer.stop()
        q = self.filter.text().strip()
        if not q:
            self.search_res = None
            if self.tabs.currentIndex() == 1 and self.tab_before_search == 0:
                self.tabs.setCurrentIndex(0)
            self.populate()
            return
        if self.search_res is None and self.tabs.currentIndex() == 0:
            self.tab_before_search = 0
            self.tabs.setCurrentIndex(1)
        try:
            self.search_res = self.store.search(q)
        except Exception as e:
            self.search_res = {"terms": [], "results": [], "paths": [], "total": 0,
                               "truncated": False, "error": str(e)}
        self.populate()

    # --- open / history
    def leave(self) -> bool:
        if not self.dirty:
            return True
        if self.auto_box.isChecked() and not self.auto_blocked:
            self.save(auto=True)
        if not self.dirty:
            return True
        r = QMessageBox.question(self, "nb", "Discard unsaved changes?")
        return r == QMessageBox.StandardButton.Yes

    def ask_password(self, name: str, note: str = "") -> str | None:
        text, ok = self.input_dialog(
            "🔒 Encrypted page", note or f"{name}: the password stays in this session until you quit", password=True)
        return text if ok else None

    def open_page(self, nb: str, path: str, line=None, hist=True) -> bool:
        if not self.leave():
            return False
        key = f"{nb}:{path}"
        enc = path.endswith(".enc")
        try:
            if enc:
                pw = self.passwords.get(key) or self.last_password
                note = ""
                while True:
                    if pw is None:
                        pw = self.ask_password(path.rsplit("/", 1)[-1], note)
                        if pw is None:
                            return False
                        if not pw:
                            note, pw = "Please enter the password.", None
                            continue
                    try:
                        text, mtime = self.store.decrypt(nb, path, pw)
                        break
                    except core.WrongPassword:
                        if self.passwords.get(key) == pw:
                            self.passwords.pop(key, None)
                        if self.last_password == pw:
                            self.last_password = None
                        note, pw = "Wrong password, try again.", None
                self.passwords[key] = pw
                self.last_password = pw
                self.password = pw
            else:
                text, mtime = self.store.read(nb, path)
                self.password = None
        except Exception as e:
            self.error(e)
            return False
        self.cur = {"nb": nb, "path": path}
        self.set_text(text)
        self.mtime = mtime
        self.set_dirty(False)
        self.status.setText("")
        self.auto_blocked = False
        if hist and (self.hpos < 0 or self.history[self.hpos] != (nb, path)):
            del self.history[self.hpos + 1:]
            self.history.append((nb, path))
            self.history = self.history[-100:]
            self.hpos = len(self.history) - 1
        self.context = {"nb": nb, "folder": path.rsplit("/", 1)[0] if "/" in path else ""}
        parts = path.split("/")[:-1]
        self.expanded.add(nb)
        for i in range(1, len(parts) + 1):
            self.expanded.add(f"{nb}:{'/'.join(parts[:i])}")
        self.update_context_label()
        self.update_actions()
        self.populate()
        self.render_preview()
        return True

    def set_text(self, text: str, keep_cursor=False):
        self.loading = True
        sb = self.editor.verticalScrollBar().value()
        pos = self.editor.textCursor().position()
        self.editor.setPlainText(text)
        self.editor.document().clearUndoRedoStacks()
        if keep_cursor:
            c = self.editor.textCursor()
            c.setPosition(min(pos, len(text)))
            self.editor.setTextCursor(c)
            self.editor.verticalScrollBar().setValue(sb)
        self.loading = False

    def history_go(self, d: int):
        i = self.hpos + d
        while 0 <= i < len(self.history):
            nb, p = self.history[i]
            if self.find_item(nb, p):
                if self.open_page(nb, p, hist=False):
                    self.hpos = i
                    self.update_actions()
                return
            i += d

    def jump_to_line(self, line: int):
        block = self.editor.document().findBlockByNumber(line)
        if block.isValid():
            c = QTextCursor(block)
            self.editor.setTextCursor(c)
            self.editor.centerCursor()

    # --- state / ui updates
    def update_actions(self):
        has = self.cur is not None
        for w in (self.b_reload, self.b_ext, self.b_rename, self.b_export, self.b_find, self.b_attach,
                  self.b_fav, self.b_delete):
            w.setEnabled(has)
        self.b_save.setEnabled(has and self.dirty)
        self.empty.setVisible(not has)
        self.panes.setVisible(has)
        self.b_back.setEnabled(any(self.find_item(*h) for h in self.history[:max(self.hpos, 0)]))
        self.b_fwd.setEnabled(any(self.find_item(*h) for h in self.history[self.hpos + 1:]))
        if has:
            self.path_label.setText(("🔒 " if self.cur["path"].endswith(".enc") else "")
                                    + f"{self.cur['nb']}:{self.cur['path']}")
        else:
            self.path_label.setText("No page selected")
        self.update_fav_button()
        self.update_title()

    def update_title(self):
        if self.cur:
            self.setWindowTitle(("● " if self.dirty else "") + f"{self.cur['path']} – nb")
        else:
            self.setWindowTitle("nb")

    def update_fav_button(self):
        it = self.cur and self.find_item(self.cur["nb"], self.cur["path"])
        fav = bool(it and it.get("fav"))
        self.b_fav.setText("★" if fav else "☆")
        self.b_fav.setToolTip("Remove from favorites" if fav else "Add to favorites")
        self.b_fav.setEnabled(bool(it) and not it.get("enc"))

    def set_dirty(self, v: bool):
        self.dirty = v
        self.dot.setVisible(v)
        self.b_save.setEnabled(v and self.cur is not None)
        self.update_title()
        if v:
            self.status.setText("Saving soon…" if self.auto_box.isChecked() and not self.auto_blocked
                                else "Unsaved changes")

    def set_mode(self, m: str):
        self.mode = m
        self.put("mode", m)
        self.mode_btns[m].setChecked(True)
        self.panes.widget(0).setVisible(m != "view")
        self.preview.setVisible(m != "edit")
        if m != "edit":
            self.render_preview()

    def on_auto(self, v: bool):
        self.put("auto", v)
        self.toast("Auto-save on" if v else "Auto-save off")
        self.auto_blocked = False
        if self.dirty:
            if v:
                self.autosave_timer.start()
            self.set_dirty(True)

    def on_text_changed(self):
        if self.loading or not self.cur:
            return
        self.set_dirty(True)
        if self.auto_box.isChecked() and not self.auto_blocked:
            self.autosave_timer.start()
        self.preview_timer.start()
        if self.find_bar.isVisible():
            QTimer.singleShot(250, lambda: self.update_find(jump=False))

    # --- save / reload
    def save(self, auto=False, force=False) -> bool:
        if not self.cur or (not self.dirty and not force):
            return True
        self.autosave_timer.stop()
        text = self.editor.toPlainText()
        self.status.setText("Saving…")
        try:
            self.mtime = self.store.write(self.cur["nb"], self.cur["path"], text, self.mtime,
                                          force=force, auto=auto, password=self.password)
        except core.Conflict:
            if auto:
                self.auto_blocked = True
                self.status.setText("Not saved: file changed on disk")
                self.toast("Auto-save paused: the file changed on disk. Press Save to resolve.", 6000)
                return False
            r = QMessageBox.question(self, "nb", "This file changed on disk. Overwrite it with your version?")
            if r == QMessageBox.StandardButton.Yes:
                return self.save(auto=False, force=True)
            self.status.setText("Unsaved changes")
            return False
        except Exception as e:
            self.status.setText("Save failed")
            self.error(e)
            return False
        self.auto_blocked = False
        if self.editor.toPlainText() != text:
            self.autosave_timer.start()
            return True
        self.set_dirty(False)
        self.status.setText("Saved")
        self.reload_tree()
        return True

    def reload_page(self):
        if not self.cur:
            return
        if self.dirty and QMessageBox.question(
                self, "nb", "Discard your unsaved changes and reload this page from disk?"
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            if self.cur["path"].endswith(".enc"):
                text, m = self.store.decrypt(self.cur["nb"], self.cur["path"], self.password or "")
            else:
                text, m = self.store.read(self.cur["nb"], self.cur["path"])
        except core.NbError as e:
            self.toast("This page no longer exists on disk" if e.status == 404 else str(e))
            return
        except Exception as e:
            self.error(e)
            return
        self.set_text(text, keep_cursor=True)
        self.mtime = m
        self.auto_blocked = False
        self.set_dirty(False)
        self.status.setText("Reloaded")
        self.render_preview()
        self.reload_tree()
        self.toast("Reloaded from disk")

    def show_shortcuts(self):
        rows = "".join(f"<tr><td><code>{k}</code>&nbsp;&nbsp;</td><td>{d}</td></tr>" for k, d in SHORTCUTS)
        QMessageBox.information(self, "Keyboard shortcuts", f"<table>{rows}</table>"
                                "<p>On macOS, Ctrl is Cmd for most shortcuts.</p>")

    def git_sync(self):
        nb = (self.cur or {}).get("nb") or self.context["nb"]
        if not nb or not self.b_sync.isEnabled():
            return
        if self.dirty and not self.save():
            return
        self.b_sync.setEnabled(False)
        self.toast(f"Syncing {nb}…", 60000)

        def work():
            try:
                self.sync_done.emit(self.store.sync(nb), True)
            except Exception as e:
                self.sync_done.emit(str(e) or e.__class__.__name__, False)
        threading.Thread(target=work, daemon=True).start()

    def on_sync_done(self, msg: str, ok: bool):
        self.b_sync.setEnabled(True)
        self.toast(msg if ok else f"Sync failed: {msg}", 2500 if ok else 8000)
        if ok:
            self.reload_tree()
            if self.cur and not self.dirty:
                self.reload_page()

    def edit_external(self):
        if not self.cur or self.ext_proc:
            return
        if self.cur["path"].endswith(".enc"):
            self.toast("Encrypted pages cannot be edited externally")
            return
        if self.dirty and not self.save():
            return
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nvim"
        argv = shlex.split(editor)
        gui = {"code", "subl", "gedit", "kate", "gvim", "mousepad", "xed", "pluma", "codium"}
        if Path(argv[0]).name not in gui and "--wait" not in argv and "-w" not in argv:
            argv = self.terminal_argv(argv)
        elif Path(argv[0]).name in ("code", "codium", "subl") and "--wait" not in argv and "-w" not in argv:
            argv.append("--wait")
        if not argv:
            self.toast("No terminal emulator found; set $VISUAL to a GUI editor")
            return
        path = str(self.store.resolve(self.cur["nb"], self.cur["path"]))
        proc = QProcess(self)
        proc.setProgram(argv[0])
        proc.setArguments(argv[1:] + [path])
        proc.finished.connect(lambda *_: self.external_done(proc))
        proc.errorOccurred.connect(lambda err: self.external_failed(proc, err))
        self.ext_proc = proc
        self.b_ext.setEnabled(False)
        self.status.setText("Editing externally…")
        proc.start()

    def terminal_argv(self, cmd: list[str]) -> list[str]:
        term = os.environ.get("TERMINAL")
        cands = ([shlex.split(term)] if term else []) + [
            [t] for t in ("x-terminal-emulator", "kitty", "alacritty", "wezterm", "foot", "gnome-terminal",
                          "konsole", "xfce4-terminal", "xterm")]
        for c in cands:
            if shutil.which(c[0]):
                sep = ["--"] if Path(c[0]).name == "gnome-terminal" else ["-e"]
                if Path(c[0]).name == "wezterm":
                    return c + ["start", "--"] + cmd
                return c + sep + cmd
        return []

    def external_failed(self, proc, err):
        if proc is self.ext_proc and err == QProcess.ProcessError.FailedToStart:
            self.ext_proc = None
            self.b_ext.setEnabled(self.cur is not None)
            self.status.setText("")
            self.toast("Could not start the editor")

    def external_done(self, proc):
        if proc is not self.ext_proc:
            return
        self.ext_proc = None
        self.b_ext.setEnabled(self.cur is not None)
        if self.cur:
            self.dirty = False
            self.reload_page()

    # --- preview
    def render_preview(self):
        if not self.cur or not self.preview.isVisible() and self.mode == "edit":
            return
        resolver = lambda t: core.resolve_wikilink(t, self.items, self.notebooks, self.cur["nb"])
        sizes: dict = {}
        md = export.preview_markdown(folding.preview_source(self.editor.toPlainText(), self.editor.collapsed),
                                     resolver, lambda k, i, src, o=None: self.diagram_for(k, i, src, opts=o), sizes)
        toc = folding.toc_markdown(self.editor.toPlainText(), self.editor.collapsed)
        if toc:
            md = f"{toc}\n\n---\n\n{md}"
        d = self.store.root / self.cur["nb"] / (self.cur["path"].rsplit("/", 1)[0] if "/" in self.cur["path"] else "")
        self.preview.document().setBaseUrl(QUrl.fromLocalFile(str(d) + "/"))
        sb = self.preview.verticalScrollBar().value()
        self.preview.diagram_sizes = sizes
        self.preview.setMarkdown(md)
        previewfx.decorate(self.preview.document(), is_dark())
        self.preview.fit_diagrams()
        if not previewfx.HAVE_PYGMENTS and "```" in md and not getattr(self, "_warned_pyg", False):
            self._warned_pyg = True
            self.status.setText("Code highlighting needs Pygments: pip install pygments")
        self.preview.verticalScrollBar().setValue(sb)
        self.sync_scroll()

    def cycle_theme(self):
        cur = self.settings.value("theme", "dark")
        nxt = THEMES[(THEMES.index(cur) + 1) % len(THEMES)] if cur in THEMES else "dark"
        self.settings.setValue("theme", nxt)
        apply_theme(QApplication.instance(), nxt)
        self.editor.highlighter.rebuild()
        self.editor.highlighter.rehighlight()
        self.render_preview()
        self.toast(f"Theme: {nxt} (Ctrl+Shift+T)")

    def diagram_for(self, kind, index, source, render=True, opts=None):
        """Return the cached image for a diagram block; start rendering in the background if missing."""
        if not self.cur or self.cur["path"].endswith(".enc"):
            return None  # never write decrypted content to disk
        if not diagrams.find_tool(kind):
            return ("error", f"⚠ {kind}: {' / '.join(diagrams.tool_names(kind))} not found in PATH")
        dark = is_dark()
        out = diagrams.target_path(self.store.root / self.cur["nb"], self.cur["path"], kind, index, source, dark,
                                    **(opts or {}))
        if out.exists():
            return out
        if render and out not in self._diag_pending and out not in self._diag_failed:
            self._diag_pending.add(out)

            def work():
                try:
                    diagrams.render(kind, source, out, dark, **(opts or {}))
                except RuntimeError as e:
                    self._diag_failed[out] = str(e)
                self._diag_pending.discard(out)
                self.diagram_done.emit()
            threading.Thread(target=work, daemon=True).start()
        if out in self._diag_failed:
            return ("error", f"⚠ {kind} failed: {self._diag_failed[out]}")
        return ("pending", f"⏳ rendering {kind} diagram…")

    def on_diagram_done(self):
        self.render_preview()

    def sync_scroll(self):
        if not self.cur or not self.preview.isVisible():
            return
        e = self.editor.verticalScrollBar()
        p = self.preview.verticalScrollBar()
        if e.maximum() <= 0:
            return
        p.setValue(round(e.value() / e.maximum() * p.maximum()))

    def on_anchor(self, url: QUrl):
        s = url.scheme()
        if s in ("wiki", "missing"):
            target = unquote(url.toString()[len(s) + 1:])
            if s == "wiki":
                it = core.resolve_wikilink(target, self.items, self.notebooks, self.cur["nb"])
                if it:
                    self.open_page(it["nb"], it["path"])
                return
            self.create_from_link(target)
        elif s == "tag":
            self.filter.setText("#" + unquote(url.toString()[4:]))
            self.run_search()
        elif s == "fold":
            self.editor.toggle_fold(int(url.toString()[5:]))
        elif s == "toc":
            self.preview.scrollToAnchor(f"toc-{url.toString()[4:]}")
        elif s in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)
        elif s == "file" or not s:
            base = self.store.root / self.cur["nb"]
            if s == "file":
                path = Path(url.toLocalFile())
            else:
                # a relative link left unresolved by Qt: resolve it against the current page's folder
                path = Path(unquote(url.path()))
                if not path.is_absolute():
                    folder = self.cur["path"].rsplit("/", 1)[0] if "/" in self.cur["path"] else ""
                    path = base / folder / path
            try:
                rel = path.resolve().relative_to(base.resolve()).as_posix()
            except ValueError:
                rel = None
            if rel and self.find_item(self.cur["nb"], rel):
                self.open_page(self.cur["nb"], rel)
            elif path.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def create_from_link(self, target: str):
        nb = self.cur["nb"]
        if ":" in target and target.split(":", 1)[0] in self.notebooks:
            nb, target = target.split(":", 1)
        target = target.lstrip("/")
        if QMessageBox.question(self, "nb", f'"{target}" does not exist yet. Create it as a new page?'
                                ) != QMessageBox.StandardButton.Yes:
            return
        if "/" in target:
            folder, name = target.rsplit("/", 1)
        else:
            folder = self.cur["path"].rsplit("/", 1)[0] if "/" in self.cur["path"] else ""
            name = target
        name = core.strip_ext(name)
        try:
            for i in range(1, len(folder.split("/")) + 1):
                sub = "/".join(folder.split("/")[:i])
                if folder and not (self.store.root / nb / sub).is_dir():
                    parent = "/".join(sub.split("/")[:-1])
                    self.store.create(nb, parent, "folder", sub.split("/")[-1])
            p = self.store.create(nb, folder, "page", name)
        except Exception as e:
            self.error(e)
            return
        self.reload_tree()
        self.open_page(nb, p)

    # --- create / delete / rename
    def new_item(self, kind: str, nb: str | None = None, folder: str | None = None):
        nb = nb if nb is not None else self.context["nb"]
        folder = folder if folder is not None else self.context["folder"]
        if not nb:
            self.toast("Create a notebook first")
            return
        label = {"page": "New page", "todo": "New task", "folder": "New folder"}[kind]
        text, ok = self.input_dialog(
            label, f"in {nb}:{folder + '/' if folder else ''}\n" +
            ("Folder name" if kind == "folder" else "Title"))
        if not ok or not text.strip():
            return
        if kind != "folder" and not self.leave():
            return
        try:
            p = self.store.create(nb, folder, kind, text)
        except Exception as e:
            self.error(e)
            return
        self.expanded.add(nb if not folder else f"{nb}:{folder}")
        if kind == "folder":
            self.expanded.add(f"{nb}:{p}")
            self.context = {"nb": nb, "folder": p}
            self.update_context_label()
            self.reload_tree()
            self.toast("Folder created")
        else:
            self.reload_tree()
            self.open_page(nb, p)

    def delete_item(self, it: dict) -> bool:
        what = "folder and everything in it" if it["type"] == "folder" else ("task" if it["type"] == "todo" else "page")
        if QMessageBox.question(
                self, "nb", f'Delete {what} "{it["nb"]}:{it["path"]}"? This cannot be undone from here '
                            f"(the notebook's git history keeps it).") != QMessageBox.StandardButton.Yes:
            return False
        try:
            self.store.delete(it["nb"], it["path"])
        except Exception as e:
            self.error(e)
            return False
        if self.cur and self.cur["nb"] == it["nb"] and (
                self.cur["path"] == it["path"] or self.cur["path"].startswith(it["path"] + "/")):
            self.cur = None
            self.set_text("")
            self.set_dirty(False)
            self.preview.clear()
        self.reload_tree()
        self.update_actions()
        self.toast("Deleted")
        return True

    def delete_current(self):
        if self.cur:
            self.delete_item(self.find_item(self.cur["nb"], self.cur["path"]) or
                             {"nb": self.cur["nb"], "path": self.cur["path"], "type": "page"})

    def rename_current(self):
        if self.cur and not (QApplication.activeModalWidget()):
            self.rename_item({"nb": self.cur["nb"], "path": self.cur["path"], "type": "page",
                              "name": self.cur["path"].rsplit("/", 1)[-1]})

    def rename_item(self, it: dict):
        old = it["name"] if "name" in it else it["path"].rsplit("/", 1)[-1]
        folder = it["path"].rsplit("/", 1)[0] + "/" if "/" in it["path"] else ""
        label = "Rename folder" if it["type"] == "folder" else "Rename file"
        text, ok = self.input_dialog(
            label, f"{it['nb']}:{folder}  (the file type is kept if you leave it out)\nNew name",
            text=old)
        text = text.strip()
        if not ok or not text or text == old:
            return
        if self.cur and self.cur["nb"] == it["nb"] and self.cur["path"] == it["path"]:
            if self.dirty and not self.save():
                return
        try:
            new = self.store.rename(it["nb"], it["path"], text)
        except Exception as e:
            self.error(e)
            return
        self.remap(it["nb"], it["path"], new)
        self.reload_tree()
        self.toast(f"Renamed to {new.rsplit('/', 1)[-1]}")

    def on_drop(self, src: QTreeWidgetItem, target: QTreeWidgetItem):
        if self.search_res is not None:
            return
        s, t = src.data(0, ROLE), target.data(0, ROLE)
        if not s or not t or src.data(0, ROLE_KIND) not in ("item", "folder") or not s["path"]:
            return
        # dropping on a page moves into that page's folder
        dest = t["path"] if target.data(0, ROLE_KIND) in ("folder", "notebook") \
            else (t["path"].rsplit("/", 1)[0] if "/" in t["path"] else "")
        if t["nb"] != s["nb"]:
            self.toast("Moving between notebooks is not supported")
            return
        self.move_to(s, dest)

    def move_dialog(self, it: dict):
        nb, path = it["nb"], it["path"]
        dests = [""] + sorted(i["path"] for i in self.items
                              if i["nb"] == nb and i["type"] == "folder"
                              and i["path"] != path and not i["path"].startswith(path + "/"))
        labels = [f"{nb}:/" if not d else f"{nb}:{d}" for d in dests]
        label, ok = self.input_dialog("Move", f"Move {nb}:{path} to folder", items=labels)
        if ok:
            self.move_to(it, dests[labels.index(label)])

    def move_to(self, s: dict, dest: str):
        if self.cur and self.cur["nb"] == s["nb"] and self.dirty and not self.save():
            return
        try:
            new = self.store.move(s["nb"], s["path"], dest)
        except Exception as e:
            self.error(e)
            return
        self.remap(s["nb"], s["path"], new)
        if dest:
            self.expanded.add(f"{s['nb']}:{dest}")
        else:
            self.expanded.add(s["nb"])
        self.reload_tree()
        self.toast(f"Moved to {s['nb']}:{dest or '/'}")

    def remap(self, nb, old, new):
        def m(p):
            if p == old:
                return new
            if p.startswith(old + "/"):
                return new + p[len(old):]
            return p
        if self.cur and self.cur["nb"] == nb:
            for k in [f"{nb}:{self.cur['path']}"]:
                if k in self.passwords:
                    self.passwords[f"{nb}:{m(self.cur['path'])}"] = self.passwords.pop(k)
            self.cur["path"] = m(self.cur["path"])
            self.update_actions()
            self.render_preview()
        self.history = [(n, m(p) if n == nb else p) for n, p in self.history]
        if self.context["nb"] == nb:
            self.context["folder"] = m(self.context["folder"])
        key = f"{nb}:"
        self.expanded = {(f"{nb}:{m(k[len(key):])}" if k.startswith(key) else k) for k in self.expanded}
        self.put("open", sorted(self.expanded))

    def toggle_todo(self, it: dict):
        is_cur = self.cur and self.cur["nb"] == it["nb"] and self.cur["path"] == it["path"]
        if is_cur and self.dirty and not self.save():
            return
        try:
            text, m = self.store.set_todo(it["nb"], it["path"], not it["done"])
        except Exception as e:
            self.error(e)
            return
        if is_cur:
            self.set_text(text, keep_cursor=True)
            self.mtime = m
            self.render_preview()
        self.reload_tree()

    def toggle_checkbox_line(self):
        """Toggle [ ] / [x] on the current editor line (Ctrl+Shift+X)."""
        c = self.editor.textCursor()
        line = c.block().text()
        m = re.search(r"\[([ xX])\]", line)
        if not m or not re.match(r"^\s*(?:>\s*)*(?:[-*+]|\d+[.)]|#)\s+\[", line):
            return
        c.setPosition(c.block().position() + m.start(1))
        c.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor)
        c.insertText(" " if m.group(1) in "xX" else "x")

    # --- favorites
    def meta(self, writes: list[tuple[str, str, dict]]):
        cur_touched = self.cur and any(nb == self.cur["nb"] and p == self.cur["path"] for nb, p, _ in writes)
        if cur_touched and self.dirty and not self.save():
            return
        try:
            self.store.set_meta(writes)
        except Exception as e:
            self.error(e)
            return
        if cur_touched:
            self.reload_page()
        self.reload_tree()

    def next_order(self, group: str, exclude=None) -> int:
        orders = [i["order"] or 0 for i in self.items
                  if i.get("fav") and i["group"] == group and i is not exclude]
        return max(orders + [0]) + 1

    def set_favorite(self, it: dict, on: bool):
        if on:
            self.meta([(it["nb"], it["path"], {"favorite": True, "favorite_order": self.next_order("")})])
        else:
            self.meta([(it["nb"], it["path"],
                        {"favorite": None, "favorite_group": None, "favorite_order": None})])

    def toggle_fav_current(self):
        it = self.cur and self.find_item(self.cur["nb"], self.cur["path"])
        if it:
            self.set_favorite(it, not it.get("fav"))

    def set_group(self, it: dict):
        groups = sorted({i["group"] for i in self.items if i.get("fav") and i["group"]}, key=str.casefold)
        text, ok = self.input_dialog(
            "Favorite group", f"{self.display(it)}\nGroup name (empty = no group)", it["group"],
            items=groups, editable=True)
        if not ok:
            return
        text = text.strip()
        if text == it["group"]:
            return
        self.meta([(it["nb"], it["path"], {"favorite_group": text or None,
                                           "favorite_order": self.next_order(text, exclude=it)})])

    def sorted_fav_group(self, group: str) -> list[dict]:
        lst = [i for i in self.items if i.get("fav") and i["group"] == group]
        lst.sort(key=lambda i: (i["order"] is None, i["order"] or 0, self.display(i).casefold()))
        return lst

    def write_fav_order(self, ordered: list[dict], group: str):
        """Write order (and group, for items moved into it) so that `ordered` is the group's sequence."""
        writes = []
        for n, i in enumerate(ordered, 1):
            change = {}
            if i["group"] != group:
                change["favorite_group"] = group or None
            if i["order"] != n:
                change["favorite_order"] = n
            if change:
                writes.append((i["nb"], i["path"], change))
        if writes:
            self.meta(writes)

    def move_fav(self, it: dict, delta: int):
        group = self.sorted_fav_group(it["group"])
        idx = group.index(it)
        j = idx + delta
        if not 0 <= j < len(group):
            return
        group[idx], group[j] = group[j], group[idx]
        self.write_fav_order(group, it["group"])

    def on_fav_drop(self, src: QTreeWidgetItem, target: QTreeWidgetItem, after: bool):
        """Drop a favorite onto another favorite (before/after it) or onto a group header (end of group)."""
        if self.fav_sort != "manual" or self.search_res is not None:
            return
        s = src.data(0, ROLE)
        if src.data(0, ROLE_KIND) != "item" or not s:
            return
        it = self.find_item(s["nb"], s["path"])
        if not it or not it.get("fav"):
            return
        if target.data(0, ROLE_KIND) == "group":
            group = (target.data(0, ROLE) or {}).get("group", "")
            others = [i for i in self.sorted_fav_group(group) if i is not it]
            index = len(others)
        elif target.data(0, ROLE_KIND) == "item":
            t = target.data(0, ROLE)
            tgt = t and self.find_item(t["nb"], t["path"])
            if not tgt or not tgt.get("fav") or tgt is it:
                return
            group = tgt["group"]
            others = [i for i in self.sorted_fav_group(group) if i is not it]
            index = others.index(tgt) + (1 if after else 0)
        else:
            return
        others.insert(index, it)
        self.write_fav_order(others, group)

    # --- zoom
    def apply_zoom(self):
        f = QApplication.instance().font()
        base = getattr(self, "_base_font", None) or QFont(f)
        self._base_font = base
        nf = QFont(base)
        nf.setPointSizeF(max(6.0, base.pointSizeF() * self.zoom))
        for w in (self.recent, self.files, self.favs, self.tasks, self.preview):
            w.setFont(nf)
        self.editor.set_zoom(self.zoom)

    def step_zoom(self, d: int):
        i = next((k for k, v in enumerate(ZOOM_STEPS) if v >= self.zoom - 1e-9), len(ZOOM_STEPS) - 1)
        i = min(max(i + d, 0), len(ZOOM_STEPS) - 1)
        self.zoom = ZOOM_STEPS[i]
        self.put("ui", self.zoom)
        self.apply_zoom()
        self.toast(f"Text size {round(self.zoom * 100)}%")

    # --- editor find
    def open_find(self, text: str | None = None, focus=True):
        if self.mode == "view":
            self.set_mode("split")
        sel = self.editor.textCursor().selectedText()
        if text is None and sel and "\u2029" not in sel and len(sel) < 200:
            text = sel
        if text is not None:
            self.find_input.blockSignals(True)
            self.find_input.setText(text)
            self.find_input.blockSignals(False)
        if self.search_res is not None and text is not None:
            self.find_re.setChecked(False)
        self.find_bar.show()
        self.find_start = self.editor.textCursor().position()
        if focus:
            self.find_input.setFocus()
            self.find_input.selectAll()
        self.update_find(jump=True)

    def toggle_find(self):
        if self.find_bar.isVisible():
            self.close_find()
        else:
            self.open_find()

    def close_find(self):
        self.find_bar.hide()
        self.editor.setExtraSelections([])
        self.editor.setFocus()

    def find_matches(self):
        q = self.find_input.text()
        if not q:
            return [], None
        flags = 0 if self.find_case.isChecked() else re.I
        try:
            rx = re.compile(q if self.find_re.isChecked() else re.escape(q), flags)
        except re.error:
            return [], "Invalid pattern"
        out = []
        for m in rx.finditer(self.editor.toPlainText()):
            if m.end() > m.start():
                out.append((m.start(), m.end()))
                if len(out) >= 5000:
                    break
        return out, None

    def update_find(self, jump: bool):
        self.matches, err = self.find_matches()
        self.find_input.setStyleSheet("border:1px solid #b4232c" if err else "")
        if not self.find_input.text():
            self.find_count.setText("")
            self.editor.setExtraSelections([])
            return
        if err or not self.matches:
            self.find_count.setText(err or "No results")
            self.editor.setExtraSelections([])
            return
        start = getattr(self, "find_start", 0)
        if jump:
            self.find_idx = next((i for i, (a, _) in enumerate(self.matches) if a >= start), 0)
        else:
            self.find_idx = min(getattr(self, "find_idx", 0), len(self.matches) - 1)
        self.show_match(select=jump)

    def show_match(self, select: bool):
        n = len(self.matches)
        self.find_count.setText(f"{self.find_idx + 1} / {n}" + ("+" if n >= 5000 else ""))
        sels = []
        dark = is_dark()
        for k, (a, b) in enumerate(self.matches[:1500]):
            s = QTextEdit.ExtraSelection()
            c = QTextCursor(self.editor.document())
            c.setPosition(a)
            c.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            s.cursor = c
            f = QTextCharFormat()
            if k == self.find_idx:
                f.setBackground(QColor("#7a5f00" if dark else "#ffd84d"))
            else:
                f.setBackground(QColor("#173a3a" if dark else "#d8f0ee"))
            s.format = f
            sels.append(s)
        self.editor.setExtraSelections(sels)
        if select:
            a, b = self.matches[self.find_idx]
            c = QTextCursor(self.editor.document())
            c.setPosition(a)
            c.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            self.editor.setTextCursor(c)
            self.editor.centerCursor()

    def find_step(self, d: int, open_=False):
        if open_ and not self.find_bar.isVisible():
            self.open_find()
            return
        if not getattr(self, "matches", None):
            return
        self.find_idx = (self.find_idx + d) % len(self.matches)
        self.show_match(select=True)

    # --- special characters
    def insert_symbol(self):
        """Pick an emoji or special character and insert it at the editor cursor (Ctrl+Shift+E)."""
        if not self.cur:
            self.toast("Open a page first")
            return
        dlg = SymbolDialog(self)
        if dlg.exec() and dlg.chosen:
            c = self.editor.textCursor()
            c.insertText(dlg.chosen)
            self.editor.setTextCursor(c)
            self.editor.setFocus()

    # --- attachments
    def attach_dialog(self):
        if not self.cur:
            self.toast("Open a page first")
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Attach files")
        files = [(Path(p).name, mimetypes.guess_type(p)[0] or "", Path(p).read_bytes()) for p in paths]
        if files:
            self.on_attach_requested(files, self.editor.textCursor().position(), force_ask=True)

    def on_attach_requested(self, files, pos, force_ask=False):
        if not self.cur:
            self.toast("Open a page first")
            return
        nb, page = self.cur["nb"], self.cur["path"]
        limit = 100 * 1024 * 1024
        stem = re.sub(r"(\.enc)?(\.md|\.markdown|\.txt)?$", "", page.rsplit("/", 1)[-1])
        stem = re.sub(r"\.todo$", "", stem)
        links = []
        todo = [f for f in files if len(f[2]) <= limit]
        for name, *_ in [f for f in files if len(f[2]) > limit]:
            self.toast(f"{name} is larger than {limit // 1048576} MB")
        for i, (name, mime, data) in enumerate(todo, 1):
            base, dot, ext = name.rpartition(".")
            if not dot:
                base, ext = name, ""
            generic = not base or base.lower() in core.GENERIC_NAMES
            if generic:
                ext = ext.lower() or {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif",
                                      "image/webp": "webp", "image/svg+xml": "svg",
                                      "image/avif": "avif", "application/pdf": "pdf"}.get(mime, "")
                sug_in = stem + ("." + ext if ext else "")
            else:
                sug_in = name
            suggestion = self.store.asset_name(nb, sug_in, mime, exact=True)
            chosen = suggestion
            if force_ask or self.ask_name:
                title = "Save attachment as" + (f" ({i}/{len(todo)})" if len(todo) > 1 else "")
                kb = len(data) / 1024
                size = f"{kb / 1024:.1f} MB" if kb > 1024 else f"{kb:.0f} KB"
                text, ok = self.input_dialog(title, f"{nb}:assets/  ·  {name or 'pasted data'}, {size}",
                                             text=suggestion)
                if not ok:
                    continue
                chosen = text.strip() or suggestion
            self.toast(f"Uploading {chosen} ({i}/{len(todo)})…")
            if not self.cur or self.cur["nb"] != nb or self.cur["path"] != page:
                self.toast("You switched pages: attachment skipped")
                return
            try:
                final = self.store.add_asset(nb, data, chosen, mime, exact=True, max_bytes=limit)
            except Exception as e:
                self.toast(f"Upload failed: {e}", 6000)
                continue
            depth = page.count("/")
            rel = "../" * depth + f"assets/{final}"
            is_img = mime.startswith("image/") or final.lower().rsplit(".", 1)[-1] in (
                "png", "jpg", "jpeg", "gif", "webp", "svg", "avif", "bmp")
            links.append(f"![{final.rsplit('.', 1)[0]}]({rel})" if is_img else f"[{final}]({rel})")
        if links:
            c = self.editor.textCursor()
            c.setPosition(min(pos, self.editor.document().characterCount() - 1))
            c.insertText("\n".join(links))
            self.editor.setTextCursor(c)
            self.toast(f"Saved as assets/{final}" if len(links) == 1 else f"{len(links)} files attached")
            self.reload_tree()

    # --- export
    def export_source(self) -> tuple[str, bool]:
        c = self.editor.textCursor()
        if c.hasSelection():
            return c.selectedText().replace("\u2029", "\n"), True
        return self.editor.toPlainText(), False

    def fill_export_menu(self):
        m = self.export_menu
        m.clear()
        text, sel = self.export_source()
        label = (f"Exporting only the selection ({text.count(chr(10)) + 1} lines)" if sel
                 else "Exporting the whole page")
        m.addAction(label).setEnabled(False)
        m.addSeparator()
        m.addAction("PDF…", self.export_pdf)
        m.addAction("Copy for OneNote (rich text)", self.export_rich)
        m.addAction("Copy for Jira (wiki markup)", self.export_jira)
        m.addAction("Save Typst (.typ)…", self.export_typst)
        m.addAction("Save Markdown (.md)…", self.export_markdown)

    def base_name(self) -> str:
        return core.strip_ext(self.cur["path"].rsplit("/", 1)[-1]) if self.cur else "page"

    def display_name(self) -> str:
        it = self.cur and self.find_item(self.cur["nb"], self.cur["path"])
        return core.strip_ext(self.display(it)) if it else self.base_name()

    def render_html(self, text: str) -> QTextDocument:
        resolver = lambda t: core.resolve_wikilink(t, self.items, self.notebooks, self.cur["nb"])
        doc = QTextDocument()
        d = self.store.root / self.cur["nb"] / (self.cur["path"].rsplit("/", 1)[0] if "/" in self.cur["path"] else "")
        doc.setBaseUrl(QUrl.fromLocalFile(str(d) + "/"))
        doc.setMarkdown(export.preview_markdown(
            text, resolver, lambda k, i, src, o=None: self.diagram_for(k, i, src, render=False, opts=o)))
        previewfx.decorate(doc, False)
        return doc

    def export_pdf(self):
        text, sel = self.export_source()
        fn, _ = QFileDialog.getSaveFileName(self, "Export PDF", self.display_name() + ("-selection" if sel else "") + ".pdf",
                                            "PDF (*.pdf)")
        if not fn:
            return
        w = QPdfWriter(fn)
        w.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        doc = self.render_html(text)
        doc.print_(w)
        self.toast(f"Saved {fn}")

    def export_rich(self):
        text, _ = self.export_source()
        doc = self.render_html(text)
        md = QMimeData()
        md.setHtml(doc.toHtml())
        md.setText(text)
        QGuiApplication.clipboard().setMimeData(md)
        self.toast("Copied. In OneNote, paste with Ctrl/Cmd+V.")

    def export_jira(self):
        text, _ = self.export_source()
        out, att = export.to_jira(text)
        QGuiApplication.clipboard().setText(out)
        uniq = list(dict.fromkeys(att))
        extra = ""
        if uniq:
            extra = " Attach to the issue: " + ", ".join(uniq[:3]) + (" …" if len(uniq) > 3 else "")
        self.toast("Copied as Jira wiki markup." + extra, 5000)

    def save_download(self, suffix: str, content: str, flt: str):
        _, sel = self.export_source()
        fn, _ = QFileDialog.getSaveFileName(self, "Save", self.base_name() + ("-selection" if sel else "") + suffix, flt)
        if fn:
            Path(fn).write_text(content, encoding="utf-8")
            return fn
        return None

    def export_typst(self):
        text, _ = self.export_source()
        out, rel = export.to_typst(text)
        if self.save_download(".typ", out, "Typst (*.typ)"):
            self.toast("Typst file saved." + (" Images are relative paths: keep the assets folder next to it." if rel else ""))

    def export_markdown(self):
        text, _ = self.export_source()
        if self.save_download(".md", text, "Markdown (*.md)"):
            self.toast("Markdown file saved.")

    # --- close
    def closeEvent(self, ev):
        if not self.leave():
            ev.ignore()
            return
        self.store.flush()
        ev.accept()


def main(argv=None):
    import argparse
    import os
    ap = argparse.ArgumentParser(prog="nb-pyui", description="Qt user interface for nb notebooks")
    ap.add_argument("--root", default=os.environ.get("NB_DIR") or str(Path.home() / ".nb"))
    ap.add_argument("--nb", default=None, help="path to the nb executable")
    ap.add_argument("--theme", choices=THEMES, help="dark (default), light or system; Ctrl+Shift+T cycles")
    args, qt_args = ap.parse_known_args(argv if argv is not None else sys.argv[1:])
    app = QApplication([sys.argv[0]] + qt_args)
    app.setApplicationName("nb-pyui")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("icon.svg"))))
    theme = args.theme or os.environ.get("NB_PYUI_THEME") or QSettings("nb-pyui", "nb-pyui").value("theme", "dark")
    if theme not in THEMES:
        theme = "dark"
    QSettings("nb-pyui", "nb-pyui").setValue("theme", theme)
    apply_theme(app, theme)
    store = core.Store(args.root, args.nb)
    win = MainWindow(store)
    win.show()
    return app.exec()
