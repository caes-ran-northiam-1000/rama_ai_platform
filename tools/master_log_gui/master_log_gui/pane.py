"""LogPane: one complete live log view (header, filters, table, footer)."""

from __future__ import annotations

import time
from collections import Counter
from datetime import datetime

from PySide6.QtCore import QModelIndex, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QFileDialog, QFrame,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPushButton,
                               QTableView, QToolButton, QVBoxLayout)

from . import export as ex
from .client import LogRow
from .delegate import LogDelegate
from .feed import Feed
from .model import (C_CAT, C_LAT, C_METHOD, C_REQ, C_SRC, C_STATUS, C_STRIPE, C_TIME, C_USER,
                    C_VIA, HEADERS, LogModel, ROW_ROLE)
from .query import HELP_ROWS, Ctx, Query, parse, quote_value, tokenize
from .stats import RateTracker, filter_token, fmt_ms, summarize
from .theme import Theme, cat_color, cat_label, rgba
from .widgets import Led, Sparkline

CAP = 20000
INBOX_CAP = 50000
SCOPES = {"FE": "Frontend", "BE": "Backend", "all": "Everything"}
LEVELS = [("error", "Error"), ("warning", "Warn"), ("info", "Info")]


class LogTable(QTableView):
    focused = Signal()
    pinRequested = Signal()
    copyRequested = Signal()
    jumpLatest = Signal()
    pauseToggle = Signal()
    bookmarkRequested = Signal()

    def focusInEvent(self, e):  # noqa: N802
        self.focused.emit()
        super().focusInEvent(e)

    def mousePressEvent(self, e):  # noqa: N802
        self.focused.emit()
        super().mousePressEvent(e)

    def keyPressEvent(self, e):  # noqa: N802
        if e.matches(QKeySequence.StandardKey.Copy):
            self.copyRequested.emit()
            return
        if e.matches(QKeySequence("Ctrl+B")):
            self.bookmarkRequested.emit()
            return
        if e.modifiers() == Qt.KeyboardModifier.NoModifier:
            if e.key() == Qt.Key.Key_P:
                self.pinRequested.emit()
                return
            if e.key() == Qt.Key.Key_End:
                self.jumpLatest.emit()
                return
            if e.key() == Qt.Key.Key_Space:
                self.pauseToggle.emit()
                return
        super().keyPressEvent(e)


class LogPane(QFrame):
    rowSelected = Signal(object)
    notice = Signal(str)
    activated = Signal(object)
    pinsChanged = Signal()
    bookmarkRequested = Signal(float)   # ts of the current row

    def __init__(self, key: str, title: str, scope: str, feeds: list[Feed], status_feeds: list[Feed],
                 primary: Feed, theme: Theme, pins: set, row_h: int = 28, parent=None):
        super().__init__(parent)
        self.key, self.scope, self.primary = key, scope, primary
        self.feeds: list[Feed] = list(feeds)
        self.status_feeds: list[Feed] = list(status_feeds)
        self._wired: set[int] = set()
        self.t = theme
        self.pins = pins
        self.paused = False
        self.follow = True
        self._unseen = 0
        self._since_ts: float | None = None   # sparkline scrub: hide rows older than this
        self._global = ""
        self._qg: Query = Query()
        self._ql: Query = Query()
        self.levels_on = {"error", "warning", "info"}
        self.cats_off: set[str] = set()
        self.store: list[LogRow] = []
        self._keys: set = set()
        self._inbox: list[tuple[LogRow, bool]] = []
        self.level_counts = Counter()
        self.cat_counts = Counter()
        self.rate, self.err_rate = RateTracker(), RateTracker()
        self._col_visible = {C_SRC: scope == "all", C_USER: scope == "all", C_VIA: False}
        self.setObjectName("pane")
        self.setProperty("active", False)

        # ---------------------------------------------------------------- header
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.led = Led(theme)
        self.title_lbl = QLabel(title)
        self.title_lbl.setObjectName("title")
        self.url_lbl = QLabel("")
        self.url_lbl.setObjectName("mono")
        self.state_lbl = QLabel("connecting…")
        self.state_lbl.setObjectName("faint")
        self.stats_lbl = QLabel("")
        self.stats_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.spark = Sparkline(theme)
        for w in (self.led, self.title_lbl, self.url_lbl, self.state_lbl):
            head.addWidget(w)
        head.addStretch(1)
        head.addWidget(self.stats_lbl)
        head.addWidget(self.spark)
        root.addLayout(head)

        # --------------------------------------------------------------- filters
        frow = QHBoxLayout()
        frow.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter…   level:error   cat:knowledge   status:5xx   latency:>500   “text”")
        self.search.setClearButtonEnabled(True)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(160)
        self._debounce.timeout.connect(self._refilter)
        self.search.textChanged.connect(lambda _t: self._debounce.start())
        self.help_btn = QToolButton()
        self.help_btn.setText("?")
        self.help_btn.setToolTip("Filter syntax")
        self.help_btn.clicked.connect(self._show_help)
        frow.addWidget(self.search, 1)
        frow.addWidget(self.help_btn)
        self.chips: dict[str, QPushButton] = {}
        for lvl, label in LEVELS:
            b = QPushButton(label)
            b.setProperty("chip", True)
            b.setCheckable(True)
            b.setChecked(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.toggled.connect(lambda on, l=lvl: self._toggle_level(l, on))
            self.chips[lvl] = b
            frow.addWidget(b)
        self.cat_btn = QToolButton()
        self.cat_btn.setText("Categories ▾")
        self.cat_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.cat_menu = QMenu(self.cat_btn)
        self.cat_menu.aboutToShow.connect(self._build_cat_menu)
        self.cat_btn.setMenu(self.cat_menu)
        self.scope_btn = QToolButton()
        self.scope_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        scope_menu = QMenu(self.scope_btn)
        grp = QActionGroup(scope_menu)
        for k, label in SCOPES.items():
            a = QAction(label, scope_menu, checkable=True)
            a.setChecked(k == scope)
            a.triggered.connect(lambda _c=False, kk=k: self.set_scope(kk))
            grp.addAction(a)
            scope_menu.addAction(a)
        self.scope_btn.setMenu(scope_menu)
        frow.addWidget(self.cat_btn)
        frow.addWidget(self.scope_btn)
        root.addLayout(frow)

        # ----------------------------------------------------------------- table
        self.model = LogModel(self)
        self.table = LogTable()
        self.table.setModel(self.model)
        self.delegate = LogDelegate(theme, pins, row_h, self.table)
        self.table.setItemDelegate(self.delegate)
        self.table.setMouseTracking(True)
        self.table.viewport().setMouseTracking(True)
        self.table.setShowGrid(False)
        self.table.setFrameShape(QFrame.Shape.NoFrame)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(row_h)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._row_menu)
        self.table.focused.connect(lambda: self.activated.emit(self))
        self.table.pinRequested.connect(self.toggle_pin)
        self.table.copyRequested.connect(self.copy_selected)
        self.table.jumpLatest.connect(lambda: self.set_follow(True))
        self.table.pauseToggle.connect(lambda: self.set_paused(not self.paused))
        self.table.selectionModel().currentRowChanged.connect(self._on_current)
        self.table.verticalScrollBar().actionTriggered.connect(
            lambda _a: QTimer.singleShot(0, self._sync_follow))
        self._setup_columns()
        root.addWidget(self.table, 1)

        # ---------------------------------------------------------------- footer
        foot = QHBoxLayout()
        foot.setSpacing(7)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setCheckable(True)
        self.pause_btn.setToolTip("Freeze the view; new rows keep buffering (Space)")
        self.pause_btn.toggled.connect(self.set_paused)
        self.follow_btn = QPushButton("Follow")
        self.follow_btn.setCheckable(True)
        self.follow_btn.setChecked(True)
        self.follow_btn.setToolTip("Stick to the newest row (End)")
        self.follow_btn.toggled.connect(self.set_follow)
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("faint")
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setToolTip("Copy selected rows (or all visible) as text")
        self.copy_btn.clicked.connect(self.copy_selected)
        self.export_btn = QPushButton("Export…")
        self.export_btn.setToolTip("Save the visible (filtered) rows as CSV / JSON / NDJSON")
        self.export_btn.clicked.connect(self.export_visible)
        self.clear_btn = QPushButton("Clear view")
        self.clear_btn.setToolTip("Empty this view (Ctrl+L). Server data is untouched.")
        self.clear_btn.clicked.connect(self.clear_view)
        self.more_btn = QToolButton()
        self.more_btn.setText("⋯")
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_menu = QMenu(self.more_btn)
        self.more_menu.aboutToShow.connect(self._build_more_menu)
        self.more_btn.setMenu(self.more_menu)
        for w in (self.pause_btn, self.follow_btn, self.count_lbl):
            foot.addWidget(w)
        foot.addStretch(1)
        for w in (self.copy_btn, self.export_btn, self.clear_btn, self.more_btn):
            foot.addWidget(w)
        root.addLayout(foot)

        # ---------------------------------------------------------------- wiring
        self.table.bookmarkRequested.connect(self._emit_bookmark)
        self.spark.scrubRequested.connect(self._on_scrub)
        self._wire_feeds()
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(80)
        self._flush_timer.timeout.connect(self._flush)
        self._flush_timer.start()
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start()
        self._update_scope_label()
        self.set_theme(theme)
        self.update_url_label()
        self._refresh_state()
        self._update_footer()

    # ------------------------------------------------------------------ feed sets
    def _wire_feeds(self) -> None:
        for f in set(self.feeds) | set(self.status_feeds):
            if id(f) in self._wired:
                continue
            self._wired.add(id(f))
            f.history.connect(self._on_history)   # bound-method slots => GUI thread
            f.live.connect(self._on_live)
            f.state.connect(self._on_feed_state)

    def _unwire_feed(self, f) -> None:
        if id(f) not in self._wired:
            return
        self._wired.discard(id(f))
        for sig, slot in ((f.history, self._on_history), (f.live, self._on_live),
                          (f.state, self._on_feed_state)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

    def set_feeds(self, feeds: list[Feed], status_feeds: list[Feed], primary) -> None:
        """Swap the whole feed set (after connections change)."""
        old = set(self.feeds) | set(self.status_feeds)
        new = set(feeds) | set(status_feeds)
        for f in old - new:
            self._unwire_feed(f)
        self.feeds, self.status_feeds, self.primary = list(feeds), list(status_feeds), primary
        self._wire_feeds()
        self.reset_all()
        self.update_url_label()
        self._refresh_state()

    def add_feed(self, feed) -> None:
        """Attach an extra source (replay / dropped file)."""
        if feed in self.feeds:
            return
        self.feeds.append(feed)
        if feed not in self.status_feeds:
            self.status_feeds.append(feed)
        self._wire_feeds()
        self.update_url_label()
        self._refresh_state()

    def remove_feed(self, feed) -> None:
        if feed not in self.feeds:
            return
        self._unwire_feed(feed)
        self.feeds.remove(feed)
        if feed in self.status_feeds:
            self.status_feeds.remove(feed)
        if self.primary is feed:
            self.primary = self.feeds[0] if self.feeds else feed
        self.reset_all()
        self.update_url_label()
        self._refresh_state()

    # ------------------------------------------------------------------ appearance
    def set_theme(self, t: Theme) -> None:
        self.t = t
        self.delegate.set_theme(t)
        self.led.set_theme(t)
        self.spark.set_theme(t)
        for lvl, color in (("error", t.err), ("warning", t.warn), ("info", t.info)):
            self.chips[lvl].setStyleSheet(
                f"QPushButton:checked {{ color: {color}; border-color: {rgba(color, 0.6)}; "
                f"background: {rgba(color, 0.12)}; }}")
        self.table.viewport().update()
        self._tick()

    def set_density(self, row_h: int) -> None:
        self.delegate.row_h = row_h
        self.table.verticalHeader().setDefaultSectionSize(row_h)
        self.table.viewport().update()

    def set_active(self, on: bool) -> None:
        self.setProperty("active", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def update_url_label(self) -> None:
        fm = self.url_lbl.fontMetrics()
        if self.scope != "all":
            text = self.primary.url
        else:
            urls = [f.url.replace("http://", "") for f in self.feeds]
            text = " + ".join(urls[:3]) + (f" +{len(urls) - 3} more" if len(urls) > 3 else "")
        self.url_lbl.setText(fm.elidedText(text, Qt.TextElideMode.ElideMiddle, 320))
        self.url_lbl.setToolTip(" + ".join(f.url for f in self.feeds) if self.scope == "all" else text)

    def _setup_columns(self) -> None:
        hh = self.table.horizontalHeader()
        hh.setStretchLastSection(False)
        hh.setHighlightSections(False)
        hh.setSectionsClickable(False)
        widths = {C_STRIPE: 10, C_TIME: 96, C_SRC: 52, C_CAT: 104, C_METHOD: 66, C_STATUS: 70,
                  C_LAT: 92, C_USER: 110, C_VIA: 76}
        for c, w in widths.items():
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(c, w)
        hh.setSectionResizeMode(C_REQ, QHeaderView.ResizeMode.Stretch)
        self._apply_columns()

    def _apply_columns(self) -> None:
        for c, vis in self._col_visible.items():
            self.table.setColumnHidden(c, not vis)

    # --------------------------------------------------------------------- scope
    def set_scope(self, scope: str) -> None:
        self.scope = scope
        self._col_visible[C_SRC] = scope == "all"
        self._apply_columns()
        self._update_scope_label()
        self._recount()
        self._refilter()

    def _update_scope_label(self) -> None:
        self.scope_btn.setText(f"Origin: {SCOPES[self.scope]} ▾")
        self.scope_btn.setToolTip("FE = events posted by the browser (via=browser) · BE = everything else")

    def _scope_ok(self, r: LogRow) -> bool:
        return self.scope == "all" or r.origin == self.scope

    # ------------------------------------------------------------------- filtering
    def set_global_filter(self, text: str) -> None:
        self._global = text
        self._refilter()

    def _toggle_level(self, lvl: str, on: bool) -> None:
        (self.levels_on.add if on else self.levels_on.discard)(lvl)
        self._refilter()

    def _build_cat_menu(self) -> None:
        self.cat_menu.clear()
        allact = self.cat_menu.addAction("Show all categories")
        allact.triggered.connect(lambda: (self.cats_off.clear(), self._refilter()))
        self.cat_menu.addSeparator()
        for cat, n in self.cat_counts.most_common():
            a = QAction(f"{cat_label(cat)}   ·   {n:,}", self.cat_menu, checkable=True)
            a.setChecked(cat not in self.cats_off)
            a.toggled.connect(lambda on, c=cat: (self.cats_off.discard(c) if on else self.cats_off.add(c),
                                                 self._refilter()))
            self.cat_menu.addAction(a)

    def _ctx(self) -> Ctx:
        return Ctx(time.time(), self.pins)

    def _passes(self, r: LogRow, ctx: Ctx) -> bool:
        return (self._scope_ok(r) and r.level in self.levels_on and r.category not in self.cats_off
                and (self._since_ts is None or (r.ts and r.ts >= self._since_ts))
                and self._qg.matches(r, ctx) and self._ql.matches(r, ctx))

    def _parse_queries(self) -> None:
        self._qg = parse(self._global)
        self._ql = parse(self.search.text())
        bad = bool(self._ql.errors)
        if self.search.property("invalid") != bad:
            self.search.setProperty("invalid", bad)
            self.search.style().unpolish(self.search)
            self.search.style().polish(self.search)
        self.search.setToolTip("\n".join(self._ql.errors))
        self.cat_btn.setText("Categories ▾" if not self.cats_off else f"Categories ({len(self.cats_off)} hidden) ▾")
        self.delegate.set_highlight(self._highlight_terms())

    _HL_FIELDS = {"path", "user", "action", "detail", "meta", "deep", "cat", "p", "u", "c"}

    def _highlight_terms(self) -> list[str]:
        """Literal substrings worth highlighting in the REQUEST column."""
        terms: list[str] = []
        for tok in tokenize(self._ql.raw):
            t = tok.strip("'\"")
            if not t or t[0] in "-/!":
                continue
            fm = t.split(":", 1)
            if len(fm) == 2 and fm[0].lower() in self._HL_FIELDS:
                v = fm[1].strip("'\"")
                if len(v) >= 2 and not (v.startswith("/") and v.endswith("/") and len(v) > 2):
                    terms.append(v)
            elif ":" not in t and len(t) >= 2 and not (t.startswith("/") and t.endswith("/")):
                terms.append(t)
        return terms[:8]

    def _refilter(self) -> None:
        self._parse_queries()
        ctx = self._ctx()
        rows = [r for r in self.store if self._passes(r, ctx)]
        cur = self._current_row()
        sm = self.table.selectionModel()
        sm.blockSignals(True)
        try:
            self.model.reset(rows)
            if cur is not None:
                for i in range(len(rows) - 1, -1, -1):
                    if rows[i].key == cur.key:
                        self.table.setCurrentIndex(self.model.index(i, C_REQ))
                        break
        finally:
            sm.blockSignals(False)
        if self.follow:
            self.table.scrollToBottom()
        self._update_footer()

    def _recount(self) -> None:
        self.level_counts = Counter()
        self.cat_counts = Counter()
        for r in self.store:
            if self._scope_ok(r):
                self.level_counts[r.level] += 1
                self.cat_counts[r.category] += 1

    def _current_row(self) -> LogRow | None:
        i = self.table.currentIndex()
        return self.model.rows[i.row()] if i.isValid() and i.row() < len(self.model.rows) else None

    # ---------------------------------------------------------------------- ingest
    @Slot(object)
    def _on_history(self, rows) -> None:
        self._enqueue(rows, False)

    @Slot(object)
    def _on_live(self, rows) -> None:
        self._enqueue(rows, True)

    @Slot(str, str)
    def _on_feed_state(self, _state: str, _msg: str) -> None:
        self._refresh_state()

    def _enqueue(self, rows: list[LogRow], live: bool) -> None:
        self._inbox.extend((r, live) for r in rows)
        if len(self._inbox) > INBOX_CAP:
            del self._inbox[: len(self._inbox) - INBOX_CAP]

    def _flush(self) -> None:
        if self.paused or not self._inbox:
            return
        batch, self._inbox = self._inbox, []
        fresh: list[LogRow] = []
        live_n = live_bad = 0
        for r, live in batch:
            k = r.key
            if k in self._keys:
                continue
            self._keys.add(k)
            fresh.append(r)
            if live and self._scope_ok(r):
                live_n += 1
                live_bad += r.level != "info"
        if not fresh:
            self._update_footer()
            return
        fresh.sort(key=lambda r: (r.ts, r.id))
        last_ts = self.store[-1].ts if self.store else 0.0
        rebuild = bool(self.store) and fresh[0].ts < last_ts - 2.0
        self.store.extend(fresh)
        if rebuild:
            self.store.sort(key=lambda r: (r.ts, r.id))
        trimmed = len(self.store) > CAP
        if trimmed:
            drop, self.store = self.store[: len(self.store) - CAP], self.store[len(self.store) - CAP:]
            self._keys.difference_update(r.key for r in drop)
        if rebuild or trimmed:
            self._recount()
            self._refilter()
        else:
            for r in fresh:
                if self._scope_ok(r):
                    self.level_counts[r.level] += 1
                    self.cat_counts[r.category] += 1
            ctx = self._ctx()
            vis = [r for r in fresh if self._passes(r, ctx)]
            self.model.append_many(vis)
            if vis:
                if self.follow:
                    self.table.scrollToBottom()
                else:
                    self._unseen += len(vis)
        if live_n:
            self.rate.push(live_n)
            if live_bad:
                self.err_rate.push(live_bad)
        self._update_footer()

    # ------------------------------------------------------------------- behaviour
    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if self.pause_btn.isChecked() != paused:
            self.pause_btn.blockSignals(True)
            self.pause_btn.setChecked(paused)
            self.pause_btn.blockSignals(False)
        self.pause_btn.setText("Resume" if paused else "Pause")
        if not paused:
            self._flush()
        self._refresh_state()
        self._update_footer()

    def set_follow(self, on: bool) -> None:
        self.follow = on
        if self.follow_btn.isChecked() != on:
            self.follow_btn.blockSignals(True)
            self.follow_btn.setChecked(on)
            self.follow_btn.blockSignals(False)
        if on:
            self._unseen = 0
            self.table.scrollToBottom()
        self._update_footer()

    def _sync_follow(self) -> None:
        sb = self.table.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 3
        if at_bottom != self.follow:
            self.set_follow(at_bottom)

    # ------------------------------------------------------------- scrub / bookmark
    def _on_scrub(self, frac: float) -> None:
        """Click on the throughput sparkline: keep only rows newer than that point."""
        if self._since_ts is not None:
            self._since_ts = None
            self.notice.emit(f"{self.title_lbl.text()}: time window cleared")
        else:
            secs_ago = (1.0 - frac) * 60.0
            self._since_ts = time.time() - secs_ago
            self.notice.emit(f"{self.title_lbl.text()}: showing last {secs_ago:.0f} s — click sparkline again to clear")
        self._refilter()
        self._update_footer()

    def _emit_bookmark(self) -> None:
        r = self._current_row()
        if r is not None and r.ts:
            self.bookmarkRequested.emit(r.ts)

    def jump_to_ts(self, ts: float) -> bool:
        """Scroll to + select the stored row nearest to `ts`."""
        best_i, best_d = -1, float("inf")
        for i, r in enumerate(self.store):
            d = abs(r.ts - ts)
            if d < best_d:
                best_i, best_d = i, d
        if best_i < 0:
            return False
        target = self.store[best_i]
        for i, r in enumerate(self.model.rows):
            if r.key == target.key:
                idx = self.model.index(i, C_REQ)
                self.table.setCurrentIndex(idx)
                self.table.scrollTo(idx, QAbstractItemView.ScrollHint.PositionAtCenter)
                return True
        return False

    def clear_view(self, notify: bool = True) -> None:
        self.store.clear()
        self._inbox.clear()
        self.level_counts = Counter()
        self.cat_counts = Counter()
        self._unseen = 0
        self.model.reset([])
        self.rowSelected.emit(None)
        self._update_footer()
        if notify:
            self.notice.emit(f"{self.title_lbl.text()}: view cleared")

    def reset_all(self) -> None:
        """Clear and forget de-dup keys (after a server purge / reconnect to a new URL)."""
        self._keys.clear()
        self.clear_view(notify=False)

    def refresh(self) -> None:
        self._keys.clear()
        self.store.clear()
        self.level_counts = Counter()
        self.cat_counts = Counter()
        self.model.reset([])
        for f in self.feeds:
            f.refresh()
        self._update_footer()

    def on_pins_changed(self) -> None:
        if "pinned" in (self.search.text() + self._global):
            self._refilter()
        self.table.viewport().update()

    def toggle_pin(self) -> None:
        rows = self.selected_rows()
        if not rows:
            return
        if all(r.key in self.pins for r in rows):
            for r in rows:
                self.pins.discard(r.key)
        else:
            for r in rows:
                self.pins.add(r.key)
        self.pinsChanged.emit()

    def add_filter_token(self, token: str) -> None:
        toks = self.search.text().split()
        if token not in toks:
            self.search.setText((self.search.text().strip() + " " + token).strip())

    def focus_search(self) -> None:
        self.activated.emit(self)
        self.search.setFocus()
        self.search.selectAll()

    # -------------------------------------------------------------------- readouts
    def selected_rows(self) -> list[LogRow]:
        idx = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.model.rows[i] for i in idx if i < len(self.model.rows)]

    def visible_rows(self) -> list[LogRow]:
        return self.model.rows

    def _scope_tail(self, n: int) -> list[LogRow]:
        out: list[LogRow] = []
        for r in reversed(self.store):
            if self._scope_ok(r):
                out.append(r)
                if len(out) >= n:
                    break
        return out

    def _tick(self) -> None:
        series = self.rate.series(60)
        self.spark.set_values(series, self.err_rate.series(60))
        s = summarize(self._scope_tail(500))
        t = self.t
        err_color = t.err if s["err_pct"] >= 10 else (t.warn if s["err_pct"] >= 3 else t.text)
        self.stats_lbl.setText(
            f"<span style='color:{t.faint}'>rate</span> <b>{sum(series[-5:]) / 5:.1f}/s</b> &nbsp;"
            f"<span style='color:{t.faint}'>issues</span> <b style='color:{err_color}'>{s['err_pct']:.1f}%</b> &nbsp;"
            f"<span style='color:{t.faint}'>p95</span> <b>{fmt_ms(s['p95'])}</b> &nbsp;")

    def _update_footer(self) -> None:
        in_scope = sum(self.level_counts.values())
        for lvl, label in LEVELS:
            self.chips[lvl].setText(f"{label} {self.level_counts.get(lvl, 0):,}")
        buffered = len(self._inbox) if self.paused else 0
        filtered = len(self.model.rows) != in_scope or self._since_ts is not None
        extra = f" · ⏱ last {time.time() - self._since_ts:.0f}s" if self._since_ts else ""
        self.count_lbl.setText(
            (f"{len(self.model.rows):,} of {in_scope:,} shown" if filtered else f"{in_scope:,} rows")
            + extra + (f" · {buffered:,} buffered" if buffered else ""))
        self.follow_btn.setText(f"↓ {self._unseen:,} new" if (not self.follow and self._unseen) else "Follow")

    def _refresh_state(self) -> None:
        states = [f.last_state for f in self.status_feeds]
        order = ["error", "offline", "connecting", "polling", "live", "idle"]
        worst = min((s for s, _ in states), key=lambda s: order.index(s) if s in order else 0, default="idle")
        msg = next((m for s, m in states if s == worst and m), "")
        if self.paused:
            self.led.set_state("paused")
            self.state_lbl.setText("paused")
            return
        self.led.set_state(worst)
        label = {"live": "live", "polling": "polling", "connecting": "connecting…",
                 "offline": "offline", "error": "error", "idle": ""}[worst]
        self.state_lbl.setText(label + (f" — {msg}" if msg and worst in ("offline", "error", "polling") else ""))
        self.state_lbl.setToolTip(msg)

    # --------------------------------------------------------------------- actions
    def _on_current(self, cur: QModelIndex, _prev: QModelIndex) -> None:
        if cur.isValid() and cur.row() < len(self.model.rows):
            self.rowSelected.emit(self.model.rows[cur.row()])

    def copy_selected(self) -> None:
        rows = self.selected_rows() or self.visible_rows()
        QApplication.clipboard().setText(ex.to_text(rows))
        self.notice.emit(f"Copied {len(rows):,} row{'s' if len(rows) != 1 else ''}")

    def export_visible(self) -> None:
        rows = list(self.visible_rows())
        if not rows:
            self.notice.emit("Nothing to export — no visible rows")
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path, flt = QFileDialog.getSaveFileName(
            self, "Export visible rows", f"rama-{self.key}-{stamp}.csv",
            "CSV (*.csv);;JSON (*.json);;NDJSON (*.ndjson)")
        if not path:
            return
        low = path.lower()
        if low.endswith(".json") or (not low.endswith((".csv", ".ndjson")) and "JSON (" in flt and "NDJSON" not in flt):
            data = ex.to_json(rows)
        elif low.endswith(".ndjson") or "NDJSON" in flt:
            data = ex.to_ndjson(rows)
        else:
            data = ex.to_csv(rows)
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(data)
            self.notice.emit(f"Exported {len(rows):,} rows → {path}")
        except OSError as e:
            self.notice.emit(f"Export failed — {e}")

    def _build_more_menu(self) -> None:
        m = self.more_menu
        m.clear()
        m.addAction("Refresh from server").triggered.connect(self.refresh)
        m.addAction("Server export — all rows, CSV…").triggered.connect(self._server_export)
        m.addSeparator()
        cols = m.addMenu("Columns")
        for c in (C_SRC, C_USER, C_VIA):
            a = QAction(HEADERS[c].title(), cols, checkable=True)
            a.setChecked(self._col_visible[c])
            a.toggled.connect(lambda on, cc=c: (self._col_visible.__setitem__(cc, on), self._apply_columns()))
            cols.addAction(a)
        m.addSeparator()
        purge = m.addAction("Purge my rows on the server")
        purge.setToolTip("DELETE /api/logs?scope=own — runs immediately")
        purge.triggered.connect(self.primary.purge)

    def _server_export(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path, _ = QFileDialog.getSaveFileName(self, "Export activity log", f"rama-logs-{stamp}.csv", "CSV (*.csv)")
        if path:
            self.primary.export_csv(path)

    def _row_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        r: LogRow = idx.data(ROW_ROLE)
        method, target = r.display
        m = QMenu(self)
        m.addAction("Copy line").triggered.connect(lambda: QApplication.clipboard().setText(ex.format_line(r)))
        m.addAction("Copy as JSON").triggered.connect(lambda: QApplication.clipboard().setText(ex.to_json([r])))
        curl = ex.to_curl(r, self.primary.url)
        if curl:
            m.addAction("Copy as cURL").triggered.connect(lambda: QApplication.clipboard().setText(curl))
        pinned = r.key in self.pins
        m.addAction("Unpin  (P)" if pinned else "Pin  (P)").triggered.connect(self.toggle_pin)
        if r.trace_id:
            m.addAction(f"Show trace · {r.trace_id[:18]}").triggered.connect(
                lambda _c=False: self.add_filter_token(f'trace:"{r.trace_id}"'))
            m.addAction("Copy trace id").triggered.connect(
                lambda _c=False, t=r.trace_id: QApplication.clipboard().setText(t))
        m.addAction("Find similar rows").triggered.connect(
            lambda _c=False: self.add_filter_token(self._similar_token(r)))
        m.addSeparator()
        for label, tok in self._filter_options(r, method, target):
            sub = QMenu(label, m)
            sub.addAction("Show only").triggered.connect(lambda _c=False, t=tok: self.add_filter_token(t))
            sub.addAction("Hide").triggered.connect(lambda _c=False, t=tok: self.add_filter_token("-" + t))
            m.addMenu(sub)
        m.exec(self.table.viewport().mapToGlobal(pos))

    @staticmethod
    def _similar_token(r: LogRow) -> str:
        """Filter approximating 'more rows like this one' (endpoint + status class)."""
        parts = []
        if r.category:
            parts.append(f"cat:{r.category}")
        tok = filter_token(r)
        if tok.startswith("path:") or tok.startswith('path:"'):
            parts.append(tok)
        if r.status is not None:
            parts.append(f"status:{r.status // 100}xx")
        elif r.level != "info":
            parts.append(f"level:{r.level}")
        return " ".join(parts) or "is:failed"

    @staticmethod
    def _filter_options(r: LogRow, method: str, target: str) -> list[tuple[str, str]]:
        opts = []
        if r.category:
            opts.append((f"category · {r.category}", f"cat:{quote_value(r.category)}"))
        if target.startswith("/"):
            opts.append((f"path · {target.split('?')[0]}", f"path:{quote_value(target.split('?')[0])}"))
        if r.status is not None:
            opts.append((f"status · {r.status}", f"status:{r.status}"))
        if r.who:
            opts.append((f"user · {r.who}", f"user:{quote_value(r.who)}"))
        if method:
            opts.append((f"method · {method}", f"method:{method}"))
        return opts

    def _show_help(self) -> None:
        d = QDialog(self)
        d.setWindowTitle("Filter syntax")
        lay = QVBoxLayout(d)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)
        t = self.t
        rows = "".join(
            f"<tr><td style='padding:3px 18px 3px 0'><code style='color:{t.accent}'>{a}</code></td>"
            f"<td style='color:{t.muted}'>{b}</td></tr>" for a, b in HELP_ROWS)
        lbl = QLabel(f"<div style='font-size:14px;font-weight:600'>Filter syntax</div>"
                     f"<div style='color:{t.muted};margin:4px 0 10px'>Terms are combined with AND. "
                     f"Applies to this pane on top of the global filter.</div><table>{rows}</table>")
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(lbl)
        d.setMinimumWidth(520)
        d.exec()
