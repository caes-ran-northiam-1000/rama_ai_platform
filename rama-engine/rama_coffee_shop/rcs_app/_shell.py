"""rama-shell wrapper (split from rcs_standalone)."""
from ._core import *  # noqa
from ._chat import *  # noqa
from ._drawer import *  # noqa
from ._pages import *  # noqa
from ._core import _shell_run  # noqa
try:
    from rama_shell_v5 import WidgetShell
except ImportError:
    WidgetShell = AppShell

# ======================================================== rama-shell wrapper ==
def _book_icon():
    p = QPainterPath()
    p.addRect(4, 3.5, 14, 17)
    p.moveTo(4, 3.5); p.lineTo(11, 7.5); p.lineTo(18, 3.5)
    p.moveTo(11, 7.5); p.lineTo(11, 20.5)
    return p


def _chip_icon2():
    p = QPainterPath()
    p.addRoundedRect(6, 6, 12, 12, 2, 2)
    p.addRect(9, 9, 6, 6)
    for x in (4, 10, 16):
        for y in (4, 18):
            p.addRect(x, y, 4, 2)
    return p


def _palette_icon():
    p = QPainterPath()
    p.addEllipse(12 - 8.5, 12 - 8.5, 17, 17)
    for x, y in ((12, 5.5), (18.5, 12), (12, 18.5), (5.5, 12)):
        p.addRect(x - 1.4, y - 1.4, 2.8, 2.8)
    return p


register_icon("book", _book_icon)
register_icon("chip2", _chip_icon2)
register_icon("palette", _palette_icon)


def _users_icon():
    from PySide6.QtGui import QPainterPath
    from PySide6.QtCore import QPointF
    p = QPainterPath()
    p.addEllipse(QPointF(8.5, 8), 3.2, 3.2)
    p.addEllipse(QPointF(15.5, 8), 3.2, 3.2)
    p.moveTo(3, 19.5); p.quadTo(3, 14.5, 8.5, 14.5)
    p.quadTo(12, 14.5, 12, 17); p.lineTo(12, 19.5)
    p.moveTo(12, 19.5); p.quadTo(12, 14.5, 15.5, 14.5)
    p.quadTo(21, 14.5, 21, 19.5)
    return p


def _sliders_icon():
    from PySide6.QtGui import QPainterPath
    p = QPainterPath()
    for y in (6.5, 12, 17.5):
        p.moveTo(4, y); p.lineTo(20, y)
        p.addEllipse(__import__("PySide6.QtCore", fromlist=["QPointF"]).QPointF(9 if y != 12 else 15, y), 2.2, 2.2)
    return p


def _activity_icon():
    from PySide6.QtGui import QPainterPath
    p = QPainterPath()
    p.moveTo(3.5, 12); p.lineTo(8, 12); p.lineTo(10.5, 5.5); p.lineTo(13.5, 18.5)
    p.lineTo(16, 12); p.lineTo(20.5, 12)
    return p


def _login_icon():
    from PySide6.QtGui import QPainterPath
    p = QPainterPath()
    p.moveTo(14.5, 4.5); p.lineTo(19.5, 4.5); p.lineTo(19.5, 9.5)
    p.moveTo(19, 5); p.lineTo(11, 13); p.lineTo(15.5, 13); p.lineTo(10.5, 19.5)
    p.lineTo(9, 18); p.lineTo(14, 12.5); p.lineTo(9.5, 12.5); p.closeSubpath()
    p.moveTo(4.5, 5.5); p.lineTo(4.5, 19.5); p.lineTo(20, 19.5)
    return p


register_icon("users", _users_icon)
register_icon("sliders", _sliders_icon)
register_icon("activity", _activity_icon)
register_icon("login", _login_icon)


def _folder_icon():
    from PySide6.QtGui import QPainterPath
    p = QPainterPath()
    p.moveTo(3, 6); p.lineTo(8.5, 6); p.lineTo(10.5, 8); p.lineTo(21, 8)
    p.lineTo(21, 20); p.lineTo(3, 20); p.closeSubpath()
    return p


register_icon("folder", _folder_icon)


class _Notice(QWidget):
    def __init__(self, eyebrow: str, title: str, text: str, button: tuple | None = None):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(Space.XXL + Space.XS, Space.XL, Space.XXL + Space.XS, Space.XL)
        v.setSpacing(Space.MD)
        e = QLabel(eyebrow); e.setObjectName("eyebrow")
        h = QLabel(title); h.setObjectName("h1")
        v.addWidget(e); v.addWidget(h)
        line = QFrame(); line.setFixedHeight(1)
        line.setObjectName("rcRule")
        v.addWidget(line)
        m = QLabel(text); m.setWordWrap(True)
        v.addWidget(m)
        if button:
            b = QPushButton(button[0]); b.setObjectName("primary"); b.clicked.connect(button[1])
            v.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
        v.addStretch(1)
        self._apply_theme()
        T.changed.connect(self._apply_theme)

    def _apply_theme(self):
        self.setStyleSheet(page_qss())


class CoffeeShell(WidgetShell):
    app_name = "Rama Coffee Shop"
    org = "Rama"
    defaults = {"theme": "midnight"}

    TABS = ["Chat", "Projects", "Knowledge", "Models", "Evaluation",
            "Users & Trust", "Organizations", "Settings", "Logs",
            "Sign In", "Configuration", "Feedback", "Themes"]

    _TAB_FOR = {
        "projects": "Projects", "knowledge": "Knowledge",
        "models": "Models", "evaluation": "Evaluation",
        "users-trust": "Users & Trust", "platform-settings": "Settings",
        "logs": "Logs", "orgs": "Organizations",
        "platform-login": "Sign In", "configuration": "Configuration",
        "feedback": "Feedback", "themes": "Themes",
    }

    def __init__(self, **kw):
        app = QApplication.instance()
        if app is not None:
            T.attach(app)           # design tokens follow the shell's palette/theme
        self.s = load_settings()
        self.engine = Engine()
        self.engine.managed_externally = True
        self.kb = Knowledge()
        for p in self.s.get("kb", []):
            try:
                self.kb.add(Path(p))
            except Exception:
                pass
        self.chat_page = ChatPage(self.engine, self.kb, self.s)
        # Rama Platform 2.0 shared backend (same accounts/history as web app)
        from ._platform import PlatformClient
        from ._platform_pages import (LoginPage, PlatformModelsPage,
                                      PlatformKnowledgePage, PlatformProjectsPage,
                                      PlatformOrgsPage, NotificationBell,
                                      EvaluationPage, LogsPage,
                                      PlatformSettingsPage, AdminPage)
        self.platform = PlatformClient()
        self._platform_ok = self.platform.restore()
        self.chat_page._platform = self.platform
        self._LoginPage, self._PlatformModelsPage = LoginPage, PlatformModelsPage
        self._PlatformKnowledgePage, self._EvaluationPage = PlatformKnowledgePage, EvaluationPage
        self._PlatformProjectsPage = PlatformProjectsPage
        self._PlatformOrgsPage = PlatformOrgsPage
        self._NotificationBell = NotificationBell
        self._LogsPage, self._PlatformSettingsPage = LogsPage, PlatformSettingsPage
        self._AdminPage = AdminPage
        self._drawer = ConversationsDrawer(self.chat_page, side="left" if DRAWER_ON_RIGHT else "right")
        self.chat_page.changed.connect(self._drawer.fill)
        self.chat_page.status.connect(self._drawer.fill)
        super().__init__()
        # one-color chrome: title bar + rail blend into the page background
        _win = (getattr(self, "ui", None) and getattr(self.ui, "colors", {}) or {}).get("window", "")
        if _win:
            self.setStyleSheet((self.styleSheet() or "") + f"\n#chrome {{ background: {_win}; }}")
        # C1: auto-load preset model on startup (background, non-blocking)
        QTimer.singleShot(800, self._auto_load_preset)
        # auto-attach to a running shared daemon (retries while it comes up)
        self._daemon_attach_tries = 0
        QTimer.singleShot(1500, self._auto_attach_daemon)
        # H5: _DownloadThread already toggles the LOCAL badge itself via
        # _pages._badge() — the old monkey-patch touched shell._badge on the
        # QApplication object and crashed inside the thread (D-05). Removed.
        # F5: plugin host — scan manifests at startup
        self.plugin_host = PluginHost()
        try:
            self.plugin_host.scan()
        except Exception:
            pass
        # G1: command palette — Ctrl+Shift+P
        self._palette = CommandPalette()
        self._palette.add("chat.new", "New conversation", self.chat_page.new_chat)
        self._palette.add("chat.search", "Search chats", self._drawer._focus_search)
        self._palette.add("kb.toggle", "Toggle knowledge grounding",
                          lambda: self.chat_page.kb_btn.toggle())
        self._palette.add("nav.configuration", "Open Configuration",
                          lambda: self._goto("configuration"))
        self._palette.add("nav.knowledge", "Open Knowledge",
                          lambda: self._goto("knowledge"))
        self._palette.add("sys.diagnostics", "Copy diagnostics",
                          self._copy_diagnostics)
        QShortcut(QKeySequence("Ctrl+Shift+P"), self, activated=self._open_palette)

    def _goto(self, key: str) -> None:
        try:
            self.show_page(key)   # AppShell page registry
        except Exception:
            pass

    def _feedback_page(self) -> QWidget:
        """D-c: rating histogram + error categories + per-model quality."""
        w = QWidget(); v = QVBoxLayout(w)
        v.addWidget(QLabel("FEEDBACK DASHBOARD"))
        self._fb_text = QTextEdit(); self._fb_text.setReadOnly(True)
        v.addWidget(self._fb_text)
        btn = QPushButton("Refresh"); btn.clicked.connect(self._refresh_feedback)
        v.addWidget(btn)
        self._refresh_feedback()
        return w

    def _refresh_feedback(self) -> None:
        try:
            rows = []
            if FEEDBACK_TSV.exists():
                import csv
                with open(FEEDBACK_TSV, newline="", encoding="utf-8") as f:
                    rows = list(csv.DictReader(f, delimiter="\t"))
            d = feedback_dashboard(rows)
            lines = ["Rating histogram:"]
            for k, v in d["rating_histogram"].items():
                lines.append(f"  {k}★  {'█' * v} {v}")
            lines.append("\nError categories:")
            for k, v in list(d["error_categories"].items())[:10]:
                lines.append(f"  {k}: {v}")
            lines.append("\nPer-model:")
            for m, st in d["per_model"].items():
                lines.append(f"  {m}: {st['count']} ratings, avg {st['avg_rating']}")
            self._fb_text.setPlainText("\n".join(lines) if rows else "No feedback yet.")
        except Exception as exc:
            self._fb_text.setPlainText(f"error: {exc}")

    def _copy_diagnostics(self) -> None:
        """I1: versions + model + settings (paths stripped) + recent log tail."""
        import platform, sys as _sys
        try:
            st = self.engine.backend.status() if self.engine.backend else None
            model = getattr(st, "source", "") or self.engine.source or "none"
        except Exception:
            model = "unknown"
        log_tail = ""
        try:
            logf = Path.home() / ".rama" / "logs" / "rcs.log"
            if logf.exists():
                log_tail = "\n".join(logf.read_text("utf-8", errors="replace").splitlines()[-200:])
        except Exception:
            pass
        diag = (
            f"RCS diagnostics\npython {platform.python_version()} · {platform.system()}\n"
            f"model: {model}\nengine loaded: {self.engine.loaded}\n"
            f"settings keys: {sorted(self.s.keys())}\n\n--- last log lines ---\n{log_tail}")
        QApplication.clipboard().setText(diag)
        self.chat_page.status.emit("diagnostics copied")

    def _open_palette(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Command palette")
        lay = QVBoxLayout(dlg)
        edit = QLineEdit(); edit.setPlaceholderText("Type a command…")
        lst = QListWidget(); lst.setMaximumHeight(240)
        lay.addWidget(edit); lay.addWidget(lst)
        def refresh(_t=""):
            lst.clear()
            for c in self._palette.match(edit.text()):
                it = QListWidgetItem(f"{c.name}  —  {c.hint}")
                it.setData(Qt.ItemDataRole.UserRole, c.name)
                lst.addItem(it)
        edit.textChanged.connect(refresh); refresh()
        def pick():
            it = lst.currentItem()
            if it:
                self._palette.run(it.data(Qt.ItemDataRole.UserRole))
                dlg.accept()
        lst.itemDoubleClicked.connect(lambda _i: pick())
        edit.returnPressed.connect(pick)
        dlg.exec()

    def _auto_load_preset(self) -> None:
        try:
            name = self.s.get("auto_load_preset")
            if not name or self.engine.loaded:
                return
            for pr in load_presets():
                if pr.get("name") == name and pr.get("model_path"):
                    from ._pages import _LoadThread, LoadRequest
                    req = LoadRequest(source=pr["model_path"], engine=pr.get("engine", "llama_cpp"),
                                      context_length=int(pr.get("context_length", 24576) or 24576),
                                      adapter=pr.get("adapter") or None,
                                      revision=None, trust_remote_code=False)
                    t = _LoadThread(self.engine.host or self.engine.backend, req)
                    t.done.connect(lambda st: self._preset_loaded(st, pr))
                    t.failed.connect(lambda m: print(f"[rcs] preset load failed: {m}"))
                    t.start()
                    return
        except Exception as exc:
            import logging
            logging.getLogger("rcs").exception("auto-load preset failed: %s", exc)

    def _auto_attach_daemon(self) -> None:
        """Attach to the shared daemon on startup when it's already running
        with a ready model. Retries every 10s (up to ~5) while it comes up;
        stops early once attached or a local model is loaded (local wins)."""
        try:
            backend = self.engine.backend
            if backend is None or getattr(backend, "daemon_preferred", False):
                return
            pair = getattr(getattr(backend, "mm", None), "_generation", None)
            if pair:
                return
            ok, _msg = try_attach_daemon(backend)
            if ok:
                self.chat_page.status.emit("attached to shared backend")
                return
            self._daemon_attach_tries += 1
            if self._daemon_attach_tries < 5:
                QTimer.singleShot(10000, self._auto_attach_daemon)
        except Exception:
            pass

    def _preset_loaded(self, st, pr: dict) -> None:
        try:
            self.engine.loaded = True
            self.engine.source = pr.get("model_path", "")
            # apply preset gen settings to backend config
            Settings.from_dict({k: v for k, v in pr.items() if k != "name"}).apply_to_backend(
                self.engine.host or self.engine.backend)
            self.chat_page.status.emit("preset model loaded")
        except Exception:
            pass

    def _v4_page(self, tab):
        key = tab.lower()
        if key == "chat":
            return self._chat_host()
        if key == "sign in" and not self._platform_ok:
            return self._LoginPage(self.platform, self._on_platform_login)
        if not self._platform_ok:
            return self._LoginPage(self.platform, self._on_platform_login)
        if key == "projects":
            return self._PlatformProjectsPage(self.platform)
        if key == "knowledge":
            return self._PlatformKnowledgePage(self.platform)
        if key == "models":
            return self._PlatformModelsPage(self.platform)
        if key == "evaluation":
            return self._EvaluationPage(self.platform)
        if key == "users & trust":
            if not (self.platform.user or {}).get("is_admin"):
                return self._denied_page("Admin only")
            return self._AdminPage(self.platform)
        if key == "organizations":
            try:
                flags = (self.platform.sydney_config() or {}).get("flags") or {}
            except Exception:
                flags = {}
            if not flags.get("sydney_orgs_v1"):
                return self._denied_page("Organizations disabled")
            return self._PlatformOrgsPage(self.platform)
        if key == "settings":
            return self._PlatformSettingsPage(self.platform)
        if key == "logs":
            return self._LogsPage(self.platform)
        if key == "configuration":
            return self._configuration_page()
        if key == "feedback":
            return self._feedback_page()
        if key == "themes":
            return self._themes_page()
        return super()._v4_page(tab)

    def _chat_host(self) -> QWidget:
        if not DRAWER_ON_RIGHT:
            return self.chat_page
        if getattr(self, "_chat_wrap", None) is None:
            self._drawer.setFixedWidth(300)
            wrap = QWidget()
            h = QHBoxLayout(wrap)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(0)
            h.addWidget(self.chat_page, 1)
            h.addWidget(self._drawer)
            self._chat_wrap = wrap
        return self._chat_wrap

    def _denied_page(self, text: str) -> QWidget:
        w = QWidget(); v = QVBoxLayout(w)
        v.addWidget(QLabel(text)); v.addStretch(1)
        return w

    def _configuration_page(self) -> QWidget:
        return getattr(self, "_config_page", None) or self._themes_page()

    def _on_platform_login(self):
        self._platform_ok = True
        try:
            self.top.rail.setCurrent(self.TABS.index("Chat"))
        except Exception:
            pass

    def _goto(self, key: str) -> None:
        try:
            label = self._TAB_FOR.get(key, key)
            self.top.rail.setCurrent(self.TABS.index(label))
        except Exception:
            pass

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not getattr(self, "_wired", False):
            self._wired = True
            QTimer.singleShot(0, self._wire_tab_order)

    def _wire_tab_order(self) -> None:
        """history list -> composer -> kb chip -> send -> (ChatPage chains the message actions)."""
        d, c = self._drawer, self.chat_page
        if d.window() is not c.window():
            return
        for a, b in ((d.list, c.edit), (c.edit, c.kb_btn), (c.kb_btn, c.send_btn)):
            QWidget.setTabOrder(a, b)
        c.relink_tab_order()

    def _themes_page(self) -> QWidget:
        from PySide6.QtWidgets import QSlider, QCheckBox, QFormLayout, QGroupBox
        w = QWidget(); v = QVBoxLayout(w)
        v.addWidget(QLabel("APPEARANCE"))
        h = QLabel("Rama Coffee Shop"); h.setStyleSheet("font-size:22px;font-weight:700")
        v.addWidget(h)
        g = QGroupBox("Display")
        f = QFormLayout(g)
        self._font_slider = QSlider(Qt.Orientation.Horizontal)
        self._font_slider.setRange(10, 22)
        self._font_slider.setValue(int(self.s.get("font_px", 14)))
        self._font_slider.valueChanged.connect(self._apply_font)
        f.addRow("Font size", self._font_slider)
        self._zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self._zoom_slider.setRange(80, 160)
        self._zoom_slider.setValue(int(self.s.get("zoom_pct", 100)))
        self._zoom_slider.valueChanged.connect(self._apply_zoom)
        f.addRow("Zoom %", self._zoom_slider)
        # G3: language selector — en/ne/hi catalogue (t() falls back to en)
        self._lang = QComboBox(); self._lang.addItems(["English", "नेपाली", "हिन्दी"])
        self._lang.setCurrentIndex({"en": 0, "ne": 1, "hi": 2}.get(self.s.get("lang", "en"), 0))
        self._lang.currentIndexChanged.connect(self._apply_lang)
        f.addRow("Language", self._lang)
        self._rm_check = QCheckBox("Reduce motion")
        self._rm_check.setChecked(bool(self.s.get("reduce_motion", False)))
        self._rm_check.toggled.connect(self._apply_motion)
        f.addRow("", self._rm_check)
        v.addWidget(g); v.addStretch(1)
        return w

    def _apply_font(self, px: int):
        self.s["font_px"] = px
        save_settings(self.s)
        app = QApplication.instance()
        if app:
            app.setFont(QFont("SF Pro Text", px))

    def _apply_zoom(self, pct: int):
        # Qt has no global zoom; scale via stylesheet font-size multiplier
        self.s["zoom_pct"] = pct
        save_settings(self.s)
        app = QApplication.instance()
        if app:
            f = app.font(); f.setPointSizeF(f.pointSizeF() * pct / 100.0); app.setFont(f)

    def _apply_lang(self, idx: int) -> None:
        self.s["lang"] = ["en", "ne", "hi"][idx]
        save_settings(self.s)

    def _apply_motion(self, on: bool):
        import os
        self.s["reduce_motion"] = bool(on)
        save_settings(self.s)
        os.environ["RCS_REDUCE_MOTION"] = "1" if on else "0"

    def _config_page(self) -> QWidget:
        if self.engine.backend is None:
            return _Notice("INFERENCE", "Configuration",
                           "The rama_coffee_shop backend was not found, so the demo engine is active. "
                           "Install or point RAMA_ROOT at the project to configure real models.")
        return FullModelsPage(self.engine.host or self.engine.backend, self._status_shim())

    def _status_shim(self):
        shell, engine, backend = self, self.engine, self.engine.host or self.engine.backend

        class _Shim:
            def refresh_status(self):
                st = backend.status()
                engine.loaded = st.loaded
                engine.source = st.source or ""
                shell._drawer.fill()

        return _Shim()

    def closeEvent(self, event):
        # A6: verify the generation worker actually stopped BEFORE unloading —
        # unloading under a live stream is the shutdown race from report_900.
        stopped = True
        try:
            self.engine.cancel()
            w = getattr(self.chat_page, "worker", None)
            if w is not None:
                w.wait(3000)
                stopped = not w.isRunning()
            if stopped:
                self.engine.unload()
            else:
                import logging
                logging.getLogger("rcs").warning(
                    "generation worker still running at shutdown; model left loaded")
        except Exception:
            pass
        # D17: cancel+join every registered background thread
        try:
            cancel_all_threads(2000)
        except Exception:
            pass
        save_settings(self.s)
        super().closeEvent(event)




def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    win = CoffeeShell()
    win.resize(1440, 900)
    win.show()
    return app.exec()
