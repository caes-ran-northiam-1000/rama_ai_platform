#!/usr/bin/env python3
"""Rama Launchpad — one window to run the whole Rama platform.

Tabs: Apps (cards + details drawer), Terminal (persistent operations log) and
Settings. All process/registry/settings logic lives in ``rama_launchpad_core.core``
(no Qt); this module is the view/controller.

    registry (+ ~/.rama_launchpad/apps.json overlay)
        └─ _gather() on a worker: daemon status + parallel HTTP probes + one ps snapshot
            └─ _Bus.snap ──> _apply_snap() on the UI thread ──> cards, strip, drawer
    Actions (launch/stop/restart/model) run on a worker pool; the UI only ever
    receives finished snapshots.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve, QPropertyAnimation, QSettings, QTimer, Qt, QUrl,
)
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea, QSplitter,
    QStackedWidget, QVBoxLayout, QWidget,
)

from rama_launchpad_core.core import launchd
from rama_launchpad_core.core.appstore import apply_overlay, load_overlay
from rama_launchpad_core.core.probes import probe_many
from rama_launchpad_core.core.procs import ProcessManager
from rama_launchpad_core.core.settings import DATA_DIR, Settings
from rama_launchpad_core.ui.constants import (
    ACCENT, BACKEND_URL, C, LOG_DIR, STRIP, V4_LEGACY_URL, V5_FRONTEND_URL, apply_theme,
)
from rama_launchpad_core.ui.environment import (
    ENGINE_PY, ENGINE_PY_PROBLEM, GUI_PY, NPM, PLATFORM_SERVER, PY, ROOT, _frontend_env, _runtime_env,
    _vision_config,
)
from rama_launchpad_core.ui.panels import DetailsDrawer, SettingsPage, open_path
from rama_launchpad_core.ui.registry import get_apps
from rama_launchpad_core.ui.signals import _Bus, set_animations
from rama_launchpad_core.ui.styles import _QSS, _menu_qss
from rama_launchpad_core.ui.utils import _alpha, _fmt_dur, _mix, _restyle  # noqa: F401 (compat)
from rama_launchpad_core.ui.widgets import _AppCard, _Page, _Rail, _StackStrip, _Toast

OVERLAY_PATH = DATA_DIR / "apps.json"


def build_registry(root: Path = ROOT) -> list[dict]:
    return get_apps(
        root=root, py=PY, engine_py=ENGINE_PY, gui_py=GUI_PY, platform_server=str(PLATFORM_SERVER),
        npm=NPM, backend_url=BACKEND_URL, v5_frontend_url=V5_FRONTEND_URL,
        v4_legacy_url=V4_LEGACY_URL, runtime_env=lambda: _runtime_env(root), frontend_env=_frontend_env,
        engine_python_problem=ENGINE_PY_PROBLEM, vision_config=_vision_config(root))


# Built-in registry, kept as a module constant for tooling and tests.
APPS = build_registry()

STATE_RANK = {"up": 0, "warn": 1, "err": 2, "idle": 3, "off": 4}


def _daemon():
    """The runtime-daemon client module, or None when rama_slm is unavailable."""
    try:
        from rama_slm import runtime_daemon
        return runtime_daemon
    except Exception:
        return None


class Launchpad(QWidget):
    """Rama Launchpad — standalone Qt application window."""

    def __init__(self, parent=None, *, settings: Settings | None = None, apps: list[dict] | None = None,
                 root: Path = ROOT, overlay_path: Path = OVERLAY_PATH, log_dir: Path = LOG_DIR) -> None:
        super().__init__(parent)
        self.setObjectName("Root")
        self.setWindowTitle("Rama Launchpad")
        self.setMinimumSize(960, 640)
        self.root, self.overlay_path, self.log_dir = Path(root), Path(overlay_path), Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.settings = settings or Settings()
        apply_theme(self.settings["theme"])
        set_animations(self.settings["animations"])
        self._base_apps = apps if apps is not None else build_registry(self.root)
        self.apps: list[dict] = []
        self.registry_warnings: list[str] = []
        self._merge_registry()

        self.pm = ProcessManager(self.root, self.log_dir)
        self._ext_cache: dict = {}
        self._snap: dict[str, dict] = {}
        self._open_when_up: dict[str, float] = {}
        self._headers: dict[str, QLabel] = {}
        self._model_loading = False
        self._stack_start_pending = False
        self._vision_start_pending = False
        self._vision_start_until = 0.0
        self._busy = False
        self._closing = False
        self._auto_load_until = 0.0
        self._layout_sig = None
        self._filter, self._query = "all", ""
        self._pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="lp")
        self._bus = _Bus()
        self._bus.snap.connect(self._apply_snap)
        self._bus.toast.connect(self.lp_say)
        self._bus.poke.connect(self._refresh_status)
        self._prefs = QSettings("Rama", "Rama Launchpad")
        v = self._prefs.value("pinned", [])
        self.pinned: set[str] = set([v] if isinstance(v, str) else (v or []))
        if "rag88" in self.pinned:
            self.pinned.discard("rag88"); self.pinned.add("rms")
            self._prefs.setValue("pinned", sorted(self.pinned))
        self.cards: dict[str, _AppCard] = {}
        self._terminal = None

        self._build_ui()
        self.settings.on_change(self._on_setting)
        self._apply_theme()

        self._timer = QTimer(self)
        self._timer.setInterval(int(self.settings["probe_interval_s"] * 1000))
        self._timer.timeout.connect(self._refresh_status); self._timer.start()
        QTimer.singleShot(150, self._refresh_status)
        if self.settings["intro_animation"]:
            QTimer.singleShot(60, self._intro)
        self._install_shortcuts()
        for w in self.registry_warnings:
            self._log(f"registry: {w}", "WARNING")

    # ── registry ──────────────────────────────────────────────────────────────
    def _merge_registry(self) -> None:
        overlay, warns = load_overlay(self.overlay_path)
        self.apps, more = apply_overlay(self._base_apps, overlay, self.root)
        self.registry_warnings = warns + more

    def reload_registry(self) -> None:
        self._merge_registry()
        for card in self.cards.values():
            card.setParent(None); card.deleteLater()
        self.cards.clear()
        self._populate_cards()
        self._section_filter_refresh()
        self._layout_sig = None
        if hasattr(self, "_settings_page"):
            self._settings_page.set_warnings(self.registry_warnings)
        self._refresh_status(); self._relayout()
        self.lp_say(f"Registry reloaded — {len(self.apps)} apps"
                    + (f", {len(self.registry_warnings)} warning(s)" if self.registry_warnings else ""),
                    "warn" if self.registry_warnings else "ok")

    # ── UI ────────────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)

        head = QWidget(); head.setObjectName("lpHeader")
        h = QHBoxLayout(head); h.setContentsMargins(18, 12, 18, 6); h.setSpacing(12)
        tbox = QVBoxLayout(); tbox.setSpacing(0)
        title = QLabel("Rama Launchpad"); title.setObjectName("lpTitle")
        self._summary = QLabel(""); self._summary.setObjectName("lpSummary")
        tbox.addWidget(title); tbox.addWidget(self._summary)
        h.addLayout(tbox)
        self._strip = _StackStrip(); h.addWidget(self._strip, 1)
        self._nav = _Rail([("apps", "Apps"), ("terminal", "Terminal"), ("settings", "Settings")], self)
        self._nav.activated.connect(self._on_nav); h.addWidget(self._nav)
        outer.addWidget(head)

        self._stack = QStackedWidget(); outer.addWidget(self._stack, 1)
        self._stack.addWidget(self._build_apps_page())
        self._terminal_host = QWidget()                      # filled lazily on first visit
        QVBoxLayout(self._terminal_host).setContentsMargins(0, 0, 0, 0)
        self._stack.addWidget(self._terminal_host)
        self._settings_page = SettingsPage(self); self._stack.addWidget(self._settings_page)

        foot = QHBoxLayout(); foot.setContentsMargins(18, 4, 18, 8)
        self._foot = QLabel("Starting…"); self._foot.setObjectName("lpFoot")
        foot.addWidget(self._foot, 1)
        outer.addLayout(foot)
        self._toast = _Toast(self)
        # The terminal is created eagerly so every launch/stop event is persisted
        # from the first second, even if the tab is never opened.
        self._ensure_terminal()

    def _build_apps_page(self) -> QWidget:
        page = _Page(); page.setObjectName("lpPage"); page.setMinimumSize(640, 420)
        root = QVBoxLayout(page); root.setContentsMargins(16, 6, 16, 8); root.setSpacing(8)

        bar = QHBoxLayout(); bar.setSpacing(8)
        self._search = QLineEdit(); self._search.setObjectName("lpSearch"); self._search.setClearButtonEnabled(True)
        self._search.setPlaceholderText("Search name, description, section, port…   ( / )")
        self._search.textChanged.connect(self._on_query); bar.addWidget(self._search, 1)
        self._rail = _Rail([("all", "All"), ("running", "Running"), ("stopped", "Stopped"),
                            ("problems", "Problems")], self)
        self._rail.activated.connect(self._on_filter); bar.addWidget(self._rail)
        self._section_box = QComboBox(); self._section_box.setToolTip("Show one section")
        self._section_box.currentTextChanged.connect(lambda t: self._set("show_section", t))
        bar.addWidget(self._section_box)
        self._sort_box = QComboBox(); self._sort_box.addItems(["default", "name", "status"])
        self._sort_box.setCurrentText(self.settings["sort"]); self._sort_box.setToolTip("Sort order")
        self._sort_box.currentTextChanged.connect(lambda t: self._set("sort", t)); bar.addWidget(self._sort_box)
        for text, tip, fn in (("▶ Stack", "Start the core stack (Ctrl+Shift+S)", self.start_stack),
                              ("■ All", "Stop everything Launchpad started (Ctrl+Shift+X)", self.stop_all)):
            b = QPushButton(text); b.setObjectName("lpGhost"); b.setToolTip(tip); b.clicked.connect(fn); bar.addWidget(b)
        more = QPushButton("Actions ▾"); more.setObjectName("lpGhost"); more.clicked.connect(self._actions_menu)
        bar.addWidget(more)
        root.addLayout(bar)

        split = QSplitter(Qt.Orientation.Horizontal); split.setChildrenCollapsible(False)
        self._scroll = QScrollArea(); self._scroll.setObjectName("lpScroll"); self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.viewport().setAutoFillBackground(False)
        host = QWidget(); host.setObjectName("lpHost")   # selector-scoped: a bare rule would override every button
        self._grid = QGridLayout(host); self._grid.setSpacing(10); self._grid.setContentsMargins(2, 2, 8, 6)
        self._empty = QLabel("Nothing matches. Clear the search or switch the filter to All.")
        self._empty.setObjectName("lpEmpty"); self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.hide(); self._grid.addWidget(self._empty, 0, 0)
        self._populate_cards()
        self._scroll.setWidget(host)
        split.addWidget(self._scroll)
        self._drawer = DetailsDrawer(self); self._drawer.hide(); split.addWidget(self._drawer)
        split.setStretchFactor(0, 1); split.setStretchFactor(1, 0)
        root.addWidget(split, 1)

        self._debounce = QTimer(self); self._debounce.setSingleShot(True); self._debounce.setInterval(70)
        self._debounce.timeout.connect(self._relayout)
        page.resized.connect(self._debounce.start)
        self._section_filter_refresh()
        QTimer.singleShot(100, self._relayout)
        return page

    def _populate_cards(self) -> None:
        for sec in ["Pinned"] + list(dict.fromkeys(s["section"] for s in self.apps)):
            if sec not in self._headers:
                h = QLabel(); h.setObjectName("lpSection"); self._headers[sec] = h; h.hide()
                self._grid.addWidget(h, 0, 0)
        for i, spec in enumerate(self.apps):
            card = _AppCard(spec, self, i); card.set_pinned(spec["key"] in self.pinned)
            self.cards[spec["key"]] = card; card.hide()
            self._grid.addWidget(card, 0, 0)

    def _section_filter_refresh(self) -> None:
        cur = self.settings["show_section"]
        self._section_box.blockSignals(True); self._section_box.clear()
        self._section_box.addItems(["All"] + list(dict.fromkeys(s["section"] for s in self.apps)))
        self._section_box.setCurrentText(cur if self._section_box.findText(cur) >= 0 else "All")
        self._section_box.blockSignals(False)

    def _ensure_terminal(self):
        if self._terminal is None:
            from rama_launchpad_core.terminal.widget import OperationsTerminal
            self._terminal = OperationsTerminal(
                self._terminal_host, database_path=DATA_DIR / "logs" / "operations.sqlite3",
                retention=self.settings["log_retention_rows"])
            self._terminal_host.layout().addWidget(self._terminal)
            self._terminal.start_file_tailing(self.log_dir)
        return self._terminal

    def _install_shortcuts(self) -> None:
        ctx = Qt.ShortcutContext.WindowShortcut
        for i, spec in enumerate(self.apps[:9]):
            sc = QShortcut(QKeySequence(str(i + 1)), self); sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(lambda s=spec: self._shortcut_launch(s["key"]))
        for seq, fn in (("/", self._focus_search), ("Ctrl+F", self._focus_search), ("Esc", self._escape),
                        ("Ctrl+Shift+S", self.start_stack), ("Ctrl+Shift+X", self.stop_all),
                        ("Ctrl+R", self._refresh_status), ("Ctrl+,", lambda: self._go("settings")),
                        ("Ctrl+L", lambda: self._go("terminal")), ("Ctrl+1", lambda: self._go("apps"))):
            sc = QShortcut(QKeySequence(seq), self); sc.setContext(ctx); sc.activated.connect(fn)

    def _shortcut_launch(self, key: str) -> None:
        if self._stack.currentIndex() == 0 and key in self.cards and not self._search.hasFocus():
            self.cards[key].primary()

    # ── navigation / filters ──────────────────────────────────────────────────
    def _on_nav(self, key: str) -> None:
        self._stack.setCurrentIndex({"apps": 0, "terminal": 1, "settings": 2}[key])

    def _go(self, key: str) -> None:
        idx = {"apps": 0, "terminal": 1, "settings": 2}[key]
        self._nav.set_current(idx); self._stack.setCurrentIndex(idx)

    def _on_query(self, text: str) -> None:
        self._query = text.strip().lower(); self._debounce.start()

    def _on_filter(self, f: str) -> None:
        self._filter = f; self._relayout()

    def _set(self, key: str, value) -> None:
        self.settings.set(key, value)

    def _escape(self) -> None:
        if self._drawer.isVisible():
            self.hide_details()
        else:
            self._search.clear()

    def _focus_search(self) -> None:
        self._go("apps"); self._search.setFocus(); self._search.selectAll()

    def _clear_search(self) -> None:
        self._search.clear()

    def _intro(self) -> None:
        """One orchestrated entrance: cards fade in as a quick cascade."""
        for i, c in enumerate(x for x in self.cards.values() if not x.isHidden()):
            fx = QGraphicsOpacityEffect(c); fx.setOpacity(0); c.setGraphicsEffect(fx)
            a = QPropertyAnimation(fx, b"opacity", c); a.setDuration(380)
            a.setStartValue(0.0); a.setEndValue(1.0); a.setEasingCurve(QEasingCurve.Type.OutCubic)
            a.finished.connect(lambda c=c: QTimer.singleShot(0, lambda: c.setGraphicsEffect(None)))
            QTimer.singleShot(30 + i * 45, a.start)

    # ── settings reactions ─────────────────────────────────────────────────────
    def _on_setting(self, key: str, value) -> None:
        if key == "theme":
            self._apply_theme()
        elif key == "animations":
            set_animations(value)
        elif key == "probe_interval_s":
            self._timer.setInterval(int(value * 1000))
        elif key in ("columns", "sort", "show_section"):
            if key == "sort" and self._sort_box.currentText() != value:
                self._sort_box.setCurrentText(value)
            self._layout_sig = None; self._relayout()
        elif key == "log_retention_rows" and self._terminal is not None:
            self._terminal.store.prune(value)

    def _apply_theme(self) -> None:
        apply_theme(self.settings["theme"])
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(_QSS.safe_substitute(C))
        self.update()
        for w in self.findChildren(QWidget):
            w.update()

    # ── layout ────────────────────────────────────────────────────────────────
    def _haystack(self, spec: dict) -> str:
        return " ".join(str(x) for x in (spec["name"], spec.get("desc", ""), spec.get("section", ""),
                                         spec["key"], spec.get("url", ""), spec.get("probe", ""))).lower()

    def _relayout(self) -> None:
        w = max(560, self._scroll.viewport().width() - 12)
        fixed = int(self.settings["columns"])
        cols = fixed if fixed else max(1, min(3, w // 340))
        cell_width = max(1, (w - (cols - 1) * self._grid.horizontalSpacing()) // cols)
        card_width = max(1, int(cell_width * 0.8))
        q, f = self._query, self._filter
        sort, sect = self.settings["sort"], self.settings["show_section"]
        sig = (cols, card_width, q, f, sort, sect, tuple(sorted(self.pinned)), len(self.apps),
               tuple((k, s.get("state")) for k, s in sorted(self._snap.items())) if f != "all" or sort == "status" else None)
        if sig == self._layout_sig:
            return
        self._layout_sig = sig; self._cols = cols
        rows: dict[str, list[_AppCard]] = {}
        specs = list(self.apps)
        if sort == "name":
            specs.sort(key=lambda s: s["name"].lower())
        elif sort == "status":
            specs.sort(key=lambda s: STATE_RANK.get(self._snap.get(s["key"], {}).get("state", "off"), 9))
        for spec in specs:
            card = self.cards[spec["key"]]
            card.setFixedWidth(card_width)
            snap = self._snap.get(spec["key"], {})
            state = snap.get("state", "off")
            hidden = ((q and q not in self._haystack(spec))
                      or (f == "running" and state != "up")
                      or (f == "stopped" and state == "up")
                      or (f == "problems" and not (snap.get("problem") or state == "err"))
                      or (sect != "All" and spec["section"] != sect))
            if hidden:
                card.hide(); continue
            rows.setdefault("Pinned" if spec["key"] in self.pinned else spec["section"], []).append(card)
        r = 0
        for sec in ["Pinned"] + list(dict.fromkeys(s["section"] for s in self.apps)):
            cards = rows.get(sec, []); h = self._headers[sec]
            if not cards:
                h.hide(); continue
            h.setText(f"{sec.upper()}  ·  {len(cards)}"); h.show()
            self._grid.addWidget(h, r, 0, 1, cols); r += 1
            for i, card in enumerate(cards):
                self._grid.addWidget(card, r + i // cols, i % cols); card.show()
            r += (len(cards) + cols - 1) // cols
        shown = sum(len(v) for v in rows.values())
        self._empty.setVisible(shown == 0)
        self._empty.setGeometry(self._scroll.viewport().rect())
        self._shown = shown
        self._update_summary()

    def _update_summary(self) -> None:
        svc = [k for k, c in self.cards.items() if c.spec["kind"] not in ("terminal", "link")]
        up = sum(self._snap.get(k, {}).get("state") == "up" for k in svc)
        self._summary.setText(f"{up} of {len(svc)} running · {getattr(self, '_shown', len(self.apps))} shown")

    # ── status probes ──────────────────────────────────────────────────────────
    def _submit(self, fn) -> bool:
        if self._closing:
            return False
        try:
            self._pool.submit(fn); return True
        except RuntimeError:                      # pool already shut down
            return False

    def _refresh_status(self) -> None:
        if self._busy or self._closing:
            return
        self._busy = True

        def work() -> None:
            try: snap = self._gather()
            except Exception as exc:
                snap = None; self._bus.toast.emit(f"Status refresh failed: {exc}", "err")
            self._bus.snap.emit(snap)
        if not self._submit(work):
            self._busy = False

    def _gather(self) -> dict:
        d = _daemon(); ms, daemon_up = None, False
        if d is not None:
            try:
                st = d.call({"cmd": "status"}, timeout=2)
                models = (d.call({"cmd": "models"}, timeout=2) or {}).get("models", []) if st is not None else []
                daemon_up = bool(d.is_running())
                ms = (st, models) if st is not None else None
            except Exception:
                ms, daemon_up = None, False
        timeout = self.settings["probe_timeout_ms"] / 1000
        urls = {s["key"]: s["probe"] for s in self.apps
                if s.get("probe") and s["kind"] in ("web", "service")}
        pings = probe_many(urls, timeout)
        snap = {}
        for s in self.apps:               # one bad card must never blank the others
            try:
                snap[s["key"]] = self._inspect(s, daemon_up, ms, pings.get(s["key"]))
            except Exception as exc:
                snap[s["key"]] = dict(state="err", text=f"status error — {exc}", short="error", btn="Launch",
                                      can_launch=False, can_stop=False, ms=None, problem=str(exc), pids=[], owned=False)
        return snap

    def _problem(self, spec: dict) -> str | None:
        if spec.get("setup_problem"):
            return str(spec["setup_problem"])
        cmd = spec.get("cmd")
        if not isinstance(cmd, list) or not cmd:
            return None
        exe = str(cmd[0])
        if not (Path(exe).exists() if os.sep in exe else shutil.which(exe)):
            return f"{Path(exe).name} not found"
        if spec.get("cwd") and not self.pm.cwd_for(spec).is_dir():
            return f"folder missing: {spec['cwd']}"
        config_path = (spec.get("env") or {}).get("RAMA_CONFIG")
        if config_path and not Path(config_path).is_file():
            return f"config file missing: {config_path}"
        return None

    def _external_pids(self, spec: dict | None) -> list[int]:
        return self.pm.external_pids(spec) if spec else []

    def _inspect(self, spec: dict, daemon_up: bool, ms, ping=None) -> dict:
        key, kind = spec["key"], spec["kind"]
        alive = self.pm.alive(key)
        owned_pid = self.pm.pid(key)
        s = dict(state="off", text="not running", short="off", btn="Launch", can_launch=True,
                 can_stop=False, ms=None, problem=self._problem(spec), pids=[], owned=False)
        if kind == "link":
            s.update(btn="Open", can_launch=True)
            if spec.get("probe"):
                s["ms"] = ping
            return s
        if kind == "terminal":
            s.update(state="idle", text="opens Terminal", short="", btn="Open Terminal", problem=None)
            return s
        if kind == "daemonload":
            return self._inspect_model(s, ms)
        ext = self._external_pids(spec) if not alive else []
        s["pids"] = [owned_pid] if owned_pid else ext
        s["owned"] = bool(owned_pid)
        if kind in ("web", "service") and spec.get("probe"):
            s["ms"] = ping
            if ping is not None:
                s.update(state="up", text="running — server up" + ("" if alive else " (external)" if ext else ""),
                         short=f"{ping} ms", can_stop=True,
                         btn="Open" if kind == "web" else "Running", can_launch=kind == "web")
            elif alive:
                s.update(state="warn", text="launching…", short="starting", btn="Starting…",
                         can_launch=False, can_stop=True)
            elif ext:
                s.update(state="up", text="running (external)", short="external", can_stop=True,
                         btn="Open" if kind == "web" else "Running", can_launch=kind == "web")
        elif alive:
            s.update(state="up", text="running", short="running", btn="Running", can_launch=False, can_stop=True)
        elif kind == "service" and ext:
            s.update(state="up", text="running (external)", short="external", can_stop=True,
                     btn="Running", can_launch=False)
        code = self.pm.last_exit.get(key)
        if s["state"] == "off" and code not in (None, 0):
            s["text"] = f"exited (code {code})"
        if s["problem"]:
            s.update(can_launch=False, text=f"setup needed — {s['problem']}", short="setup")
        return s

    def _inspect_model(self, s: dict, ms) -> dict:
        s["problem"] = None; s["btn"] = "Load Model"; s["daemon_ready"] = False
        if ms is None:
            s.update(text="daemon off — click to start and load", btn="Start & Load", can_launch=True)
            return s
        st, models = ms; stat = (st or {}).get("status")
        s["daemon_ready"] = True
        loaded = [m for m in models if m.get("state") == "ready"]
        if self._model_loading or stat == "loading":
            s.update(state="warn", text="model loading…", short="loading", btn="Loading…", can_launch=False)
        elif loaded:
            names = [Path(m.get("model_path", "")).name or str(m.get("alias") or m.get("id") or "model") for m in loaded]
            mem = next((m.get("est_mem_bytes") for m in loaded if m.get("est_mem_bytes")), None)
            mem_txt = f" · {mem / 1e9:.1f} GB" if mem else ""
            s.update(state="up", text="model loaded — " + ", ".join(names) + mem_txt,
                     short=("ready" if len(names[0]) > 14 else names[0]),
                     btn="Unload Model", can_launch=True, can_stop=True, unload=True)
        elif stat in ("ready", "unloaded", "none", "idle", ""):
            s.update(text="daemon on — no model loaded", short="not loaded")
        elif stat in ("error", "failed"):
            s.update(state="err", text=f"daemon on — model {stat}; retry load", short="error",
                     btn="Retry Load", can_launch=True)
        else:
            s.update(text=f"daemon on — model {stat}", short=stat, can_launch=False)
        return s

    def _apply_snap(self, snap) -> None:
        self._busy = False
        if not snap:
            return
        self._snap = snap; now = time.time()
        for k, c in self.cards.items():
            if k in snap:
                c.apply(snap[k], self._uptime(k))
        self._strip.set_data({k: (snap[k]["state"], snap[k]["short"]) for k, _ in STRIP if k in snap})
        self._update_summary()
        self._foot.setText(f"Live — checked {time.strftime('%H:%M:%S')} · every {self.settings['probe_interval_s']:g}s")
        self._handle_exits()
        for k, t in list(self._open_when_up.items()):             # open browser once ready
            if k in snap and snap[k]["state"] == "up":
                if self.settings["auto_open_browser"]:
                    QDesktopServices.openUrl(QUrl(self.cards[k].spec["url"]))
                self._open_when_up.pop(k)
            elif now > t:
                self._open_when_up.pop(k)
        if self._auto_load_until and "loadmodel" in snap:         # load after daemon startup
            m = snap["loadmodel"]
            if m["state"] == "up":
                self._auto_load_until = 0.0
            elif now > self._auto_load_until:
                self._auto_load_until = 0.0
                self._stack_start_pending = False
                self.lp_say("Runtime daemon did not become ready; model not loaded", "err")
            elif m["daemon_ready"] and m["can_launch"]:
                self._auto_load_until = 0.0
                self.load_model()
        if self._stack_start_pending and "loadmodel" in snap:
            model = snap["loadmodel"]
            if model["state"] == "up":
                self._stack_start_pending = False
                self._launch_stack_services()
            elif model["state"] == "err":
                self._stack_start_pending = False
                self.lp_say("Model did not load; backend and frontend were not started", "err")
        if self._vision_start_pending and "vision" in snap:
            vision = snap["vision"]
            vision_failed = (
                vision["state"] == "err"
                or "vision" in self.pm.last_exit
                or (self._vision_start_until and now > self._vision_start_until)
            )
            if vision["state"] == "up":
                self._vision_start_pending = False
                self._vision_start_until = 0.0
                self._launch_stack_services()
            elif vision_failed:
                self._vision_start_pending = False
                self._vision_start_until = 0.0
                self.lp_say("Vision model did not become ready; backend and frontend were not started", "err")
        if self._drawer.isVisible():
            self._drawer.update_view()
        self._relayout()

    def _handle_exits(self) -> None:
        for key, code in self.pm.reap_crashes():
            name = self.cards[key].spec["name"] if key in self.cards else key
            self._log(f"{name} exited with code {code}", "ERROR", app=key, event="crash")
            if key in self.settings["autorestart"] and self.pm.may_autorestart(key, self.settings["autorestart_max"]):
                self.pm.restart_counts[key] = self.pm.restart_counts.get(key, 0) + 1
                self.lp_say(f"{name} crashed (code {code}) — restarting", "warn", log=False)
                QTimer.singleShot(1500, lambda s=self._spec(key): self.launch(s, quiet=True))
            else:
                self.lp_say(f"{name} exited (code {code}) — open Details for its log", "err", log=False)

    def _uptime(self, key: str) -> str:
        up = self.pm.uptime(key)
        return _fmt_dur(up) if up is not None else ""

    # ── process management ─────────────────────────────────────────────────────
    def _spec(self, key: str) -> dict:
        return next(s for s in self.apps if s["key"] == key)

    def is_running(self, spec: dict) -> bool:
        return self._snap.get(spec["key"], {}).get("state") in ("up", "warn")

    def launch(self, spec: dict, quiet: bool = False) -> None:
        key, kind, name = spec["key"], spec["kind"], spec["name"]
        if kind == "link":
            QDesktopServices.openUrl(QUrl(spec["url"])); return
        if kind == "daemonload":
            self.load_model(); return
        if kind == "terminal":
            if sys.platform != "darwin":
                self.lp_say("Terminal launch is macOS-only", "warn"); return
            cmd = spec["cmd"].replace("\\", "\\\\").replace('"', '\\"')
            subprocess.Popen(["osascript", "-e", 'tell application "Terminal" to activate\n'
                              f'tell application "Terminal" to do script "{cmd}"'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._log(f"Opened Terminal for {name}", app=key, event="launch")
            return
        state = self._snap.get(key, {}).get("state")
        if key == "daemon":
            d = _daemon()
            try:
                if d is not None and d.is_running():
                    if not quiet: self.lp_say("Runtime daemon already running")
                    return
            except Exception:
                pass
        if kind == "web" and state == "up":
            QDesktopServices.openUrl(QUrl(spec["url"])); return
        if self.pm.alive(key) or state in ("up", "warn"):
            if not quiet: self.lp_say(f"{name} is already running")
            return
        if (prob := self._problem(spec)):
            self.lp_say(f"{name}: {prob}", "err"); return
        label = spec.get("launchd_label")
        if label and launchd.start(label):
            self._log(f"LAUNCH {name}: launchctl {label}", app=key, event="launch")
            if kind == "web" and spec.get("url"):
                self._open_when_up[key] = time.time() + self.settings["open_browser_timeout_s"]
            if not quiet: self.lp_say(f"Launching {name}…", "ok")
            self._refresh_status(); return
        try:
            managed = self.pm.launch(spec)
        except Exception as exc:
            self.lp_say(f"Couldn't launch {name}: {exc}", "err"); return
        self.pm.last_exit.pop(key, None)
        self._log(f"LAUNCH {name}: pid={managed.proc.pid} cmd={' '.join(map(str, spec['cmd']))[:160]}",
                  app=key, pid=managed.proc.pid, event="launch")
        if kind == "web" and spec.get("url"):
            self._open_when_up[key] = time.time() + self.settings["open_browser_timeout_s"]
        if not quiet: self.lp_say(f"Launching {name}…", "ok")
        self._refresh_status()

    def stop(self, key: str, quiet: bool = False, confirm: bool = True) -> None:
        spec = self._spec(key)
        if spec["kind"] == "daemonload":
            self.unload_model(); return
        grace = self.settings["stop_grace_s"]
        self._open_when_up.pop(key, None)
        if self.pm.alive(key):
            self.pm.stop_owned(key, grace)
            self._log(f"STOP {spec['name']}: pid={self.pm.pid(key)}", app=key, event="stop")
        else:
            label = spec.get("launchd_label")
            if label and launchd.loaded(label) and launchd.bootout(label):
                self._log(f"STOP {spec['name']}: launchctl bootout {label}", app=key, event="stop")
            else:
                pids = self._external_pids(spec)
                if not pids:
                    if not quiet: self.lp_say(f"{spec['name']} is not running")
                    return
                if not (self.settings["allow_external_stop"] or spec.get("external_stop")):
                    self.lp_say(f"{spec['name']} was not started here (pid {', '.join(map(str, pids))}). "
                                "Enable “Allow stopping processes Launchpad did not start” in Settings.", "warn")
                    return
                if confirm and self.settings["confirm_external_stop"] and QMessageBox.question(
                        self, "Stop external process",
                        f"{spec['name']} was not started by Launchpad.\n\nTerminate PID {', '.join(map(str, pids))}?"
                        ) != QMessageBox.StandardButton.Yes:
                    return
                self.pm.stop_external(spec, grace)
                self._log(f"STOP {spec['name']}: external pids={pids}", "WARNING", app=key, event="stop")
        if not quiet: self.lp_say(f"Stopping {spec['name']}…")
        self._ext_cache.pop(key, None)
        QTimer.singleShot(400, self._refresh_status)

    def restart(self, spec: dict) -> None:
        self.stop(spec["key"], quiet=True)
        self.lp_say(f"Restarting {spec['name']}…")
        delay = int(self.settings["restart_delay_s"] * 1000)
        QTimer.singleShot(delay, lambda: self.launch(spec, quiet=True))

    # ── model load / unload ────────────────────────────────────────────────────
    def _model_cmd(self, cmd: dict, verb: str, timeout: int) -> None:
        if self._model_loading:
            return
        self._model_loading = True; self.lp_say(f"{verb} model…", "ok")

        def work() -> None:
            try:
                d = _daemon()
                if d is None or not d.is_running():
                    self._bus.toast.emit("Start the runtime daemon first", "warn"); return
                r = d.call(cmd, timeout=timeout)
                if isinstance(r, dict) and r.get("status") == "error":
                    self._bus.toast.emit(f"Model {verb.lower()} failed: {r.get('error', 'error')}", "err")
                else:
                    self._bus.toast.emit(f"Model {'loaded' if verb == 'Load' else 'unloaded'}", "ok")
            except Exception as exc:
                self._bus.toast.emit(f"Model {verb.lower()} failed: {exc}", "err")
            finally:
                self._model_loading = False; self._bus.poke.emit()
        self._log(f"MODEL {verb}: {' '.join(str(v) for v in cmd.values())[:160]}", app="loadmodel", event="model")
        if self._submit(work):
            self._refresh_status()
        else:
            self._model_loading = False

    def load_model(self) -> None:
        """One-click: ask the runtime daemon to load config.json's model."""
        status = self._snap.get("loadmodel")
        if not status or not status.get("daemon_ready", False):
            self._auto_load_until = time.time() + 120
            self.lp_say("Starting runtime daemon before loading model…", "ok")
            self.launch(self._spec("daemon"), quiet=True)
            return
        self._auto_load_until = 0.0
        self._model_cmd({"cmd": "load", "config": _runtime_env(self.root)["RAMA_CONFIG"]}, "Load", 600)

    def unload_model(self) -> None:
        self._model_cmd({"cmd": "unload"}, "Unload", 120)

    _SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "rama_launchpad", "site-packages", ".cache"}

    def _model_candidates(self, max_depth: int = 4) -> dict:
        """label -> loadable path; bounded, pruned walk (never descends into venvs/node_modules)."""
        cands: dict[str, str] = {}
        base = self.root
        try:
            tops = [base / "models"] + [d for d in base.iterdir() if d.is_dir() and d.name not in self._SKIP_DIRS]
        except OSError:
            return cands
        for top in tops:
            if not top.is_dir():
                continue
            top_depth = len(top.parts)
            for dirpath, dirnames, filenames in os.walk(top):
                if len(Path(dirpath).parts) - top_depth >= max_depth:
                    dirnames[:] = []
                dirnames[:] = [d for d in dirnames if d not in self._SKIP_DIRS]
                if "config.json" in filenames:
                    cands.setdefault(dirpath, str(Path(dirpath) / "config.json"))
                for f in filenames:
                    if f.endswith(".gguf"):
                        cands.setdefault(dirpath, str(Path(dirpath) / f))
        return cands

    def _model_load_path(self, folder: Path) -> str | None:
        cfg = folder / "config.json"
        if cfg.exists(): return str(cfg)
        ggs = sorted(folder.glob("*.gguf"))
        return str(ggs[0]) if ggs else None

    def select_models(self) -> None:
        """Dialog: pick local model folders (or the config.json default) and load each."""
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QListWidget, QListWidgetItem
        cands = self._model_candidates()
        dlg = QDialog(self); dlg.setWindowTitle("Select Models to Load"); dlg.resize(520, 380)
        v = QVBoxLayout(dlg); v.setContentsMargins(12, 12, 12, 12)
        hint = QLabel("Checked folders are loaded into the runtime daemon."); hint.setObjectName("lpSub"); v.addWidget(hint)
        lst = QListWidget()
        items: list = [("(default) config.json — default_model/default.gguf", None)] + [(k, cands[k]) for k in sorted(cands)]
        for label, path in items:
            it = QListWidgetItem(label)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable); it.setCheckState(Qt.CheckState.Unchecked)
            it.setData(Qt.ItemDataRole.UserRole, path); lst.addItem(it)
        v.addWidget(lst, 1)
        brow = QPushButton("Browse folder…"); brow.setObjectName("lpGhost")

        def _browse():
            d = QFileDialog.getExistingDirectory(dlg, "Model folder", str(self.root))
            if not d: return
            p = self._model_load_path(Path(d))
            if not p:
                self.lp_say(f"No config.json or .gguf in {d}", "warn"); return
            if any(lst.item(i).data(Qt.ItemDataRole.UserRole) == p for i in range(lst.count())): return
            it = QListWidgetItem(d); it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked); it.setData(Qt.ItemDataRole.UserRole, p); lst.addItem(it)
        brow.clicked.connect(_browse)
        hb = QHBoxLayout(); hb.addWidget(brow); hb.addStretch(1); v.addLayout(hb)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject); v.addWidget(bb)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        targets = [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())
                   if lst.item(i).checkState() == Qt.CheckState.Checked]
        if targets: self.load_models(targets)

    def load_models(self, targets: list) -> None:
        """None = config.json default, an existing path = load config, anything else = alias."""
        if self._model_loading:
            return
        self._model_loading = True
        self.lp_say(f"Loading {len(targets)} model(s)…", "ok")

        def work() -> None:
            try:
                d = _daemon()
                if d is None or not d.is_running():
                    self._bus.toast.emit("Runtime daemon is not running", "err"); return
                for t in targets:
                    if t is None:
                        cmd = {"cmd": "load", "config": _runtime_env(self.root)["RAMA_CONFIG"]}
                    elif isinstance(t, str) and Path(t).exists():
                        cmd = {"cmd": "load", "config": t}
                    else:
                        cmd = {"cmd": "models.load", "alias": t}
                    r = d.call(cmd, timeout=900)
                    if isinstance(r, dict) and r.get("status") == "error":
                        self._bus.toast.emit(f"{t or 'default'}: {r.get('error', 'load failed')}", "err")
                self._bus.toast.emit("Model load requests finished", "ok")
            except Exception as exc:
                self._bus.toast.emit(f"Model load failed: {exc}", "err")
            finally:
                self._model_loading = False; self._bus.poke.emit()
        if self._submit(work):
            self._refresh_status()
        else:
            self._model_loading = False

    # ── bulk actions ───────────────────────────────────────────────────────────
    CORE = ("daemon", "vision", "platform", "frontend")

    def start_stack(self) -> None:
        self._stack_start_pending = True
        model = self._snap.get("loadmodel", {})
        if model.get("state") == "up":
            self._stack_start_pending = False
            self._launch_stack_services()
            return
        if model.get("daemon_ready") and model.get("can_launch"):
            self.load_model()
            self.lp_say("Loading the model before starting the backend and frontend…", "ok")
            return
        self._auto_load_until = time.time() + 120
        self.launch(self._spec("daemon"), quiet=True)
        self.lp_say("Starting the runtime daemon; remaining services start after the model is ready", "ok")

    def _launch_stack_services(self) -> None:
        """Start the vision helper before the backend, then launch web services."""
        vision_spec = next((spec for spec in self.apps if spec["key"] == "vision"), None)
        if vision_spec:
            vision_state = self._snap.get("vision", {}).get("state")
            if vision_state != "up":
                if (problem := self._problem(vision_spec)):
                    self._stack_start_pending = False
                    self.lp_say(f"Vision model unavailable: {problem}; backend and frontend were not started", "err")
                    return
                self._vision_start_pending = True
                if not self._vision_start_until:
                    self._vision_start_until = time.time() + 120
                if vision_state not in ("warn", "starting"):
                    self.launch(vision_spec, quiet=True)
                self.lp_say("Starting the vision model before the backend…", "ok")
                return
            self._vision_start_pending = False
            self._vision_start_until = 0.0

        for key in ("platform", "frontend"):
            if key in self.cards and self._snap.get(key, {}).get("state") not in ("up", "warn"):
                self.launch(self._spec(key), quiet=True)
        self.lp_say("Core stack started — daemon, model, vision, backend and frontend", "ok")

    def stop_stack(self) -> None:
        self._vision_start_pending = False
        self._vision_start_until = 0.0
        for key in reversed(self.CORE):
            if key in self.cards and self._snap.get(key, {}).get("can_stop"):
                self.stop(key, quiet=True)
        self.lp_say("Stopping core stack…")

    def _stoppable(self) -> list[str]:
        out = []
        for spec in self.apps:
            k = spec["key"]
            snap = self._snap.get(k, {})
            if k in self.cards and self.cards[k].stoppable and snap.get("can_stop") and spec["kind"] != "daemonload":
                if (self.pm.alive(k) or self.settings["allow_external_stop"]
                        or spec.get("external_stop") or spec.get("launchd_label")):
                    out.append(k)
        return out

    def stop_all(self) -> None:
        keys = self._stoppable()
        if not keys:
            self.lp_say("Nothing to stop", "info"); return
        if self.settings["confirm_stop_all"] and QMessageBox.question(
                self, "Stop all", "Stop these?\n\n" + "\n".join("• " + self._spec(k)["name"] for k in keys)
                ) != QMessageBox.StandardButton.Yes:
            return
        for k in keys:
            self.stop(k, quiet=True, confirm=False)
        self.lp_say(f"Stopping {len(keys)} service{'s' if len(keys) != 1 else ''}", "ok")

    def restart_running(self) -> None:
        for k in self._stoppable():
            self.restart(self._spec(k))

    def export_status(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export status snapshot", "rama-launchpad-status.json", "JSON (*.json)")
        if not path:
            return
        data = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "root": str(self.root),
                "apps": {k: {x: v for x, v in s.items() if x != "ms" or v is not None} for k, s in self._snap.items()}}
        Path(path).write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        self.lp_say(f"Status exported to {Path(path).name}", "ok")

    def _actions_menu(self) -> None:
        m = QMenu(self); m.setStyleSheet(_menu_qss())
        for text, fn in (("Start core stack", self.start_stack), ("Stop core stack", self.stop_stack),
                         ("Stop everything Launchpad started", self.stop_all),
                         ("Restart running services", self.restart_running), None,
                         ("Refresh now", self._refresh_status), ("Export status…", self.export_status),
                         ("Open log folder", lambda: open_path(self.log_dir)), None,
                         ("Select models…", self.select_models)):
            if text is None: m.addSeparator()
            else: m.addAction(text).triggered.connect(fn)
        m.exec(self.cursor().pos())

    # ── details drawer ─────────────────────────────────────────────────────────
    def show_details(self, key: str) -> None:
        self._go("apps"); self._drawer.show_app(key)

    def show_log_in_panel(self, _path=None, _name: str = "", key: str | None = None) -> None:
        """Compat shim for the card menu: open the details drawer on the log."""
        if key is None and _path is not None:
            key = Path(_path).stem
        if key in self.cards:
            self.show_details(key)

    def hide_details(self) -> None:
        self._drawer.clear(); self._drawer.hide()

    # ── misc ───────────────────────────────────────────────────────────────────
    def _log(self, msg: str, level: str = "INFO", *, app: str = "", pid=None, event: str = "log") -> None:
        t = self._terminal
        if t is not None:
            try:
                t.append_message(msg, source="launchpad", level=level, application=app, pid=pid, event=event)
                return
            except Exception:
                pass
        print(f"[Launchpad] {msg}")

    def set_pinned(self, key: str, on: bool) -> None:
        (self.pinned.add if on else self.pinned.discard)(key)
        self._prefs.setValue("pinned", sorted(self.pinned))
        self._relayout()

    def lp_say(self, text: str, tone: str = "info", log: bool = True) -> None:
        # Routine info/ok toasts duplicate the structured launch/stop events; only
        # problems are mirrored into the terminal history.
        if log and tone in ("warn", "err"):
            self._log(text, "ERROR" if tone == "err" else "WARNING", event="toast")
        self._toast.lp_say(text, tone)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._toast.reposition()

    def closeEvent(self, event) -> None:
        self._closing = True
        if self._terminal is not None:
            self._terminal.stop_file_tailing()
        self._timer.stop()
        self._pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    win = Launchpad()
    win.resize(1180, 760)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
