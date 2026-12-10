"""Master Log GUI — window, layout modes, global filter, theming, command palette.

MasterLogWidget is a plain QWidget so it can also be embedded in another shell
(e.g. AppShell.build_main_page) — MasterLogWindow is just a thin QMainWindow around it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, Slot
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QFrame,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QPushButton, QScrollArea,
                               QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

# rama_shell_v5 lives in the repo's one_wireframe/ package. Optional: without
# it the app falls back to its built-in midnight/daylight themes. Prefer an
# installed copy, else the source tree at <repo>/one_wireframe.
try:
    from rama_shell_v5 import (Prefs as _ShellPrefs, THEMES as _SHELL_THEMES,
                              UIStyle as _ShellUIStyle, WidgetShell as _ShellApp)
    SHELL = True
except ImportError:
    _candidate = Path(__file__).resolve().parents[2] / "one_wireframe"
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))
    try:
        from rama_shell_v5 import (Prefs as _ShellPrefs, THEMES as _SHELL_THEMES,
                                  UIStyle as _ShellUIStyle,
                                  WidgetShell as _ShellApp)
        SHELL = True
    except ImportError:
        SHELL = False
        _ShellPrefs = _ShellUIStyle = None
        _SHELL_THEMES = {}

from . import __version__
from .alerts import AlertEngine, AlertRulesDialog
from .connections import Connection, ConnectionsDialog, load_connections, save_connections
from .feed import Feed
from .inspector import Inspector
from .insights import InsightsView
from .palette import CommandPalette
from .pane import LogPane
from .query import parse
from .replay import DATA_EXTS, TEXT_EXTS, Recorder, ReplaySource
from .theme import (ACCENTS, ACCENT_AUTO, SANS, Theme, build_qss, make_theme,
                    theme_from_ui_colors)
from .widgets import Segmented, Toast, pill_icon

DEFAULT_FE = "http://localhost:5173"   # vite dev server (/api proxied)
DEFAULT_BE = "http://localhost:8798"   # rama_server
LAYOUTS = [("split", "Split"), ("merged", "Merged"), ("fe", "Frontend"), ("be", "Backend")]
PRESETS = [("Errors", "level:error,warn"), ("Slow", "latency:>500"), ("RAG", "cat:knowledge"),
           ("Chat", "cat:chat"), ("Auth", "cat:auth"), ("Pinned", "is:pinned")]
DENSITY = {"Comfortable": 28, "Compact": 22}


def _bool(v, default=True) -> bool:
    if v is None:
        return default
    return str(v).lower() in ("1", "true", "yes")


class MasterLogWidget(QWidget):
    def __init__(self, fe_url: str = DEFAULT_FE, be_url: str = DEFAULT_BE, *,
                 theme: str | None = None, accent: str | None = None, layout: str | None = None,
                 ui=None, parent: QWidget | None = None,
                 settings_key: str | None = None, connections: list[Connection] | None = None):
        super().__init__(parent)
        self.setObjectName("root")
        self.settings = QSettings("Rama", settings_key or "MasterLogGUI")
        self._ui = ui  # rama_shell_v5 UIStyle, or None for built-in themes
        if ui is not None:
            if theme:
                ui.prefs.set("theme", theme)
            self.theme_name = str(ui.prefs["theme"])
            acc = accent or str(self.settings.value("accent", ACCENT_AUTO))
            self.accent_name = acc if acc in ACCENTS or acc == ACCENT_AUTO else ACCENT_AUTO
        else:
            self.theme_name = theme or str(self.settings.value("theme", "midnight"))
            self.accent_name = accent or str(self.settings.value("accent", "Indigo"))
            if self.accent_name not in ACCENTS:
                self.accent_name = "Indigo"
        self.density = str(self.settings.value("density", "Comfortable"))
        if self.density not in DENSITY:
            self.density = "Comfortable"
        self.theme: Theme = self._build_theme()
        self.pins: set = set()
        self._commands: list[tuple[str, str, object]] = []

        # ------------------------------------------------------------- data feeds
        if connections is not None:
            self.connections = connections
        else:
            self.connections = load_connections(self.settings)
            if fe_url != DEFAULT_FE or be_url != DEFAULT_BE:
                # explicit CLI/env URLs win over saved connections for the main pair
                if self.connections and self.connections[0].name == "main":
                    self.connections[0] = Connection("main", fe_url, be_url)
                else:
                    self.connections.insert(0, Connection("main", fe_url, be_url))
        self._build_feeds()
        feeds = self.feeds
        rh = DENSITY[self.density]
        self.fe_pane = LogPane("fe", "Frontend", "FE", feeds, feeds, self.fe_feed, self.theme, self.pins, rh)
        self.be_pane = LogPane("be", "Backend", "BE", feeds, feeds, self.be_feed, self.theme, self.pins, rh)
        self.all_pane = LogPane("all", "Merged timeline", "all", feeds, feeds, self.be_feed, self.theme, self.pins, rh)
        self.panes = [self.fe_pane, self.be_pane, self.all_pane]
        self.active: LogPane = self.fe_pane

        # ------------------------------------------------- extras: alerts / replay / bookmarks
        self.alerts = AlertEngine(self.settings, self)
        self.alerts.alerted.connect(self._on_alert)
        self.recorder = Recorder()
        self.replay_sources: list[ReplaySource] = []
        self._mini = None
        try:
            self.bookmarks: list[dict] = json.loads(str(self.settings.value("bookmarks", "[]")))
        except (ValueError, TypeError):
            self.bookmarks = []
        self._presets: list[dict] = self._load_presets()

        # ------------------------------------------------------------------ chrome
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        header = QFrame()
        header.setObjectName("topbar")
        bar = QHBoxLayout(header)
        bar.setContentsMargins(18, 14, 18, 14)
        bar.setSpacing(12)
        self.brand = QLabel()
        self.brand.setObjectName("brand")
        self.brand.setTextFormat(Qt.TextFormat.RichText)
        self.sub = QLabel(f"OBSERVABILITY  ·  LIVE TELEMETRY  ·  v{__version__}")
        self.sub.setObjectName("subtitle")
        brand_group = QWidget()
        brand_layout = QVBoxLayout(brand_group)
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(3)
        brand_layout.addWidget(self.brand)
        brand_layout.addWidget(self.sub)
        self.layout_seg = Segmented(LAYOUTS)
        self.layout_seg.changed.connect(self.set_layout_mode)
        self.pause_all = QPushButton("Pause all")
        self.pause_all.setCheckable(True)
        self.pause_all.toggled.connect(self._pause_all)
        self.details_btn = QPushButton("Details")
        self.details_btn.setCheckable(True)
        self.details_btn.toggled.connect(self._toggle_dock)
        self.appear_btn = QToolButton()
        self.appear_btn.setText("Appearance ▾")
        self.appear_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.appear_btn.setMenu(self._build_appearance_menu())
        self.conn_btn = QPushButton("Connections")
        self.conn_btn.clicked.connect(self.edit_connections)
        self.cmd_btn = QPushButton("Ctrl K")
        self.cmd_btn.setToolTip("Command palette")
        self.cmd_btn.clicked.connect(self.open_palette)
        bar.addWidget(brand_group)
        bar.addSpacing(24)
        bar.addWidget(self.layout_seg)
        bar.addStretch(1)
        for w in (self.pause_all, self.details_btn, self.appear_btn, self.conn_btn, self.cmd_btn):
            bar.addWidget(w)
        root.addWidget(header)

        filter_panel = QFrame()
        filter_panel.setObjectName("filterPanel")
        filter_layout = QVBoxLayout(filter_panel)
        filter_layout.setContentsMargins(14, 12, 14, 12)
        filter_layout.setSpacing(9)
        frow = QHBoxLayout()
        frow.setSpacing(8)
        self._frow = frow
        self.global_edit = QLineEdit()
        self.global_edit.setPlaceholderText("Filter every pane at once…   e.g.  cat:knowledge latency:>500   (Ctrl+Shift+F)")
        self.global_edit.setClearButtonEnabled(True)
        self._gdebounce = QTimer(self)
        self._gdebounce.setSingleShot(True)
        self._gdebounce.setInterval(160)
        self._gdebounce.timeout.connect(self._apply_global)
        self.global_edit.textChanged.connect(lambda _t: self._gdebounce.start())
        frow.addWidget(self.global_edit, 1)
        self.preset_btns: dict[str, QPushButton] = {}
        self._preset_widgets: list[QPushButton] = []
        self._rebuild_presets()
        pm = QToolButton()
        pm.setText("Presets ▾")
        pm.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        pm.setMenu(self._build_presets_menu())
        frow.addWidget(pm)
        self.window_combo = QComboBox()
        self.window_combo.addItems(["Window: all", "Window: 15m", "Window: 1h", "Window: 6h",
                                    "Window: 24h", "Window: custom…"])
        self.window_combo.setToolTip("Limit every pane to rows from the last N (sets an age: filter)")
        self.window_combo.currentIndexChanged.connect(self._apply_window)
        frow.addWidget(self.window_combo)
        root.addWidget(filter_panel)
        filter_layout.addLayout(frow)

        # ------------------------------------------------------------------- body
        self.vsplit = QSplitter(Qt.Orientation.Vertical)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.setHandleWidth(12)
        self.hsplit = QSplitter(Qt.Orientation.Horizontal)
        self.hsplit.setChildrenCollapsible(False)
        self.hsplit.setHandleWidth(12)
        for p in self.panes:
            self.hsplit.addWidget(p)
        self.vsplit.addWidget(self.hsplit)

        self.dock = QFrame()
        self.dock.setObjectName("dock")
        dl = QVBoxLayout(self.dock)
        dl.setContentsMargins(18, 16, 18, 16)
        dl.setSpacing(12)
        self.dock_seg = Segmented([("inspector", "Inspector"), ("insights", "Insights")], compact=True)
        dl.addWidget(self.dock_seg)
        self.dock_stack = QStackedWidget()
        self.inspector = Inspector(self.theme)
        self.insights = InsightsView(self.theme)
        self.dock_stack.addWidget(self.inspector)
        self.dock_stack.addWidget(self.insights)
        dl.addWidget(self.dock_stack, 1)
        self.dock_seg.changed.connect(self._dock_tab)
        self.vsplit.addWidget(self.dock)
        self.vsplit.setStretchFactor(0, 3)
        self.vsplit.setStretchFactor(1, 1)
        self.page_scroll = QScrollArea()
        self.page_scroll.setObjectName("pageScroll")
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.page_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.page_scroll_content = QWidget()
        self.page_scroll_content.setMinimumHeight(680)
        page_layout = QVBoxLayout(self.page_scroll_content)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.addWidget(self.vsplit, 1)
        self.page_scroll.setWidget(self.page_scroll_content)
        root.addWidget(self.page_scroll, 1)

        self.toast = Toast(self)

        # ----------------------------------------------------------------- wiring
        for p in self.panes:
            p.rowSelected.connect(lambda row, pane=p: self._on_row(pane, row))
            p.activated.connect(self._set_active)
            p.notice.connect(self.toast.show_message)
            p.pinsChanged.connect(self._pins_changed)
            p.bookmarkRequested.connect(self._add_bookmark)
        for f in feeds:
            self._attach_feed(f)
        self.inspector.filterRequested.connect(self._filter_active)
        self.inspector.pinRequested.connect(self._pin_row)
        self.insights.filterRequested.connect(self._filter_active)
        self._insight_timer = QTimer(self)
        self._insight_timer.setInterval(1500)
        self._insight_timer.timeout.connect(self._refresh_insights)
        self._insight_timer.start()

        self._register_commands()
        self.apply_theme(self.theme_name, self.accent_name, save=False)
        if self._ui is not None:
            self._ui.watch(self, self._sync_shell_theme)
        self.dock_seg.set_current("inspector")
        self.details_btn.setChecked(_bool(self.settings.value("dock_visible"), True))
        self._toggle_dock(self.details_btn.isChecked())
        mode = layout or str(self.settings.value("layout", "split"))
        self.set_layout_mode(mode if mode in dict(LAYOUTS) else "split")
        self._set_active(self.active)
        self.vsplit.setSizes([620, 250])

        self.setAcceptDrops(True)
        for f in self.feeds:
            f.start()

    @Slot(int)
    def _on_purged(self, _n: int) -> None:
        for pane in self.panes:
            pane.refresh()

    # ------------------------------------------------------------------ lifecycle
    def shutdown(self) -> None:
        self.recorder.stop()
        for f in self.feeds:
            f.stop()
        for s in self.replay_sources:
            s.stop()
        self._mini = None

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self.toast.reposition()

    # ------------------------------------------------------------------ feeds / connections
    def _build_feeds(self) -> None:
        self.feeds: list[Feed] = []
        self.conn_feeds: dict[str, list[Feed]] = {}
        for c in self.connections:
            pair = [Feed(f"{c.name}:fe", c.fe, conn=c.name),
                    Feed(f"{c.name}:be", c.be, conn=c.name)]
            self.conn_feeds[c.name] = pair
            self.feeds.extend(pair)
        self.fe_feed = self.feeds[0]
        self.be_feed = self.feeds[1] if len(self.feeds) > 1 else self.feeds[0]

    def _attach_feed(self, f) -> None:
        f.notice.connect(self.toast.show_message)
        f.purged.connect(self._on_purged)
        f.live.connect(self.recorder.write)
        f.history.connect(self.recorder.write)
        f.live.connect(self.alerts.ingest)

    def _feeds_for_conn(self, name: str) -> list[Feed]:
        return self.conn_feeds.get(name, [])

    def _conn_state(self, name: str):
        """(status text, paused) for the Connections dialog."""
        feeds = self._feeds_for_conn(name)
        if not feeds:
            return ("—", False)
        order = ["error", "offline", "connecting", "polling", "live", "idle"]
        states = [f.last_state for f in feeds]
        worst = min((s for s, _ in states), key=lambda s: order.index(s) if s in order else 0,
                    default=("idle", ""))
        paused = any(not f.enabled for f in feeds)
        label = {"live": "live", "polling": "polling", "connecting": "connecting…",
                 "offline": "offline", "error": "error", "idle": "idle"}.get(worst[0], worst[0])
        msg = worst[1]
        return (label + (f" — {msg}" if msg and worst[0] in ("offline", "error", "polling") else ""), paused)

    def _pause_conn(self, name: str, on: bool) -> None:
        for f in self._feeds_for_conn(name):
            f.set_enabled(not on)
        self.toast.show_message(f"{name}: {'paused' if on else 'resumed'}")

    def _reconnect_conn(self, name: str) -> None:
        for f in self._feeds_for_conn(name):
            f.set_url(f.url)
        self.toast.show_message(f"{name}: reconnecting…")

    def apply_connections(self, conns: list[Connection]) -> None:
        for f in self.feeds:
            f.stop()
        self.connections = conns
        save_connections(self.settings, conns)
        self._build_feeds()
        for f in self.feeds:
            self._attach_feed(f)
            f.start()
        for p in self.panes:
            p.set_feeds(self.feeds, self.feeds, self.feeds[0])
        self.toast.show_message(f"{len(conns)} connection(s) — reconnecting…")

    # ------------------------------------------------------------------ presets
    def _load_presets(self) -> list[dict]:
        raw = self.settings.value("presets")
        if raw:
            try:
                data = json.loads(str(raw))
                if isinstance(data, list) and data:
                    return [{"label": str(d.get("label") or d.get("query", ""))[:24],
                             "query": str(d.get("query") or "")}
                            for d in data if isinstance(d, dict) and d.get("query")]
            except (ValueError, TypeError):
                pass
        return [{"label": label, "query": q} for label, q in PRESETS]

    def _save_presets(self) -> None:
        self.settings.setValue("presets", json.dumps(self._presets))

    def _preset_items(self) -> list[tuple[str, str]]:
        return [(p["label"], p["query"]) for p in self._presets]

    def _rebuild_presets(self) -> None:
        for w in self._preset_widgets:
            self._frow.removeWidget(w)
            w.deleteLater()
        self._preset_widgets.clear()
        self.preset_btns.clear()
        for label, q in self._preset_items():
            b = QPushButton(label)
            b.setProperty("chip", True)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(q)
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(
                lambda pos, qq=q, bb=b: self._preset_menu(qq, bb, pos))
            b.clicked.connect(lambda checked, qq=q: self.global_edit.setText(qq if checked else ""))
            self.preset_btns[q] = b
            self._preset_widgets.append(b)
            self._frow.addWidget(b)

    def _preset_menu(self, query: str, btn: QPushButton, pos) -> None:
        m = QMenu(btn)
        m.addAction("Delete preset").triggered.connect(lambda: self._delete_preset(query))
        m.exec(btn.mapToGlobal(pos))

    def _delete_preset(self, query: str) -> None:
        self._presets = [p for p in self._presets if p["query"] != query]
        self._save_presets()
        self._rebuild_presets()

    def _build_presets_menu(self) -> QMenu:
        m = QMenu(self)
        m.addAction("Save current filter as preset…").triggered.connect(self._save_preset)
        m.addAction("Manage presets…").triggered.connect(self._manage_presets)
        m.addSeparator()
        for label, q in self._preset_items():
            m.addAction(f"{label}   ({q})").triggered.connect(
                lambda _c=False, qq=q: self.global_edit.setText(qq))
        return m

    def _save_preset(self) -> None:
        q = self.global_edit.text().strip()
        if not q:
            self.toast.show_message("Type a filter first, then save it as a preset")
            return
        label, ok = QInputDialog.getText(self, "Save preset", "Name:", text=q[:24])
        if ok and label.strip():
            self._presets = [p for p in self._presets if p["query"] != q]
            self._presets.append({"label": label.strip()[:24], "query": q})
            self._save_presets()
            self._rebuild_presets()
            self.toast.show_message(f"Preset saved: {label.strip()}")

    def _manage_presets(self) -> None:
        d = QDialog(self)
        d.setWindowTitle("Filter presets")
        d.setMinimumSize(480, 320)
        lay = QVBoxLayout(d)
        lst = QListWidget()
        for p in self._presets:
            lst.addItem(QListWidgetItem(f"{p['label']}   —   {p['query']}"))
        lay.addWidget(lst, 1)
        row = QHBoxLayout()
        delete = QPushButton("Delete selected")

        def _del() -> None:
            row_i = lst.currentRow()
            if 0 <= row_i < len(self._presets):
                lst.takeItem(row_i)
                self._presets.pop(row_i)
        delete.clicked.connect(_del)
        row.addWidget(delete)
        row.addStretch(1)
        ok, cancel = QPushButton("Save"), QPushButton("Cancel")
        ok.setProperty("variant", "primary")
        ok.clicked.connect(d.accept)
        cancel.clicked.connect(d.reject)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)
        if d.exec() == QDialog.DialogCode.Accepted:
            self._save_presets()
            self._rebuild_presets()

    # ------------------------------------------------------------------ window picker
    _WINDOWS = [("all", None), ("15m", "15m"), ("1h", "1h"), ("6h", "6h"), ("24h", "24h")]

    def _apply_window(self, idx: int) -> None:
        if idx >= len(self._WINDOWS):
            # custom…
            text, ok = QInputDialog.getText(self, "Custom window", "Keep rows newer than (e.g. 30m, 2h):")
            dur = (text or "").strip()
            self.window_combo.blockSignals(True)
            self.window_combo.setCurrentIndex(0)
            self.window_combo.blockSignals(False)
            if not ok or not dur:
                return
            self._set_age_token(dur)
            return
        dur = self._WINDOWS[idx][1]
        self._set_age_token(dur)

    def _set_age_token(self, dur: str | None) -> None:
        toks = [t for t in self.global_edit.text().split()
                if not t.lower().startswith(("age:", "since:"))]
        if dur:
            toks.append(f"age:<'{dur}'")
        self.global_edit.setText(" ".join(toks))

    # ------------------------------------------------------------------ bookmarks
    def _emit_bookmark_active(self) -> None:
        r = self.active._current_row()
        if r is not None and r.ts:
            self._add_bookmark(r.ts)
        else:
            self.toast.show_message("Select a row first")

    def _add_bookmark(self, ts: float) -> None:
        label = datetime.fromtimestamp(ts).strftime("%H:%M:%S")
        pane = self.active.title_lbl.text()
        self.bookmarks.append({"ts": ts, "label": f"{pane} · {label}"})
        self.bookmarks = self.bookmarks[-50:]
        self.settings.setValue("bookmarks", json.dumps(self.bookmarks))
        self.toast.show_message(f"Bookmark saved — {label} ({pane})")

    def show_bookmarks(self) -> None:
        d = QDialog(self)
        d.setWindowTitle("Bookmarks")
        d.setMinimumSize(420, 300)
        lay = QVBoxLayout(d)
        lst = QListWidget()
        for i, b in enumerate(self.bookmarks):
            lst.addItem(QListWidgetItem(f"{b['label']}   {datetime.fromtimestamp(b['ts']):%Y-%m-%d %H:%M:%S}"))
        lay.addWidget(lst, 1)
        row = QHBoxLayout()
        jump, delete, clear = QPushButton("Jump to"), QPushButton("Delete"), QPushButton("Clear all")
        jump.clicked.connect(lambda: (self._jump_bookmark(lst.currentRow()), d.accept()))
        delete.clicked.connect(lambda: (self._del_bookmark(lst.currentRow()), d.accept()))
        clear.clicked.connect(lambda: (self.bookmarks.clear(),
                                       self.settings.setValue("bookmarks", "[]"), d.accept()))
        for b in (jump, delete, clear):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(d.accept)
        row.addWidget(close)
        lay.addLayout(row)
        lst.itemDoubleClicked.connect(lambda _i: (self._jump_bookmark(lst.currentRow()), d.accept()))
        d.exec()

    def _jump_bookmark(self, row: int) -> None:
        if 0 <= row < len(self.bookmarks):
            ts = self.bookmarks[row]["ts"]
            if self.active.jump_to_ts(ts):
                self.toast.show_message("Jumped to bookmark")
            else:
                self.toast.show_message("Bookmark outside the pane's buffer — refresh or widen the window")

    def _del_bookmark(self, row: int) -> None:
        if 0 <= row < len(self.bookmarks):
            self.bookmarks.pop(row)
            self.settings.setValue("bookmarks", json.dumps(self.bookmarks))

    # ------------------------------------------------------------------ alerts
    def _on_alert(self, payload: dict) -> None:
        rule, row = payload["rule"], payload["row"]
        method, target = row.display
        head = f"{method} {target}".strip() or row.action
        self.toast.show_message(f"⚠ {rule.name}: {head}"[:140], ms=6000)

    def edit_alerts(self) -> None:
        AlertRulesDialog(self.alerts, self).exec()

    # ------------------------------------------------------------------ replay / record
    def record_session(self) -> None:
        if self.recorder.active:
            self.recorder.stop()
            self.toast.show_message(f"Recording stopped — {self.recorder.count:,} rows → {self.recorder.path}")
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = os.path.join(os.getcwd(), f"rama-session-{stamp}.ndjson")
        self.recorder.start(path)
        self.toast.show_message(f"Recording to {path} — stop via Ctrl+K → Stop recording")

    def replay_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Replay log file", "", "Log files (*.ndjson *.jsonl *.json *.csv *.log *.txt);;All files (*)")
        if path:
            self._add_replay(path, speed=60.0, instant=False)

    def _add_replay(self, path: str, speed: float = 60.0, instant: bool = False,
                    name: str = "replay") -> None:
        src = ReplaySource(name)
        src.load(path, speed=speed, instant=instant)
        if not src.rows:
            self.toast.show_message("No rows found in that file")
            src.deleteLater()
            return
        self.replay_sources.append(src)
        for p in self.panes:
            p.add_feed(src)
        self.toast.show_message(f"Replaying {Path(path).name} ({len(src.rows):,} rows)")

    def clear_extra_feeds(self) -> None:
        for s in self.replay_sources:
            s.stop()
            for p in self.panes:
                p.remove_feed(s)
            s.deleteLater()
        self.replay_sources.clear()
        self.toast.show_message("Replay/file sources removed")

    # ------------------------------------------------------------------ drag & drop
    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if any(u.toLocalFile() and Path(u.toLocalFile()).suffix.lower() in DATA_EXTS | TEXT_EXTS
               for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        for u in e.mimeData().urls():
            path = u.toLocalFile()
            if path and Path(path).suffix.lower() in DATA_EXTS | TEXT_EXTS:
                self._add_replay(path, instant=True, name=f"file:{Path(path).name[:24]}")

    # -------------------------------------------------------------------- theming
    def _build_theme(self) -> Theme:
        """Current Theme: shell colours when a UIStyle is attached, else legacy pair."""
        if self._ui is not None:
            c = self._ui.colors
            acc = c["accent"] if self.accent_name == ACCENT_AUTO else ACCENTS.get(self.accent_name, c["accent"])
            return theme_from_ui_colors(self.theme_name, self._ui.theme.mode == "dark", c, accent=acc)
        return make_theme(self.theme_name, self.accent_name)

    def _apply_current_theme(self, save: bool = True) -> None:
        self.theme = self._build_theme()
        self.setStyleSheet(build_qss(self.theme))
        self.brand.setText(f"<span style='color:{self.theme.accent}'>●</span>&nbsp; Master Log")
        for p in self.panes:
            p.set_theme(self.theme)
        self.inspector.set_theme(self.theme)
        self.insights.set_theme(self.theme)
        self.appear_btn.setMenu(self._build_appearance_menu())
        if save:
            self.settings.setValue("theme", self.theme_name)
            self.settings.setValue("accent", self.accent_name)

    def apply_theme(self, theme: str | None, accent: str | None, save: bool = True) -> None:
        """Theme/accent entry point used by menus, palette and CLI.

        With a shell UIStyle attached, `theme` is a shell theme key and
        `accent` may be ACCENT_AUTO; changes flow through Prefs so every
        shell consumer (zoom, filters) stays in sync.
        """
        if self._ui is not None:
            if theme:
                self._ui.prefs.set("theme", theme)   # ui.changed -> _sync_shell_theme
            if accent is not None:
                self._set_accent(accent)
            if save and theme:
                self.settings.setValue("theme", theme)
            return
        if theme:
            self.theme_name = theme
        if accent:
            self.accent_name = accent if accent in ACCENTS else self.accent_name
        self._apply_current_theme(save)

    def _set_accent(self, name: str) -> None:
        name = name if name == ACCENT_AUTO or name in ACCENTS else ACCENT_AUTO
        if name == self.accent_name:
            return
        self.accent_name = name
        self.settings.setValue("accent", name)
        self._sync_shell_theme()

    def _sync_shell_theme(self) -> None:
        """Rebuild the app Theme from the shell palette (ui.watch callback)."""
        if self._ui is None:
            return
        self.theme_name = str(self._ui.prefs["theme"])
        self._apply_current_theme(save=False)

    def set_density(self, name: str) -> None:
        self.density = name
        self.appear_btn.setMenu(self._build_appearance_menu())
        for p in self.panes:
            p.set_density(DENSITY[name])
        self.settings.setValue("density", name)

    def _build_appearance_menu(self) -> QMenu:
        m = QMenu(self)
        th = m.addMenu("Theme")
        g = QActionGroup(th)
        theme_items = ([(k, t.name) for k, t in _SHELL_THEMES.items()]
                       if self._ui is not None else [("midnight", "Midnight"), ("daylight", "Daylight")])
        for key, label in theme_items:
            a = QAction(label, th, checkable=True)
            a.setChecked(key == self.theme_name)
            a.triggered.connect(lambda _c=False, k=key: self.apply_theme(k, None))
            g.addAction(a)
            th.addAction(a)
        ac = m.addMenu("Accent")
        g2 = QActionGroup(ac)
        accent_items = ([(ACCENT_AUTO, "Auto (theme)")] + list(ACCENTS.items())
                        if self._ui is not None else list(ACCENTS.items()))
        for name, col in accent_items:
            icon_color = getattr(self.theme, "accent", "#888888") if name == ACCENT_AUTO else col
            a = QAction(pill_icon(icon_color), name, ac, checkable=True)
            a.setChecked(name == self.accent_name)
            a.triggered.connect(lambda _c=False, n=name: self.apply_theme(None, n))
            g2.addAction(a)
            ac.addAction(a)
        de = m.addMenu("Row density")
        g3 = QActionGroup(de)
        for name in DENSITY:
            a = QAction(name, de, checkable=True)
            a.setChecked(name == self.density)
            a.triggered.connect(lambda _c=False, n=name: self.set_density(n))
            g3.addAction(a)
            de.addAction(a)
        return m

    # --------------------------------------------------------------------- layout
    def set_layout_mode(self, mode: str) -> None:
        vis = {"split": (True, True, False), "merged": (False, False, True),
               "fe": (True, False, False), "be": (False, True, False)}[mode]
        for pane, v in zip(self.panes, vis):
            pane.setVisible(v)
        self.layout_seg.set_current(mode)
        self.hsplit.setSizes([1000, 1000, 1000])
        self.settings.setValue("layout", mode)
        if self.active.isHidden():
            self._set_active(next(p for p in self.panes if not p.isHidden()))

    def _toggle_dock(self, on: bool) -> None:
        self.dock.setVisible(on)
        self.settings.setValue("dock_visible", on)

    def _dock_tab(self, key: str) -> None:
        self.dock_stack.setCurrentIndex(0 if key == "inspector" else 1)
        if key == "insights":
            self._refresh_insights()

    def show_dock_tab(self, key: str) -> None:
        self.details_btn.setChecked(True)
        self.dock_seg.set_current(key)
        self._dock_tab(key)

    # ------------------------------------------------------------ active pane / sync
    def _set_active(self, pane: LogPane) -> None:
        self.active = pane
        for p in self.panes:
            p.set_active(p is pane)
        self._refresh_insights()

    def _on_row(self, pane: LogPane, row) -> None:
        if row is None:
            if pane is self.active:
                self.inspector.clear()
            return
        self._set_active(pane)
        self.inspector.show_row(row, pane.primary.url, row.key in self.pins)

    def _pin_row(self, row) -> None:
        if row.key in self.pins:
            self.pins.discard(row.key)
        else:
            self.pins.add(row.key)
        self._pins_changed()

    def _pins_changed(self) -> None:
        for p in self.panes:
            p.on_pins_changed()
        cur = self.inspector.row
        if cur:
            self.inspector.show_row(cur, self.active.primary.url, cur.key in self.pins)

    def _filter_active(self, token: str) -> None:
        self.active.add_filter_token(token)
        self.toast.show_message(f"{self.active.title_lbl.text()}: filter {token}")

    def _refresh_insights(self) -> None:
        if not (self.dock.isVisible() and self.dock_stack.currentIndex() == 1):
            return
        rows = self.active.visible_rows()
        self.insights.update_rows(rows[-4000:], self.active.title_lbl.text())

    # ------------------------------------------------------------------- filtering
    def _apply_global(self) -> None:
        text = self.global_edit.text()
        bad = bool(parse(text).errors)
        if self.global_edit.property("invalid") != bad:
            self.global_edit.setProperty("invalid", bad)
            self.global_edit.style().unpolish(self.global_edit)
            self.global_edit.style().polish(self.global_edit)
        self.global_edit.setToolTip("\n".join(parse(text).errors))
        for q, b in self.preset_btns.items():
            b.blockSignals(True)
            b.setChecked(text.strip() == q)
            b.blockSignals(False)
        for p in self.panes:
            p.set_global_filter(text)

    def _pause_all(self, on: bool) -> None:
        self.pause_all.setText("Resume all" if on else "Pause all")
        for p in self.panes:
            p.set_paused(on)

    # ----------------------------------------------------------------- connections
    def edit_connections(self) -> None:
        d = ConnectionsDialog(self.connections, self._conn_state, self._pause_conn,
                              self._reconnect_conn, self)
        if d.exec() == QDialog.DialogCode.Accepted:
            self.apply_connections(d.connections())

    # ------------------------------------------------------------ commands / palette
    def _cmd(self, label: str, fn, shortcut: str | None = None) -> None:
        if shortcut:
            act = QAction(label, self)
            act.setShortcut(QKeySequence(shortcut))
            act.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            act.triggered.connect(lambda _c=False: fn())
            self.addAction(act)
        self._commands.append((label, shortcut or "", fn))

    def _register_commands(self) -> None:
        for i, (key, label) in enumerate(LAYOUTS, 1):
            self._cmd(f"Layout: {label}", lambda k=key: self.set_layout_mode(k), f"Ctrl+{i}")
        self._cmd("Pause / resume all", lambda: self.pause_all.toggle(), "Ctrl+Shift+P")
        self._cmd("Pause / resume active pane", lambda: self.active.set_paused(not self.active.paused))
        self._cmd("Jump to latest (follow)", lambda: self.active.set_follow(True))
        self._cmd("Clear active view", lambda: self.active.clear_view(), "Ctrl+L")
        self._cmd("Clear all views", lambda: [p.clear_view() for p in self.panes], "Ctrl+Shift+L")
        self._cmd("Export visible rows…", lambda: self.active.export_visible(), "Ctrl+E")
        self._cmd("Refresh all from server", lambda: [p.refresh() for p in self.panes], "Ctrl+R")
        self._cmd("Focus pane filter", lambda: self.active.focus_search(), "Ctrl+F")
        self._cmd("Focus global filter", lambda: (self.global_edit.setFocus(), self.global_edit.selectAll()),
                  "Ctrl+Shift+F")
        self._cmd("Next pane", self._next_pane, "F6")
        self._cmd("Toggle details panel", lambda: self.details_btn.toggle(), "Ctrl+I")
        self._cmd("Show Inspector", lambda: self.show_dock_tab("inspector"))
        self._cmd("Show Insights", lambda: self.show_dock_tab("insights"), "Ctrl+J")
        self._cmd("Pin / unpin selected row", lambda: self.active.toggle_pin())
        self._cmd("Bookmark current row  (Ctrl+B)", lambda: self._emit_bookmark_active())
        self._cmd("Bookmarks…", self.show_bookmarks)
        self._cmd("Connections…", self.edit_connections)
        self._cmd("New window", self.new_window, "Ctrl+N")
        self._cmd("Mini monitor", self.toggle_mini)
        self._cmd("Alert rules…", self.edit_alerts)
        self._cmd("Record session to NDJSON", self.record_session)
        self._cmd("Replay log file…", self.replay_file)
        self._cmd("Remove replay/file sources", self.clear_extra_feeds)
        self._cmd("Save current filter as preset…", self._save_preset)
        self._cmd("Compare time windows…",
                  lambda: (self.show_dock_tab("insights"), self.insights._compare()))
        for label, q in PRESETS:
            self._cmd(f"Filter: {label}  ({q})", lambda qq=q: self.global_edit.setText(qq))
        self._cmd("Filter: clear global filter", lambda: self.global_edit.setText(""))
        if self._ui is not None:
            for key, t in _SHELL_THEMES.items():
                self._cmd(f"Theme: {t.name}", lambda k=key: self.apply_theme(k, None))
            self._cmd(f"Accent: {ACCENT_AUTO}", lambda: self.apply_theme(None, ACCENT_AUTO))
        else:
            for key, label in (("midnight", "Midnight"), ("daylight", "Daylight")):
                self._cmd(f"Theme: {label}", lambda k=key: self.apply_theme(k, self.accent_name))
        for name in ACCENTS:
            self._cmd(f"Accent: {name}", lambda n=name: self.apply_theme(None if self._ui is not None else self.theme_name, n))
        for name in DENSITY:
            self._cmd(f"Density: {name}", lambda n=name: self.set_density(n))
        pal = QAction("Command palette", self)
        pal.setShortcut(QKeySequence("Ctrl+K"))
        pal.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        pal.triggered.connect(lambda _c=False: self.open_palette())
        self.addAction(pal)

    def open_palette(self) -> None:
        CommandPalette(self, self._commands).popup()

    def _next_pane(self) -> None:
        vis = [p for p in self.panes if not p.isHidden()]
        if vis:
            nxt = vis[(vis.index(self.active) + 1) % len(vis)] if self.active in vis else vis[0]
            self._set_active(nxt)
            nxt.table.setFocus()

    # --------------------------------------------------------------- multi-instance
    def new_window(self) -> None:
        """Open another independent Master Log window (own feeds + settings)."""
        inst = uuid.uuid4().hex[:6]
        win = MasterLogWindow(self.fe_feed.url, self.be_feed.url, ui=self._ui,
                              tag=inst[:4], settings_key=f"MasterLogGUI#{inst}",
                              connections=[Connection(c.name, c.fe, c.be) for c in self.connections])
        win.show()

    # --------------------------------------------------------------- mini monitor
    def toggle_mini(self) -> None:
        if self._mini is not None:
            self._mini.close()
            self._mini = None
            return
        self._mini = MiniMonitor(self)
        self._mini.show()


class MiniMonitor(QDialog):
    """Compact always-on-top strip: rate, issues, p95 and the latest error."""

    def __init__(self, widget: MasterLogWidget):
        super().__init__(widget.window(), Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.widget = widget
        t = widget.theme
        self.setStyleSheet(
            f"QDialog {{ background: {t.surface}; border: 1px solid {t.border_hi}; border-radius: 10px; }}"
            f"QLabel {{ color: {t.text}; font-family: {SANS}; }}")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        self.lbl = QLabel("starting…")
        self.lbl.setTextFormat(Qt.TextFormat.RichText)
        self.lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.lbl)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._refresh()
        self.adjustSize()

    def _refresh(self) -> None:
        from .stats import fmt_ms, summarize
        p = self.widget.active
        series = p.rate.series(60)
        s = summarize(p._scope_tail(500))
        err = next((r for r in reversed(p.store) if r.level == "error"), None)
        line = ""
        if err is not None:
            from . import export as ex
            line = f"<br><span style='color:{self.widget.theme.err}'>{ex.format_line(err)[:110]}</span>"
        self.lbl.setText(
            f"<span style='color:{self.widget.theme.faint}'>Master Log</span> &nbsp;"
            f"<b>{sum(series[-5:]) / 5:.1f}/s</b> &nbsp;"
            f"<span style='color:{self.widget.theme.err if s['err_pct'] >= 3 else self.widget.theme.text}'>"
            f"{s['err_pct']:.1f}% issues</span> &nbsp;"
            f"p95 <b>{fmt_ms(s['p95'])}</b>{line}")

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self.widget.showNormal()
            self.widget.activateWindow()
            self.close()


class MasterLogWindow(QMainWindow):
    def __init__(self, fe_url: str, be_url: str, tag: str = "", **kw):
        super().__init__()
        self.setWindowTitle("Master Log — Rama" + (f" · {tag}" if tag else ""))
        self.widget = MasterLogWidget(fe_url, be_url, **kw)
        self.setCentralWidget(self.widget)
        self.setMinimumSize(980, 700)
        geo = self.widget.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1560, 940)

    def closeEvent(self, event):  # noqa: N802
        self.widget.settings.setValue("geometry", self.saveGeometry())
        self.widget.shutdown()
        super().closeEvent(event)


if SHELL:
    class MasterLogShell(_ShellApp):
        """Master Log on the shared rama_shell_v5 frame — same chrome as
        every other Rama app (rail, monolist drawer, inspector, railing)."""
        TABS = ["Master Log", "Settings"]
        FE_URL = DEFAULT_FE
        BE_URL = DEFAULT_BE
        THEME = None
        ACCENT = None
        LAYOUT = None
        EXTRA_UI = None
        CONNS = None
        _WIDGET = None

        @classmethod
        def _page(cls) -> QWidget:
            if cls._WIDGET is None:
                cls._WIDGET = MasterLogWidget(
                    cls.FE_URL, cls.BE_URL, theme=cls.THEME,
                    accent=cls.ACCENT, layout=cls.LAYOUT,
                    ui=cls.EXTRA_UI, connections=cls.CONNS)
            return cls._WIDGET


    def _masterlog_page() -> QWidget:
        return MasterLogShell._page()

    MasterLogShell.PAGES = {"Master Log": _masterlog_page}


def _theme_choices() -> list[str]:
    return list(_SHELL_THEMES) if SHELL else ["midnight", "daylight"]


def _make_ui() -> object | None:
    """Prefs + UIStyle for the shell theme engine (None when unavailable)."""
    if not SHELL:
        return None
    prefs = _ShellPrefs("Rama", "MasterLogGUI")
    ui = _ShellUIStyle(prefs)
    ui.apply()
    return ui


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="master-log-gui", description="Live frontend + backend log viewer for Rama")
    ap.add_argument("fe", nargs="?", help=f"frontend URL (default $RAMA_FE_URL or {DEFAULT_FE})")
    ap.add_argument("be", nargs="?", help=f"backend URL  (default $RAMA_BE_URL or {DEFAULT_BE})")
    ap.add_argument("--theme", choices=_theme_choices())
    ap.add_argument("--accent", choices=[ACCENT_AUTO] + list(ACCENTS))
    ap.add_argument("--layout", choices=[k for k, _ in LAYOUTS])
    ap.add_argument("--conn", action="append", default=[], metavar="NAME=FE=BE",
                    help="extra connection (repeatable), e.g. --conn staging=http://h:5173=http://h:8798")
    ap.add_argument("--instance", default="", help="tag for this window instance (own settings group)")
    ap.add_argument("--multi", action="store_true",
                    help="keep the app running after all windows close (multi-instance)")
    args = ap.parse_args(argv)

    QApplication.setOrganizationName("Rama")
    QApplication.setApplicationName("MasterLogGUI")
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    saved = QSettings("Rama", "MasterLogGUI")
    ui = _make_ui()
    if ui is not None and args.theme:
        ui.prefs.set("theme", args.theme)
        ui.apply()
    fe = args.fe or os.environ.get("RAMA_FE_URL") or str(saved.value("fe_url", DEFAULT_FE))
    be = args.be or os.environ.get("RAMA_BE_URL") or str(saved.value("be_url", DEFAULT_BE))
    conns: list[Connection] | None = None
    if args.conn:
        conns = [Connection("main", fe, be)]
        for spec in args.conn:
            parts = spec.split("=", 2)
            if len(parts) == 3 and all(parts):
                name, cfe, cbe = parts
                if name == "main":
                    conns[0] = Connection("main", cfe, cbe)
                else:
                    conns.append(Connection(name, cfe, cbe))
            else:
                print(f"ignoring malformed --conn {spec!r} (want NAME=FE_URL=BE_URL)", file=sys.stderr)
    if args.multi:
        app.setQuitOnLastWindowClosed(False)
    key = f"MasterLogGUI#{args.instance}" if args.instance else None
    if SHELL:
        MasterLogShell.FE_URL = fe
        MasterLogShell.BE_URL = be
        MasterLogShell.THEME = args.theme
        MasterLogShell.ACCENT = args.accent
        MasterLogShell.LAYOUT = args.layout
        MasterLogShell.EXTRA_UI = ui
        MasterLogShell.CONNS = conns
        win = MasterLogShell()
        win.resize(1560, 940)
        win.show()
        sys.exit(app.exec())
    win = MasterLogWindow(fe, be, tag=args.instance, theme=args.theme, accent=args.accent,
                          layout=args.layout, ui=ui, settings_key=key, connections=conns)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
