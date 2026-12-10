"""VRIE — View, Read, Interact, Edit-free rich document workspace.

A self-contained component for rashell shells:

- ``VRIEViewer``      — view-only rich Markdown surface with smooth
                        streaming (chunked, timer-flushed rendering).
- ``VRIESidePanel``   — right-hand "Recents" panel: search field plus a
                        scrollable card list of recently opened items.
- ``VRIEWorkspace``   — viewer + retractable side panel as one unit;
                        drop it into any page and it manages both.

The component is host-agnostic: feed it Markdown via ``set_markdown`` /
``append_markdown`` and feed the panel via ``set_items``. Selection of a
panel row emits ``item_activated(item_id)`` — wire it to your loader.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyledItemDelegate,
    QStyle,
    QStyleOptionViewItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from rashell.diagnostics import debug_exception


# ---------------------------------------------------------------------------
# Markdown → HTML (lightweight; hosts can subclass VRIEViewer for richer
# renderers such as QWebEngineView)
# ---------------------------------------------------------------------------

def _inline(text: str) -> str:
    text = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"<i>\1</i>", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
                  r'<a href="\2">\1</a>', text)
    return text


def markdown_to_html(md: str) -> str:
    """Small Markdown subset → HTML: headings, lists, quotes, code fences,
    tables, paragraphs, inline styles."""
    out: list[str] = []
    para: list[str] = []
    in_code = in_ul = in_ol = in_table = False
    code_buf: list[str] = []

    def flush_para() -> None:
        nonlocal para
        if para:
            out.append("<p>" + "<br>".join(para) + "</p>")
            para = []

    def close_lists() -> None:
        nonlocal in_ul, in_ol, in_table
        if in_ul:
            out.append("</ul>"); in_ul = False
        if in_ol:
            out.append("</ol>"); in_ol = False
        if in_table:
            out.append("</table>"); in_table = False

    for raw in (md or "").splitlines():
        line = raw.rstrip()
        if line.strip().startswith("```"):
            if in_code:
                out.append("<pre><code>" + "\n".join(code_buf)
                           .replace("&", "&amp;").replace("<", "&lt;")
                           + "</code></pre>")
                code_buf = []
                in_code = False
            else:
                flush_para(); close_lists(); in_code = True
            continue
        if in_code:
            code_buf.append(line)
            continue
        stripped = line.strip()
        if not stripped:
            flush_para(); close_lists()
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", stripped)
        if m:
            flush_para(); close_lists()
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{_inline(m.group(2))}</h{lvl}>")
            continue
        if stripped.startswith(">"):
            flush_para(); close_lists()
            out.append(f"<blockquote>{_inline(stripped.lstrip('> '))}</blockquote>")
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
                continue                       # table separator row
            flush_para()
            if not in_table:
                out.append("<table cellpadding='4' cellspacing='0' "
                           "style='border-collapse:collapse'>")
                in_table = True
            tag = "th" if not any("<td>" in x for x in out[-3:]) else "td"
            out.append("<tr>" + "".join(f"<{tag}>{_inline(c)}</{tag}>"
                                        for c in cells) + "</tr>")
            continue
        close_lists()
        m = re.match(r"^[-*]\s+(.*)", stripped)
        if m:
            flush_para()
            if not in_ul:
                out.append("<ul>"); in_ul = True
            out.append(f"<li>{_inline(m.group(1))}</li>")
            continue
        m = re.match(r"^\d+[.)]\s+(.*)", stripped)
        if m:
            flush_para()
            if not in_ol:
                out.append("<ol>"); in_ol = True
            out.append(f"<li>{_inline(m.group(1))}</li>")
            continue
        if in_ul or in_ol or in_table:
            close_lists()
        para.append(_inline(stripped))
    if in_code:
        out.append("<pre><code>" + "\n".join(code_buf) + "</code></pre>")
    flush_para(); close_lists()
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Viewer
# ---------------------------------------------------------------------------

class VRIEViewer(QWidget):
    """View-only rich document surface with smooth streaming.

    ``set_markdown(md)`` replaces content; ``append_markdown(chunk)`` streams
    — chunks are buffered and flushed to the renderer on a short timer so
    output appears progressively without per-token re-layout.
    """

    FLUSH_MS = 40

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._raw = ""
        self._pending = ""
        self._rendered_len = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        self.browser.setFrameShape(QFrame.Shape.NoFrame)
        self.browser.setStyleSheet(
            "QTextBrowser { background: transparent; border: none; }")
        lay.addWidget(self.browser, 1)

        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(self.FLUSH_MS)
        self._flush_timer.timeout.connect(self._flush)

    # -- content -------------------------------------------------------------
    def set_markdown(self, md: str) -> None:
        self._raw = md or ""
        self._pending = ""
        self._rendered_len = 0
        self.browser.setHtml(self._wrap(markdown_to_html(self._raw)))

    def append_markdown(self, chunk: str) -> None:
        """Stream a chunk; rendered on the next flush tick."""
        if not chunk:
            return
        self._pending += chunk
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def clear(self) -> None:
        self.set_markdown("")

    @property
    def markdown(self) -> str:
        return self._raw + self._pending

    def _flush(self) -> None:
        if not self._pending:
            self._flush_timer.stop()
            return
        # append pending to raw, render only the tail for speed
        self._raw += self._pending
        self._pending = ""
        html = markdown_to_html(self._raw)
        # QTextBrowser.append renders a block; for simplicity re-set html —
        # documents here are transcript-sized so this stays cheap enough,
        # and it keeps markdown structures (tables/code) correct.
        self.browser.setHtml(self._wrap(html))
        self._scroll_to_bottom()

    def _scroll_to_bottom(self) -> None:
        sb = self.browser.verticalScrollBar()
        sb.setValue(sb.maximum())

    @staticmethod
    def _wrap(body: str) -> str:
        return (
            "<html><head><style>"
            "body{font-family:inherit;color:palette(text);"
            "background:transparent;margin:12px;}"
            "pre{background:palette(mid);padding:8px;border-radius:6px;}"
            "code{font-family:monospace;}"
            "blockquote{border-left:3px solid palette(mid);"
            "margin-left:0;padding-left:10px;color:palette(mid);}"
            "table{border:1px solid palette(mid);}</style></head>"
            f"<body>{body}</body></html>")


# ---------------------------------------------------------------------------
# Side panel: Recents label + search + card list
# ---------------------------------------------------------------------------

class _CardDelegate(QStyledItemDelegate):
    """Translucent neutral-gray squircle card per row, dark-gray labels."""

    RADIUS = 11
    INSET_X = 6
    INSET_Y = 3
    TITLE = QColor("#3f3f46")
    SUB = QColor("#6b6b74")

    def sizeHint(self, option: QStyleOptionViewItem, index):
        has_sub = bool(index.data(_SUBTITLE_ROLE))
        return option.rect.size().expandedTo(
            option.rect.size().withHeight(52 if has_sub else 40))

    def paint(self, painter, option: QStyleOptionViewItem, index) -> None:
        if not (option.state & QStyle.StateFlag.State_Enabled):
            super().paint(painter, option, index)
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(self.INSET_X, self.INSET_Y,
                                    -self.INSET_X, -self.INSET_Y)
        card = QPainterPath()
        card.addRoundedRect(rect.x(), rect.y(), rect.width(),
                            rect.height(), self.RADIUS, self.RADIUS)
        painter.fillPath(card, QColor(140, 140, 140, 30))
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillPath(card, QColor(76, 110, 245, 40))
        view = option.widget
        title = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        sub = index.data(_SUBTITLE_ROLE)
        font = view.font() if view is not None else QFont()
        painter.setFont(font)
        fm = QFontMetrics(font)
        right = rect.right() - 14
        x = rect.left() + 14
        title_col = self.TITLE
        if sub:
            sfont = QFont(font)
            sfont.setPointSizeF(max(7.0, sfont.pointSizeF() - 1.5))
            sfm = QFontMetrics(sfont)
            gap = 2
            block = fm.height() + gap + sfm.height()
            top = rect.center().y() - block / 2
            painter.setPen(title_col)
            painter.drawText(int(x), int(top), int(right - x),
                             fm.height(),
                             Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter,
                             fm.elidedText(title, Qt.TextElideMode.ElideRight,
                                           int(right - x)))
            painter.setFont(sfont)
            painter.setPen(self.SUB)
            painter.drawText(int(x), int(top + fm.height() + gap),
                             int(right - x), sfm.height(),
                             Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter,
                             sfm.elidedText(str(sub),
                                            Qt.TextElideMode.ElideRight,
                                            int(right - x)))
        else:
            painter.setPen(title_col)
            painter.drawText(int(x), int(rect.top()), int(right - x),
                             rect.height(),
                             Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter,
                             fm.elidedText(title, Qt.TextElideMode.ElideRight,
                                           int(right - x)))
        painter.restore()


_SUBTITLE_ROLE = Qt.ItemDataRole.UserRole + 20


class VRIESidePanel(QWidget):
    """Right-hand 'Recents' panel: label, search field, card list.

    ``set_items`` accepts dicts: ``{"id": str, "title": str,
    "subtitle"/"when": str}``. Activating a row emits
    ``item_activated(item_id)``.
    """

    item_activated = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[dict[str, Any]] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)
        title = QLabel("Recents")
        title.setStyleSheet("font-weight:600; background:transparent;")
        lay.addWidget(title)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search recents…")
        self.search.textChanged.connect(self._refill)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setStyleSheet(
            "QListWidget { background: transparent; outline: 0; }")
        self.list.setSpacing(6)
        try:
            from .rounded_list import CardItemDelegate, SUBTITLE_ROLE as _SR
            self.list.setItemDelegate(CardItemDelegate(self.list))
            global _SUBTITLE_ROLE
            _SUBTITLE_ROLE = _SR
        except (ImportError, AttributeError, RuntimeError) as exc:
            debug_exception("installing the rounded list delegate", exc)
            self.list.setItemDelegate(_CardDelegate(self.list))
        self.list.itemClicked.connect(self._emit)
        self.list.itemActivated.connect(self._emit)
        lay.addWidget(self.list, 1)

    # -- data ---------------------------------------------------------------
    def set_items(self, items: Iterable[dict[str, Any]]) -> None:
        self._items = [dict(i) for i in items]
        self._refill(self.search.text())

    def set_font(self, font: QFont) -> None:
        super().setFont(font)
        self.list.setFont(font)

    def _emit(self, item: QListWidgetItem) -> None:
        doc_id = item.data(Qt.ItemDataRole.UserRole)
        if doc_id:
            self.item_activated.emit(str(doc_id))

    def _refill(self, query: str = "") -> None:
        self.list.clear()
        q = (query or "").strip().lower()
        shown = 0
        for it in self._items:
            title = str(it.get("title") or "(untitled)")
            if q and q not in title.lower():
                continue
            if shown >= 30:
                break
            row = QListWidgetItem(title)
            row.setData(Qt.ItemDataRole.UserRole, str(it.get("id") or ""))
            sub = it.get("subtitle") or it.get("when") or ""
            if sub:
                row.setData(_SUBTITLE_ROLE, str(sub))
            self.list.addItem(row)
            shown += 1
        if shown == 0:
            empty = QListWidgetItem("No matches" if q
                                    else "Nothing here yet")
            empty.setFlags(empty.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.list.addItem(empty)


# ---------------------------------------------------------------------------
# Workspace: viewer + retractable side panel as one unit
# ---------------------------------------------------------------------------

class VRIEWorkspace(QWidget):
    """Viewer plus a collapsible Recents panel — one embeddable unit.

    Signals:
        item_activated(str)  — forwarded from the side panel.
    """

    item_activated = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        left = QWidget()
        vlay = QVBoxLayout(left)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(0)
        bar = QWidget()
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 6, 10, 6)
        bl.addWidget(QLabel("Recents:"))
        bl.addStretch(1)
        self.toggle_btn = _MiniButton("❯", "Toggle Recents panel")
        self.toggle_btn.clicked.connect(self.toggle_panel)
        bl.addWidget(self.toggle_btn)
        vlay.addWidget(bar)
        self.viewer = VRIEViewer()
        vlay.addWidget(self.viewer, 1)
        outer.addWidget(left, 1)

        self.panel = VRIESidePanel()
        self.panel.item_activated.connect(self.item_activated)
        self.panel.setVisible(False)
        outer.addWidget(self.panel)

    # -- API ------------------------------------------------------------------
    def set_markdown(self, md: str) -> None:
        self.viewer.set_markdown(md)

    def append_markdown(self, chunk: str) -> None:
        self.viewer.append_markdown(chunk)

    def set_items(self, items: Iterable[dict[str, Any]]) -> None:
        self.panel.set_items(items)

    def toggle_panel(self) -> None:
        show = not self.panel.isVisible()
        self.panel.setVisible(show)
        self.toggle_btn.setText("❮" if show else "❯")


class _MiniButton(QPushButton):
    def __init__(self, text: str, tip: str = "", parent=None):
        super().__init__(text, parent)
        self.setFixedSize(26, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if tip:
            self.setToolTip(tip)
