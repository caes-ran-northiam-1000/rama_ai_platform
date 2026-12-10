"""Row inspector: every field, pretty JSON meta, quick actions."""

from __future__ import annotations

import html
import json
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QStackedLayout, QTextBrowser, QVBoxLayout, QWidget)

from . import export as ex
from .client import LogRow
from .query import quote_value
from .stats import fmt_ms
from .theme import Theme, cat_color, cat_label, method_color, rgba, status_color
from .widgets import Waterfall, scroll_page

_TOK = re.compile(r'("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)')


def json_html(obj, t: Theme) -> str:
    text = json.dumps(obj, indent=2, ensure_ascii=False, default=str)
    out, pos = [], 0
    for m in _TOK.finditer(text):
        out.append(html.escape(text[pos:m.start()]))
        s, colon, lit, num = m.groups()
        if s is not None:
            out.append(f'<span style="color:{t.accent if colon else t.ok}">{html.escape(s)}</span>')
            if colon:
                out.append(html.escape(colon))
        elif lit:
            out.append(f'<span style="color:#c084fc">{lit}</span>')
        else:
            out.append(f'<span style="color:{t.warn}">{num}</span>')
        pos = m.end()
    out.append(html.escape(text[pos:]))
    return f'<pre style="margin:0;white-space:pre-wrap">{"".join(out)}</pre>'


class Inspector(QWidget):
    filterRequested = Signal(str)
    pinRequested = Signal(object)

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.t = theme
        self.row: LogRow | None = None
        self.base_url = ""
        self.pinned = False
        stack = QStackedLayout(self)
        stack.setContentsMargins(0, 0, 0, 0)

        self.empty = QLabel("Select a row to inspect it.\nUse ↑ ↓ to move, P to pin, right-click for filters.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setObjectName("muted")
        stack.addWidget(self.empty)

        body = QWidget()
        stack.addWidget(body)
        self._stack = stack
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(14)
        self.head = QLabel()
        self.head.setTextFormat(Qt.TextFormat.RichText)
        self.head.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        page_layout.addWidget(self.head)

        mid = QHBoxLayout()
        mid.setSpacing(18)
        left = QWidget()
        left.setFixedWidth(280)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(8)
        card = QFrame()
        card.setObjectName("card")
        grid = QGridLayout(card)
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(5)
        self.fields: dict[str, QLabel] = {}
        for i, name in enumerate(["Time", "Category", "Level", "Status", "Latency", "User", "Via", "Origin", "Trace", "ID"]):
            cap = QLabel(name.upper())
            cap.setObjectName("cardcap")
            val = QLabel("—")
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            val.setTextFormat(Qt.TextFormat.RichText)
            grid.addWidget(cap, i, 0)
            grid.addWidget(val, i, 1)
            self.fields[name] = val
        grid.setRowStretch(len(self.fields), 1)
        lv.addWidget(card)
        self.waterfall = Waterfall(theme)
        lv.addWidget(self.waterfall)
        lv.addStretch(1)
        mid.addWidget(left)
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        mid.addWidget(self.browser, 1)
        page_layout.addLayout(mid, 1)
        self.details_scroll = scroll_page(page, 600)
        lay.addWidget(self.details_scroll, 1)

        acts = QHBoxLayout()
        acts.setSpacing(4)
        self.btn_json = QPushButton("Copy JSON")
        self.btn_curl = QPushButton("Copy cURL")
        self.btn_line = QPushButton("Copy line")
        self.btn_pin = QPushButton("Pin")
        self.btn_path = QPushButton("Filter path")
        self.btn_user = QPushButton("Filter user")
        self.btn_cat = QPushButton("Filter category")
        self.btn_trace = QPushButton("Filter trace")
        self.btn_json.clicked.connect(lambda: self._copy(ex.to_json([self.row]) if self.row else ""))
        self.btn_curl.clicked.connect(lambda: self._copy(ex.to_curl(self.row, self.base_url) or "") if self.row else None)
        self.btn_line.clicked.connect(lambda: self._copy(ex.format_line(self.row)) if self.row else None)
        self.btn_pin.clicked.connect(lambda: self.pinRequested.emit(self.row) if self.row else None)
        self.btn_path.clicked.connect(lambda: self._emit_filter("path"))
        self.btn_user.clicked.connect(lambda: self._emit_filter("user"))
        self.btn_cat.clicked.connect(lambda: self._emit_filter("cat"))
        self.btn_trace.clicked.connect(lambda: self._emit_filter("trace"))
        for b in (self.btn_json, self.btn_curl, self.btn_line, self.btn_pin):
            acts.addWidget(b)
        acts.addStretch(1)
        for b in (self.btn_path, self.btn_user, self.btn_cat, self.btn_trace):
            acts.addWidget(b)
        lay.addLayout(acts)

    def set_theme(self, t: Theme) -> None:
        self.t = t
        self.waterfall.set_theme(t)
        if self.row:
            self.show_row(self.row, self.base_url, self.pinned)

    def _copy(self, text: str) -> None:
        if text:
            QApplication.clipboard().setText(text)

    def _emit_filter(self, kind: str) -> None:
        r = self.row
        if not r:
            return
        tok = {"path": r.display[1].split("?")[0] and f"path:{quote_value(r.display[1].split('?')[0])}",
               "user": r.who and f"user:{quote_value(r.who)}",
               "cat": r.category and f"cat:{quote_value(r.category)}",
               "trace": r.trace_id and f'trace:"{r.trace_id}"'}[kind]
        if tok:
            self.filterRequested.emit(tok)

    def clear(self) -> None:
        self.row = None
        self.waterfall.set_items([])
        self._stack.setCurrentIndex(0)

    def show_row(self, r: LogRow, base_url: str, pinned: bool) -> None:
        t = self.t
        self.row, self.base_url, self.pinned = r, base_url, pinned
        self._stack.setCurrentIndex(1)
        method, target = r.display
        status = ""
        if r.status is not None:
            sc = status_color(r.status, t)
            status = (f" <span style='color:{sc};background:{rgba(sc, 0.16)};padding:2px 8px;'>"
                      f"&nbsp;{r.status}&nbsp;</span>")
        self.head.setText(
            f"<span style='font-size:14px'><b style='color:{method_color(method, t) if method else t.faint}'>"
            f"{html.escape(method or '·')}</b>&nbsp; "
            f"<span style='font-family:monospace'>{html.escape(target)}</span>{status}</span>")
        cc = cat_color(r.category, t)
        vals = {
            "Time": r.iso or "—",
            "Category": f"<span style='color:{cc}'>● {html.escape(cat_label(r.category))}</span>",
            "Level": f"<span style='color:{t.err if r.level == 'error' else t.warn if r.level == 'warning' else t.muted}'>{r.level}</span>",
            "Status": "—" if r.status is None else str(r.status),
            "Latency": fmt_ms(r.latency_ms),
            "User": html.escape(r.who or "—"),
            "Via": html.escape(r.via or "—"),
            "Origin": "Frontend (browser)" if r.origin == "FE" else "Backend",
            "Trace": (f"<span style='font-family:monospace'>{html.escape(r.trace_id[:24])}</span>"
                      if r.trace_id else "—"),
            "ID": str(r.id),
        }
        for k, v in vals.items():
            self.fields[k].setText(v)
        parts = []
        if r.detail:
            parts.append(f"<div style='color:{t.faint}'>DETAIL</div>"
                         f"<pre style='margin:2px 0 10px;white-space:pre-wrap'>{html.escape(r.detail)}</pre>")
        if r.action and r.action != target and r.action != f"{method} {target}":
            parts.append(f"<div style='color:{t.faint}'>ACTION</div>"
                         f"<pre style='margin:2px 0 10px;white-space:pre-wrap'>{html.escape(r.action)}</pre>")
        parts.append(f"<div style='color:{t.faint}'>META</div>" +
                     (json_html(r.meta, t) if r.meta else f"<span style='color:{t.faint}'>none</span>"))
        self.browser.setHtml("".join(parts))
        self.waterfall.set_items(extract_timings(r.meta))
        self.btn_curl.setEnabled(ex.to_curl(r, base_url) is not None)
        self.btn_pin.setText("Unpin" if pinned else "Pin")
        self.btn_path.setEnabled(target.startswith("/"))
        self.btn_user.setEnabled(bool(r.who))
        self.btn_cat.setEnabled(bool(r.category))
        self.btn_trace.setEnabled(bool(r.trace_id))


_MS_KEYS = ("ms", "duration_ms", "latency_ms", "elapsed_ms", "took_ms")
_NAME_KEYS = ("name", "stage", "label", "step", "phase")


def extract_timings(meta: dict | None) -> list[tuple[str, float]]:
    """Pull per-stage timings out of a row's meta, whatever shape the backend used.

    Recognised shapes:
      meta.timings = {"auth": 12, "rag": 340}            (mapping)
      meta.timings = [{"name": "rag", "ms": 340}, ...]   (list of dicts)
      meta.stages  = same as timings
      flat keys    = {"auth_ms": 12, "rag_ms": 340}      (*_ms numeric fields)
    """
    if not isinstance(meta, dict):
        return []
    out: list[tuple[str, float]] = []
    for key in ("timings", "stages", "timeline", "phases"):
        v = meta.get(key)
        if isinstance(v, dict):
            for name, ms in v.items():
                if isinstance(ms, (int, float)):
                    out.append((str(name), float(ms)))
            if out:
                return out
        if isinstance(v, list):
            for item in v:
                if not isinstance(item, dict):
                    continue
                name = next((str(item[k]) for k in _NAME_KEYS if item.get(k)), "stage")
                ms = next((item[k] for k in _MS_KEYS if isinstance(item.get(k), (int, float))), None)
                if ms is not None:
                    out.append((name, float(ms)))
            if out:
                return out
    for k, v in meta.items():
        if isinstance(v, (int, float)) and k.endswith("_ms") and k != "latency_ms":
            out.append((k[:-3], float(v)))
    return sorted(out, key=lambda kv: -kv[1])[:12]
