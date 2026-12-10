"""Rama Platform 2.0 pages for RCS — Qt ports of the webapp pages
(Knowledge, Models, Evaluation, Users & trust, Settings, Logs)."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QSpinBox,
    QToolButton, QCompleter,
    QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ._platform import PlatformClient, PlatformError


# ---------------------------------------------------------------- helpers
class PasswordEdit(QLineEdit):
    """Password field with an eye button that toggles visibility."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEchoMode(QLineEdit.EchoMode.Password)
        self._eye = QToolButton(self)
        self._eye.setText("👁")
        self._eye.setCursor(Qt.CursorShape.PointingHandCursor)
        self._eye.setStyleSheet("border:none; background:transparent; color:palette(mid);")
        self._eye.setToolTip("Show password")
        self._eye.clicked.connect(self._toggle)

    def _toggle(self):
        shown = self.echoMode() == QLineEdit.EchoMode.Normal
        self.setEchoMode(QLineEdit.EchoMode.Password if shown else QLineEdit.EchoMode.Normal)
        self._eye.setText("🚫" if not shown else "👁")
        self._eye.setToolTip("Hide password" if not shown else "Show password")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._eye.setGeometry(self.width() - 32, (self.height() - 22) // 2, 28, 22)


def _sq(btn: QPushButton) -> QPushButton:
    """Square-ish button — no capsule rounding."""
    btn.setStyleSheet("QPushButton { border-radius: 3px; padding: 4px 10px; }")
    return btn


class _Worker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn
        self._keep = True

    def run(self):
        try:
            self.done.emit(self._fn())
        except Exception as exc:
            self.failed.emit(str(exc))


def _err(label: QLabel, exc):
    label.setText(f"⚠ {exc}")
    label.setStyleSheet("color:#d33")


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    return t


def _page_head(title: str, sub: str, actions: list[QPushButton] | None = None) -> QVBoxLayout:
    v = QVBoxLayout(); v.setSpacing(2)
    h = QLabel(f"<span style='font-size:20px;font-weight:700'>{title}</span>")
    h.setTextFormat(Qt.TextFormat.RichText)
    s = QLabel(sub); s.setStyleSheet("color: palette(mid);")
    v.addWidget(h); v.addWidget(s)
    if actions:
        ar = QHBoxLayout()
        for a in actions:
            ar.addWidget(a)
        ar.addStretch(1)
        v.addLayout(ar)
    return v


def _card(title: str = "") -> tuple[QFrame, QVBoxLayout]:
    f = QFrame(); f.setFrameShape(QFrame.Shape.StyledPanel)
    f.setStyleSheet("QFrame { background: palette(base); border: 1px solid palette(mid);"
                    " border-radius: 10px; }")
    v = QVBoxLayout(f); v.setContentsMargins(14, 12, 14, 12); v.setSpacing(8)
    if title:
        t = QLabel(f"<b>{title}</b>"); t.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(t)
    return f, v


_WORKERS: set = set()


def _safe(fn):
    def _w(*a):
        try:
            fn(*a)
        except RuntimeError:
            pass   # widget was deleted (page rebuilt or locked) before the call landed
    return _w


def _run(fn, on_done, on_fail=None):
    w = _Worker(fn)
    w.done.connect(_safe(on_done))
    if on_fail:
        w.failed.connect(on_fail)
    _WORKERS.add(w)                       # keep a Python ref until the thread ends
    w.finished.connect(lambda: _WORKERS.discard(w))
    w.finished.connect(w.deleteLater)    # never GC a running QThread
    w.start()
    return w


def _fmt_date(ts) -> str:
    try:
        if isinstance(ts, str):
            from datetime import datetime
            return datetime.fromisoformat(ts.replace("Z", "+00:00")).strftime("%d %b %Y, %H:%M")
        return time.strftime("%d %b %Y, %H:%M", time.localtime(float(ts)))
    except (TypeError, ValueError, OSError):
        return "—"


def _fmt_ms(ms) -> str:
    if ms is None:
        return "—"
    ms = float(ms)
    return f"{ms/1000:.1f}s" if ms >= 1000 else f"{ms:.0f}ms"


def _fmt_bytes(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "—"
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.1f} {u}" if u != "B" else f"{int(n)} B"
        n /= 1024
    return "—"


# ---------------------------------------------------------------- login gate
class LoginPage(QWidget):
    """Platform sign-in — spacious centered card, same credentials as the web app."""

    def __init__(self, client: PlatformClient, on_success):
        super().__init__()
        self.client, self.on_success = client, on_success
        self.setStyleSheet("background: palette(window);")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # -- hero / brand block ----------------------------------------------
        hero = QVBoxLayout()
        hero.setSpacing(6)
        hero.setContentsMargins(0, 0, 0, 0)
        brand = QLabel("RAMA")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand.setStyleSheet("font-size: 44px; font-weight: 800; letter-spacing: 10px;"
                            " color: palette(text);")
        tag = QLabel("Grounded research")
        tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tag.setStyleSheet("font-size: 14px; color: palette(mid); letter-spacing: 2px;")
        hero.addWidget(brand); hero.addWidget(tag)
        hero.addSpacing(10)
        sub = QLabel("Sign in to continue — your account, history and knowledge "
                     "are shared with the web app.")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        sub.setStyleSheet("color: palette(mid); font-size: 12px;")
        hero.addWidget(sub)
        outer.addLayout(hero)
        outer.addSpacing(36)

        # -- card -------------------------------------------------------------
        card = QFrame()
        card.setMaximumWidth(400)
        card.setStyleSheet(
            "QFrame { background: palette(base); border: 1px solid palette(mid);"
            " border-radius: 16px; }")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(36, 32, 36, 32)
        cv.setSpacing(18)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(14)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.user = QLineEdit()
        self.user.setPlaceholderText("username or email")
        self.user.setMinimumHeight(40)
        self.pw = PasswordEdit()
        self.pw.setPlaceholderText("password")
        self.pw.setMinimumHeight(40)
        form.addRow("Username", self.user)
        form.addRow("Password", self.pw)
        cv.addLayout(form)

        # autofill: saved credential appears as a dropdown on the fields
        creds = self.client.saved_credentials() or {}
        if creds.get("username"):
            from PySide6.QtCore import QStringListModel
            comp = QCompleter([creds["username"]], self)
            comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            comp.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            self.user.setCompleter(comp)
            comp.activated.connect(lambda _t: self.pw.setText(creds.get("password", "")))

        self.err = QLabel("")
        self.err.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.err.setStyleSheet("color: #d33; font-size: 12px;")
        self.err.setWordWrap(True)
        cv.addWidget(self.err)

        self.btn = QPushButton("Sign in")
        self.btn.setDefault(True)
        self.btn.setMinimumHeight(44)
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.setStyleSheet(
            "QPushButton { border-radius: 10px; font-weight: 600; font-size: 14px; }"
            "QPushButton:disabled { color: palette(mid); }")
        self.btn.clicked.connect(self._login)
        self.pw.returnPressed.connect(self._login)
        cv.addWidget(self.btn)

        self.dev_btn = QPushButton("Dev sign-in")
        self.dev_btn.setMinimumHeight(36)
        self.dev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dev_btn.setToolTip("Passwordless session via /api/auth/dev-login — dev builds only")
        self.dev_btn.setStyleSheet(
            "QPushButton { border-radius: 10px; font-weight: 600; font-size: 13px; }"
            "QPushButton:disabled { color: palette(mid); }")
        self.dev_btn.clicked.connect(self._dev_login)
        cv.addWidget(self.dev_btn)

        note = QLabel("Session remembered for 24 hours on this device.")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        note.setStyleSheet("color: palette(mid); font-size: 11px;")
        cv.addWidget(note)

        outer.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(1)

    def _login(self):
        self.err.setText("")
        self.btn.setEnabled(False)
        self.btn.setText("Signing in…")
        def _attempt():
            try:
                return self.client.login(self.user.text().strip(), self.pw.text())
            except PlatformError:
                # dev builds: fall back to passwordless dev session
                return self.client.dev_login()
        _run(_attempt,
             lambda r: (self.btn.setEnabled(True), self.btn.setText("Sign in"),
                        self.on_success()),
             lambda e: (self.btn.setEnabled(True), self.btn.setText("Sign in"),
                        _err(self.err, e)))

    def _dev_login(self):
        self.err.setText("")
        self.dev_btn.setEnabled(False)
        self.dev_btn.setText("Signing in…")
        _run(lambda: self.client.dev_login(),
             lambda r: (self.dev_btn.setEnabled(True), self.dev_btn.setText("Dev sign-in"),
                        self.on_success()),
             lambda e: (self.dev_btn.setEnabled(True), self.dev_btn.setText("Dev sign-in"),
                        _err(self.err, e)))


# ---------------------------------------------------------------- knowledge
class PlatformKnowledgePage(QWidget):
    """Webapp Knowledge: collections rail + collection detail + doc tree + search."""

    def __init__(self, client: PlatformClient):
        super().__init__()
        self.client = client
        self._cols, self._active, self._docs = [], None, []
        self._creating = False

        root = QVBoxLayout(self); root.setContentsMargins(20, 16, 20, 16); root.setSpacing(12)
        root.addLayout(_page_head(
            "Knowledge", "Collections of documents Rama searches and cites when answering.",
            [self._mk("Rebuild embeddings", self._reindex, admin=True),
             self._mk("New collection", self._new_col, primary=True)]))

        body = QHBoxLayout(); body.setSpacing(14)
        # collections column
        left = QVBoxLayout(); left.setSpacing(6)
        self.col_box = QVBoxLayout(); self.col_box.setSpacing(6)
        left.addLayout(self.col_box); left.addStretch(1)
        lw = QWidget(); lw.setLayout(left); lw.setFixedWidth(240)
        body.addWidget(lw)

        # detail column
        self.detail = QWidget(); self.dlay = QVBoxLayout(self.detail)
        self.dlay.setContentsMargins(0, 0, 0, 0); self.dlay.setSpacing(12)
        self.dlay.addStretch(1)
        body.addWidget(self.detail, 1)
        root.addLayout(body, 1)
        self.refresh()

    def _mk(self, text, fn, primary=False, admin=False):
        b = QPushButton(text)
        if primary:
            b.setDefault(True)
        b.clicked.connect(fn)
        if admin:
            b.setToolTip("Administrator action")
        return b

    def refresh(self):
        _run(self.client.collections, self._fill_cols,
             lambda e: QMessageBox.warning(self, "Knowledge", str(e)))

    def _fill_cols(self, cols):
        self._cols = cols or []
        while self.col_box.count():
            it = self.col_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for c in self._cols:
            cid = c.get("collection_id")
            b = QPushButton()
            b.setCheckable(True)
            b.setChecked(cid == self._active)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            badge = "Shared" if c.get("scope") == "global" else "Mine"
            b.setText(f"{c.get('name','?')}\n{c.get('documents',0)} documents · "
                      f"{int(c.get('chunks',0) or 0):,} passages   [{badge}]")
            b.setStyleSheet(
                "QPushButton { text-align:left; padding:10px 12px; border-radius:10px;"
                " border:1px solid palette(mid); }"
                "QPushButton:checked { background: palette(highlight);"
                " color: palette(highlighted-text); border-color: palette(highlight); }")
            b.clicked.connect(lambda _=False, i=cid: self._select(i))
            self.col_box.addWidget(b)
        if not self._active and self._cols:
            self._select(self._cols[0].get("collection_id"))
        elif self._active:
            self._load_docs()

    def _select(self, cid):
        self._active = cid
        self._fill_cols(self._cols)   # refresh checkmarks
        self._load_docs()

    def _load_docs(self):
        cur = next((c for c in self._cols if c.get("collection_id") == self._active), None)
        self._can_write = bool(cur) and (cur.get("scope") == "personal"
                                       or (self.client.user or {}).get("is_admin"))
        self._clear_detail()
        cur = next((c for c in self._cols if c.get("collection_id") == self._active), None)
        if not cur:
            return
        head, hv = _card()
        title = QLabel(f"<b style='font-size:15px'>{cur.get('name','')}</b>")
        title.setTextFormat(Qt.TextFormat.RichText)
        hv.addWidget(title)
        if cur.get("description"):
            d = QLabel(cur["description"]); d.setStyleSheet("color: palette(mid);")
            d.setWordWrap(True); hv.addWidget(d)
        meta = QLabel(f"{cur.get('scope','personal')} · imported from knowledge paths")
        meta.setStyleSheet("color: palette(mid); font-size: 11px;")
        hv.addWidget(meta)
        can_write = getattr(self, "_can_write", False)
        if can_write:
            dz = QPushButton("⬆  Drop files here or click to choose")
            dz.setStyleSheet("QPushButton { padding: 22px; border: 1px dashed palette(mid);"
                             " border-radius: 10px; color: palette(mid); }")
            dz.clicked.connect(self._upload)
            hv.addWidget(dz)
            self._fmt_lbl = QLabel(""); self._fmt_lbl.setStyleSheet("color: palette(mid); font-size: 10px;")
            hv.addWidget(self._fmt_lbl)
            _run(self.client.knowledge_formats,
                 lambda f: (dz.setToolTip(" ".join(f.get("extensions", []))),
                            self._fmt_lbl.setText(" ".join(f.get("extensions", [])))))
        row = QHBoxLayout()
        db = QPushButton("Delete"); db.setToolTip("Delete collection")
        db.clicked.connect(lambda: self._delete_collection(cur))
        row.addStretch(1); row.addWidget(db)
        hv.addLayout(row)
        self.dlay.insertWidget(0, head)

        docs_card, dv = _card()
        self.doc_tree = QTreeWidget()
        self.doc_tree.setHeaderLabels(["Document", "Status", "Passages", "Size", "Added"])
        self.doc_tree.setColumnWidth(0, 380)
        self.doc_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.doc_tree.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.doc_tree.itemDoubleClicked.connect(self._doc_double)
        self.doc_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.doc_tree.customContextMenuRequested.connect(self._doc_menu)
        dv.addWidget(self.doc_tree, 1)
        self.dlay.insertWidget(1, docs_card)

        search_card, sv = _card()
        srow = QHBoxLayout()
        self.q = QLineEdit(); self.q.setPlaceholderText(f"Test search in {cur.get('name','')}")
        self.q.returnPressed.connect(self._search)
        sq = QPushButton("Search"); sq.clicked.connect(self._search)
        srow.addWidget(self.q, 1); srow.addWidget(sq)
        sv.addLayout(srow)
        self.results = QTextBrowser(); self.results.setOpenExternalLinks(False)
        self.results.setMaximumHeight(200)
        sv.addWidget(self.results)
        self.dlay.insertWidget(2, search_card)
        self._load_docs_data()

    def _load_docs_data(self):
        _run(lambda: self.client.documents(self._active), self._fill_docs,
             lambda e: QMessageBox.warning(self, "Knowledge", str(e)))

    def _fill_docs(self, docs):
        self._docs = docs or []
        self.doc_tree.clear()
        # folder tree from doc names ("main/01_x/file.txt")
        root = QTreeWidgetItem(["", "", "", "", ""])
        nodes = {"": root}
        def _node(path):
            if path in nodes:
                return nodes[path]
            parent_path, _, name = path.rpartition("/")
            parent = _node(parent_path)
            it = QTreeWidgetItem([name, "", "", "", ""])
            it.setFlags(Qt.ItemFlag.ItemIsEnabled)
            it.setExpanded(False)
            parent.addChild(it)
            nodes[path] = it
            return it
        for d in self._docs:
            name = d.get("name", "?")
            parts = name.split("/")
            folder = "/".join(parts[:-1])
            node = _node(folder) if folder else root
            base = parts[-1] if parts else name
            status = d.get("status", "")
            badge = {"ready": "✓ Ready", "processing": "… Processing",
                     "failed": "✗ Failed"}.get(status, status)
            it = QTreeWidgetItem([base, badge, str(d.get("chunks") or "—"),
                                  _fmt_bytes(d.get("bytes", 0)), _fmt_date(d.get("created_at", 0))])
            it.setData(0, Qt.ItemDataRole.UserRole, d.get("document_id"))
            it.setToolTip(0, name)

            if d.get("error"):
                it.setToolTip(1, str(d["error"]))
            node.addChild(it)
        self.doc_tree.addTopLevelItem(root)
        root.setExpanded(True)
        # hide the synthetic root row
        try:
            self.doc_tree.setFirstColumnSpanned(root, self.doc_tree.columnCount() - 1)
        except (TypeError, RuntimeError):
            pass
        for i in range(self.doc_tree.topLevelItemCount()):
            self.doc_tree.topLevelItem(i).setHidden(i == 0 and
                self.doc_tree.topLevelItem(i).childCount() and
                not self.doc_tree.topLevelItem(i).text(0))

    def _doc_menu(self, pos):
        item = self.doc_tree.itemAt(pos)
        if not item:
            return
        did = item.data(0, Qt.ItemDataRole.UserRole)
        if not did:
            return
        m = QMenu(self)
        act = m.addAction("Delete document")
        if m.exec(self.doc_tree.viewport().mapToGlobal(pos)) == act:
            if QMessageBox.question(self, "Delete document",
                                    f'Delete "{item.text(0)}"?',
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                _run(lambda: self.client.delete_document(did),
                     lambda r: self._load_docs_data(),
                     lambda e: QMessageBox.warning(self, "Delete", str(e)))

    def _doc_double(self, item, _col):
        did = item.data(0, Qt.ItemDataRole.UserRole)
        if did:
            QMessageBox.information(self, "Document", f"document_id: {did}")

    def _clear_detail(self):
        while self.dlay.count() > 1:
            it = self.dlay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def _new_col(self):
        name, ok = QInputDialog.getText(self, "New collection", "Name:")
        if not (ok and name.strip()):
            return
        desc, ok2 = QInputDialog.getMultiLineText(self, "New collection", "Description (optional):")
        scope = "global" if (self.client.user or {}).get("is_admin") and \
            QMessageBox.question(self, "Visibility", "Shared with everyone?",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                 QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes \
            else "personal"
        _run(lambda: self.client.create_collection(name.strip(), scope=scope),
             lambda c: self.refresh(),
             lambda e: QMessageBox.warning(self, "Collection", str(e)))

    def _delete_collection(self, cur):
        if QMessageBox.question(self, "Delete collection",
                                f'Delete "{cur.get("name")}" and all its documents?',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        _run(lambda: self.client.delete_collection(cur["collection_id"]),
             lambda r: (setattr(self, "_active", None), self.refresh()),
             lambda e: QMessageBox.warning(self, "Delete", str(e)))

    def _upload(self):
        from PySide6.QtWidgets import QFileDialog
        files, _ = QFileDialog.getOpenFileNames(self, "Upload documents")
        if not files or not self._active:
            return
        import urllib.request
        for f in files:
            p = Path(f)
            boundary = "----rcs" + str(int(time.time() * 1000))
            body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                    f"filename=\"{p.name}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
                    ).encode() + p.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
            req = urllib.request.Request(
                f"{self.client.base}/api/knowledge/collections/{self._active}/documents",
                data=body, method="POST")
            req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
            try:
                with self.client._opener.open(req, timeout=300) as r:
                    r.read()
            except Exception as e:
                QMessageBox.warning(self, "Upload", f"{p.name}: {e}")
        self._load_docs_data()

    def _search(self):
        q = self.q.text().strip()
        if not q:
            return
        t0 = time.time()

        def _hit(s):
            head = str(s.get("document_name", "?"))
            if s.get("page"):
                head += f" · p.{s['page']}"
            if s.get("relevance") is not None:
                head += f" · {round(float(s['relevance']) * 100)}%"
            q_ = s.get("question")
            qtxt = f"{q_} — " if q_ else ""
            return (f"<p><b>{head}</b><br>"
                    f"<span style='color:#888'>{qtxt}{(s.get('text') or '')[:800]}</span></p>")

        _run(lambda: self.client.knowledge_search(q, [self._active], limit=10),
             lambda r: (self.results.setHtml(
                 "".join(_hit(s) for s in (r.get("results") or []))
                 or "<i>No matching passages.</i>"),
                 setattr(self, "_search_ms", int((time.time() - t0) * 1000))),
             lambda e: QMessageBox.warning(self, "Search", str(e)))

    def _reindex(self):
        _run(self.client.reindex_embeddings,
             lambda r: QMessageBox.information(self, "Embeddings",
                                               f"Embedded {r.get('embedded', 0)} passages."),
             lambda e: QMessageBox.warning(self, "Embeddings", str(e)))


# ---------------------------------------------------------------- sydney projects
class PlatformProjectsPage(QWidget):
    """Sydney workspace projects — webapp_1 Projects/ProjectDetail parity:
    project list, documents (upload/index/summarize/treaty), linked chats,
    saved analyses, project ask, collection references, notes, export."""

    _STYLES = [("executive", "Executive"), ("detailed", "Detailed"),
               ("sectioned", "Sectioned"), ("critical", "Critical")]
    _TERMINAL = {"ready", "indexed", "failed", "deleted"}

    def __init__(self, client: PlatformClient):
        super().__init__()
        self.client = client
        self._projects: list = []
        self._active: str | None = None
        self._detail: dict | None = None
        self._collections: list = []

        root = QVBoxLayout(self); root.setContentsMargins(20, 16, 20, 16); root.setSpacing(12)
        root.addLayout(_page_head(
            "Projects",
            "Group chats, documents, notes and analyses around one body of work "
            "(shared Sydney workspace — same projects as the web app).",
            [self._mk_btn("New project", self._new_project, primary=True),
             self._mk_btn("Show archived", self._toggle_archived, checkable=True)]))
        self._show_archived = False

        body = QHBoxLayout(); body.setSpacing(14)
        left = QVBoxLayout(); left.setSpacing(6)
        self.proj_box = QVBoxLayout(); self.proj_box.setSpacing(6)
        left.addLayout(self.proj_box); left.addStretch(1)
        lw = QWidget(); lw.setLayout(left); lw.setFixedWidth(260)
        body.addWidget(lw)

        self.detail = QWidget(); self.dlay = QVBoxLayout(self.detail)
        self.dlay.setContentsMargins(0, 0, 0, 0); self.dlay.setSpacing(12)
        self.dlay.addStretch(1)
        body.addWidget(self.detail, 1)
        root.addLayout(body, 1)
        self.refresh()

    # -- helpers ---------------------------------------------------------------
    def _mk_btn(self, text, fn, primary=False, checkable=False):
        b = QPushButton(text)
        if primary:
            b.setDefault(True)
        if checkable:
            b.setCheckable(True)
        b.clicked.connect(fn)
        return b

    def refresh(self):
        _run(lambda: self.client.sydney_projects(self._show_archived),
             self._fill_projects,
             lambda e: QMessageBox.warning(self, "Projects", str(e)))

    def _fill_projects(self, projects):
        self._projects = projects or []
        while self.proj_box.count():
            it = self.proj_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for p in self._projects:
            pid = p.get("project_id")
            b = QPushButton()
            b.setCheckable(True)
            b.setChecked(pid == self._active)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            badge = " · archived" if p.get("archived") else ""
            b.setText(f"{p.get('title','?')}{badge}\n"
                      f"{p.get('document_count', 0)} docs · {p.get('chat_count', 0)} chats")
            b.setStyleSheet(
                "QPushButton { text-align:left; padding:10px 12px; border-radius:10px;"
                " border:1px solid palette(mid); }"
                "QPushButton:checked { background: palette(highlight);"
                " color: palette(highlighted-text); border-color: palette(highlight); }")
            b.clicked.connect(lambda _=False, i=pid: self._select(i))
            self.proj_box.addWidget(b)
        if not self._projects:
            lbl = QLabel("No projects yet — create one to group chats and documents.")
            lbl.setStyleSheet("color: palette(mid);"); lbl.setWordWrap(True)
            self.proj_box.addWidget(lbl)
        elif self._active:
            self._load_detail()
        else:
            self._active = self._projects[0].get("project_id")
            self._fill_projects(self._projects)

    def _select(self, pid):
        self._active = pid
        self._fill_projects(self._projects)

    def _load_detail(self):
        _run(lambda: self.client.sydney_project(self._active), self._show_detail,
             lambda e: QMessageBox.warning(self, "Project", str(e)))

    def _show_detail(self, d):
        self._detail = d or {}
        self._clear_detail()
        pid = self._active

        # header card
        head, hv = _card()
        h = QLabel(f"<b style='font-size:17px'>{d.get('title','')}</b>")
        h.setTextFormat(Qt.TextFormat.RichText)
        hv.addWidget(h)
        if d.get("description"):
            desc = QLabel(d["description"]); desc.setWordWrap(True)
            desc.setStyleSheet("color: palette(mid);"); hv.addWidget(desc)
        row = QHBoxLayout()
        for label, fn in (("Archive" if not d.get("archived") else "Restore",
                           lambda: self._archive(not d.get("archived"))),
                          ("Export zip", self._export),
                          ("Delete", self._delete)):
            b = QPushButton(label); b.clicked.connect(fn); row.addWidget(b)
        row.addStretch(1)
        hv.addLayout(row)
        self.dlay.insertWidget(0, head)

        # tabs
        tabs = QTabWidget()
        tabs.addTab(self._overview_tab(pid), "Overview")
        tabs.addTab(self._documents_tab(pid, d.get("documents") or []), "Documents")
        tabs.addTab(self._chats_tab(pid, d.get("chats") or []), "Chats")
        tabs.addTab(self._analyses_tab(pid, d.get("documents") or []), "Analyses")
        tabs.addTab(self._ask_tab(pid, d.get("documents") or []), "Ask")
        tabs.addTab(self._canvas_tab(pid, d.get("documents") or []), "Canvas")
        tabs.addTab(self._activity_tab(pid), "Activity")
        tabs.addTab(self._intel_tab(pid, d.get("documents") or []), "Intel")
        self.dlay.insertWidget(1, tabs, 1)

    # -- tabs -------------------------------------------------------------------
    def _overview_tab(self, pid):
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(10)
        stats_row = QHBoxLayout(); self._stat_lbls = {}
        for key in ("document_count", "indexed_count", "chat_count", "summary_count"):
            card = QFrame(); card.setFrameShape(QFrame.Shape.StyledPanel)
            cv = QVBoxLayout(card); cv.setContentsMargins(10, 8, 10, 8); cv.setSpacing(0)
            val = QLabel("…"); val.setStyleSheet("font-size:16px;font-weight:600")
            lab = QLabel(key.replace("_", " ")); lab.setStyleSheet("color: palette(mid); font-size:11px")
            cv.addWidget(val); cv.addWidget(lab)
            stats_row.addWidget(card, 1)
            self._stat_lbls[key] = val
        v.addLayout(stats_row)
        _run(lambda: self.client.sydney_project_stats(pid), self._fill_stats,
             lambda e: None)

        cf, cv = _card("Notes")
        self.notes_edit = QPlainTextEdit(); self.notes_edit.setPlaceholderText(
            "Working notes, decisions and open questions for this project.")
        self.notes_edit.setMinimumHeight(140)
        cv.addWidget(self.notes_edit)
        nb = QPushButton("Save notes"); nb.clicked.connect(self._save_notes)
        cv.addWidget(nb, 0, Qt.AlignmentFlag.AlignLeft)
        v.addWidget(cf)

        rf, rv = _card("Collections")
        rv.addWidget(QLabel("Chats in this project search the collections ticked here. "
                            "Saved on the server — shared with the web app."))
        self.refs_box = QVBoxLayout(); self.refs_box.setSpacing(2)
        rv.addLayout(self.refs_box)
        v.addWidget(rf)
        _run(self.client.collections, self._fill_refs, lambda e: None)
        if pid:
            _run(lambda: self.client.sydney_project_collections(pid),
                 lambda r: self._apply_refs(r or {}), lambda e: None)
        self._refs = []
        v.addStretch(1)
        return w

    def _fill_stats(self, s):
        s = s or {}
        for k, lbl in getattr(self, "_stat_lbls", {}).items():
            lbl.setText(str(s.get(k, 0)))

    def _save_notes(self):
        _run(lambda: self.client.sydney_save_notes(self._active, self.notes_edit.toPlainText()),
             lambda r: QMessageBox.information(self, "Notes", "Notes saved."),
             lambda e: QMessageBox.warning(self, "Notes", str(e)))

    def _fill_refs(self, cols):
        self._collections = cols or []
        # re-render checkboxes preserving current selection
        cur = getattr(self, "_refs", [])
        while self.refs_box.count():
            it = self.refs_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for c in self._collections:
            cid = c.get("collection_id")
            cb = QCheckBox(f"{c.get('name','?')}  ({c.get('documents',0)} docs)")
            cb.setChecked(cid in cur)
            cb.toggled.connect(lambda on, i=cid: self._toggle_ref(i, on))
            self.refs_box.addWidget(cb)

    def _apply_refs(self, r):
        self._refs = list(r.get("collection_ids") or [])
        if getattr(self, "refs_box", None) is not None:
            self._fill_refs(self._collections)

    def _toggle_ref(self, cid, on):
        cur = getattr(self, "_refs", [])
        nxt = list(cur)
        if on and cid not in nxt:
            nxt.append(cid)
        elif not on and cid in nxt:
            nxt.remove(cid)
        self._refs = nxt
        _run(lambda: self.client.sydney_set_collections(self._active, nxt),
             lambda r: self._apply_refs(r or {}),
             lambda e: QMessageBox.warning(self, "Collections", str(e)))

    def _documents_tab(self, pid, docs):
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(8)
        up = QPushButton("⬆  Upload documents…")
        up.setStyleSheet("QPushButton { padding: 14px; border: 1px dashed palette(mid);"
                         " border-radius: 10px; color: palette(mid); }")
        up.clicked.connect(self._upload_docs)
        v.addWidget(up)
        self.doc_table = _table(["Document", "Status", "Pages", "Added", ""])
        v.addWidget(self.doc_table, 1)
        self._fill_doc_table(docs)
        hint = QLabel("Index embeds a document for project Q&A. Summarise/Treaty save "
                      "results under Analyses.")
        hint.setStyleSheet("color: palette(mid); font-size: 11px")
        hint.setWordWrap(True)
        v.addWidget(hint)
        return w

    def _fill_doc_table(self, docs):
        self._docs = docs or []
        t = self.doc_table
        t.setRowCount(0)
        for d in self._docs:
            row = t.rowCount(); t.insertRow(row)
            name = d.get("title") or d.get("filename") or "?"
            t.setItem(row, 0, QTableWidgetItem(f"{name}\n{d.get('filename','')}"))
            t.setItem(row, 1, QTableWidgetItem(str(d.get("status") or "—")))
            t.setItem(row, 2, QTableWidgetItem(str(d.get("page_count") or "—")))
            t.setItem(row, 3, QTableWidgetItem(_fmt_date(d.get("created_at", 0))))
            cell = QWidget(); cl = QHBoxLayout(cell); cl.setContentsMargins(2, 0, 2, 0)
            for label, fn in (("Index", lambda i=row: self._doc_index(i)),
                              ("Summarise", lambda i=row: self._doc_summarize(i)),
                              ("Treaty", lambda i=row: self._doc_treaty(i)),
                              ("Delete", lambda i=row: self._doc_delete(i))):
                b = QPushButton(label); b.setStyleSheet("padding:2px 8px;")
                if label == "Delete":
                    b.setStyleSheet("padding:2px 8px; color:#d33;")
                b.clicked.connect(fn); cl.addWidget(b)
            cl.addStretch(1)
            t.setCellWidget(row, 4, cell)
        t.resizeRowsToContents()

    def _doc(self, row):
        docs = getattr(self, "_docs", [])
        return docs[row] if 0 <= row < len(docs) else None

    def _doc_index(self, row):
        d = self._doc(row)
        if not d:
            return
        _run(lambda: self.client.sydney_index_document(self._active, d["document_id"]),
             lambda r: (QMessageBox.information(self, "Index", "Indexing started."),
                        self._load_detail()),
             lambda e: QMessageBox.warning(self, "Index", str(e)))

    def _doc_summarize(self, row):
        d = self._doc(row)
        if not d:
            return
        style, ok = QInputDialog.getItem(self, "Summarise", "Style:",
                                         [s for s, _ in self._STYLES], 0, False)
        if not ok:
            return
        words, ok2 = QInputDialog.getInt(self, "Summarise", "Max words (50–5000):",
                                         500, 50, 5000, 50)
        if not ok2:
            return
        _run(lambda: self.client.sydney_summarize(d["document_id"], style, words),
             lambda r: (QMessageBox.information(self, "Summary", "Summary saved to Analyses."),
                        self._load_detail()),
             lambda e: QMessageBox.warning(self, "Summary", str(e)))

    def _doc_treaty(self, row):
        d = self._doc(row)
        if not d:
            return
        _run(lambda: self.client.sydney_treaty(d["document_id"]),
             lambda r: (QMessageBox.information(self, "Treaty", "Analysis saved to Analyses."),
                        self._load_detail()),
             lambda e: QMessageBox.warning(self, "Treaty", str(e)))

    def _doc_delete(self, row):
        d = self._doc(row)
        if not d:
            return
        if QMessageBox.question(self, "Delete document",
                                f'Delete "{d.get("filename")}"?',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        _run(lambda: self.client.sydney_delete_document(d["document_id"]),
             lambda r: self._load_detail(),
             lambda e: QMessageBox.warning(self, "Delete", str(e)))

    def _upload_docs(self):
        from PySide6.QtWidgets import QFileDialog
        files, _ = QFileDialog.getOpenFileNames(
            self, "Upload documents",
            "", "Documents (*.pdf *.md *.markdown *.txt *.docx *.epub *.csv *.json *.jsonl)")
        if not files or not self._active:
            return
        for f in files:
            try:
                self.client.sydney_upload_document(self._active, f)
            except PlatformError as e:
                QMessageBox.warning(self, "Upload", f"{Path(f).name}: {e}")
        self._load_detail()

    def _chats_tab(self, pid, linked):
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(8)
        row = QHBoxLayout()
        self.chat_pick = QComboBox()
        _run(self.client.conversations, self._fill_chat_pick, lambda e: None)
        link = QPushButton("Link chat"); link.clicked.connect(self._link_chat)
        row.addWidget(self.chat_pick, 1); row.addWidget(link)
        v.addLayout(row)
        self.chats_list = QVBoxLayout(); self.chats_list.setSpacing(4)
        v.addLayout(self.chats_list)
        self._linked = linked or []
        self._fill_linked()
        v.addStretch(1)
        return w

    def _fill_chat_pick(self, convs):
        self._convs = convs or []
        self.chat_pick.clear()
        linked_ids = {c.get("chat_id") for c in getattr(self, "_linked", [])}
        self.chat_pick.addItem("Choose a chat…", "")
        for c in self._convs:
            cid = c.get("id") or c.get("conversation_id")
            if cid and cid not in linked_ids:
                self.chat_pick.addItem(c.get("title") or "Untitled", cid)
        if getattr(self, "chats_list", None) is not None:
            self._fill_linked()   # refresh titles now that conversations loaded

    def _fill_linked(self):
        while self.chats_list.count():
            it = self.chats_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        titles = {c.get("id") or c.get("conversation_id"): (c.get("title") or "Untitled")
                  for c in getattr(self, "_convs", [])}
        for l in getattr(self, "_linked", []) or []:
            cid = l.get("chat_id")
            lbl = QLabel(f"• {titles.get(cid, 'Untitled chat')}  "
                         f"<span style='color:palette(mid);font-size:11px'>{cid}</span>")
            lbl.setTextFormat(Qt.TextFormat.RichText); lbl.setWordWrap(True)
            self.chats_list.addWidget(lbl)
        if not getattr(self, "_linked", None):
            p = QLabel("No chats linked yet."); p.setStyleSheet("color: palette(mid);")
            self.chats_list.addWidget(p)

    def _link_chat(self):
        cid = self.chat_pick.currentData()
        if not cid or not self._active:
            return
        _run(lambda: self.client.sydney_add_chat(self._active, cid),
             lambda r: self._load_detail(),
             lambda e: QMessageBox.warning(self, "Link chat", str(e)))

    def _analyses_tab(self, pid, docs):
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(8)
        self.analyses_list = QVBoxLayout(); self.analyses_list.setSpacing(4)
        v.addLayout(self.analyses_list)
        v.addStretch(1)
        names = {d.get("document_id"): (d.get("title") or d.get("filename"))
                 for d in docs}
        _run(lambda: self.client.sydney_summaries(pid),
             lambda rows: self._fill_analyses(rows or [], names),
             lambda e: QMessageBox.warning(self, "Analyses", str(e)))
        return w

    def _fill_analyses(self, rows, names):
        while self.analyses_list.count():
            it = self.analyses_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not rows:
            p = QLabel("No analyses yet — summarise or run Treaty analysis on a document.")
            p.setStyleSheet("color: palette(mid);"); p.setWordWrap(True)
            self.analyses_list.addWidget(p)
            return
        for a in rows:
            kind = "Treaty analysis" if a.get("kind") == "treaty_analysis" \
                else f"Summary · {a.get('style','')}"
            doc = names.get(a.get("document_id"), "Document")
            b = QPushButton(f"{kind} — {doc}   ({_fmt_date(a.get('created_at', 0))})")
            b.setStyleSheet("QPushButton { text-align:left; padding:8px 10px;"
                            " border:1px solid palette(mid); border-radius:8px; }")
            content = a.get("content") or a.get("answer") or "No content saved."
            b.clicked.connect(lambda _=False, t=content: QMessageBox.information(
                self, "Analysis", t[:6000]))
            self.analyses_list.addWidget(b)

    def _ask_tab(self, pid, docs):
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(8)
        qf, qv = _card("Ask this project")
        self.ask_q = QPlainTextEdit(); self.ask_q.setPlaceholderText(
            "Ask a question across this project's documents…")
        self.ask_q.setFixedHeight(80)
        qv.addWidget(self.ask_q)
        row = QHBoxLayout()
        self.ask_doc_pick = QComboBox()
        self.ask_doc_pick.addItem("All documents", "")
        for d in docs:
            self.ask_doc_pick.addItem(d.get("title") or d.get("filename") or "?",
                                      d.get("document_id"))
        row.addWidget(QLabel("Limit to:")); row.addWidget(self.ask_doc_pick, 1)
        qv.addLayout(row)
        go = QPushButton("Ask"); go.setDefault(True); go.clicked.connect(self._ask)
        qv.addWidget(go, 0, Qt.AlignmentFlag.AlignLeft)
        v.addWidget(qf)
        self.ask_out = QTextBrowser(); self.ask_out.setOpenExternalLinks(False)
        v.addWidget(self.ask_out, 1)
        return w

    def _ask(self):
        q = self.ask_q.toPlainText().strip()
        if not q or not self._active:
            return
        did = self.ask_doc_pick.currentData()
        self.ask_out.setHtml("<i>Thinking…</i>")
        _run(lambda: self.client.sydney_ask(self._active, q,
                                            [did] if did else []),
             self._show_ask_answer,
             lambda e: self.ask_out.setHtml(f"<span style='color:#d33'>{e}</span>"))

    def _show_ask_answer(self, r):
        r = r or {}
        answer = r.get("answer") or r.get("content") or "(no answer)"
        parts = [f"<p>{answer}</p>"]
        if r.get("confidence"):
            parts.append(f"<p class='muted'>Confidence: {r['confidence']}</p>")
        for u in r.get("uncertainty") or []:
            parts.append(f"<p>⚠ {u}</p>")
        srcs = r.get("sources") or []
        if srcs:
            chips = " ".join(
                f"[{s.get('id', i+1)}] {s.get('document_name') or s.get('document_id','doc')}"
                + (f" · p.{s['page']}" if s.get("page") else "")
                for i, s in enumerate(srcs[:12]))
            parts.append(f"<p><b>Sources:</b> {chips}</p>")
        for c in r.get("conflicts") or []:
            parts.append(f"<p style='color:#d9a13b'>⚠ Conflict: {c.get('detail') or c}</p>")
        self.ask_out.setHtml("".join(parts))

    # -- canvas / activity / intel tabs -----------------------------------------
    _CANVAS_TYPES = ["question", "claim", "evidence", "note", "task", "deliverable"]
    _ITEM_STATUSES = ["", "todo", "in-progress", "done", "blocked"]

    def _canvas_tab(self, pid, docs):
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(8)
        self._canvas_docs = docs or []
        bar = QHBoxLayout(); bar.setSpacing(6)
        self.canvas_type = QComboBox(); self.canvas_type.addItems(self._CANVAS_TYPES)
        self.canvas_text = QLineEdit()
        self.canvas_text.setPlaceholderText("New canvas item…")
        add = QPushButton("Add"); add.clicked.connect(lambda: self._canvas_add(pid))
        ref = QPushButton("Refresh"); ref.clicked.connect(lambda: self._canvas_load(pid))
        filt = QComboBox(); filt.addItem("all types", "all")
        for t in self._CANVAS_TYPES:
            filt.addItem(t, t)
        filt.currentIndexChanged.connect(lambda _i: self._canvas_fill())
        bar.addWidget(self.canvas_type); bar.addWidget(self.canvas_text, 1)
        bar.addWidget(add); bar.addWidget(ref); bar.addWidget(QLabel("Filter:"))
        bar.addWidget(filt)
        v.addLayout(bar)
        self.canvas_table = _table(["Type", "Status", "Item", ""])
        v.addWidget(self.canvas_table, 1)
        self._canvas_items = []
        self._canvas_filter = filt
        self._canvas_pid = pid
        _run(lambda: self.client.sydney_canvas(pid),
             lambda r: self._canvas_fill(r),
             lambda e: QMessageBox.warning(self, "Canvas",
                                           f"{e}\n(Canvas requires the sydney_canvas_v1 flag.)"))
        return w

    def _canvas_fill(self, doc=None):
        if doc is not None:
            self._canvas_doc = doc or {}
        items = (getattr(self, "_canvas_doc", None) or {}).get("items") or []
        filt = getattr(self, "_canvas_filter", None)
        want = filt.currentData() if filt is not None else "all"
        self._canvas_items = [i for i in items if want == "all" or i.get("type") == want]
        t = self.canvas_table
        t.setRowCount(0)
        for it in self._canvas_items:
            row = t.rowCount(); t.insertRow(row)
            ev = it.get("evidence") or []
            cm = it.get("comments") or []
            meta = []
            if ev:
                meta.append(f"{len(ev)} evidence")
            if cm:
                meta.append(f"{len(cm)} comment{'s' if len(cm) != 1 else ''}")
            if it.get("refs"):
                meta.append(f"refs: {', '.join(map(str, it['refs'][:4]))}")
            t.setItem(row, 0, QTableWidgetItem(str(it.get("type") or "?")))
            t.setItem(row, 1, QTableWidgetItem(str(it.get("status") or "—")))
            txt = str(it.get("text") or "")
            t.setItem(row, 2, QTableWidgetItem(txt[:400] + ("…" if len(txt) > 400 else "")))
            cell = QWidget(); cl = QHBoxLayout(cell); cl.setContentsMargins(2, 0, 2, 0)
            b_edit = QPushButton("Edit"); b_edit.setStyleSheet("padding:2px 8px;")
            b_edit.clicked.connect(lambda _=False, i=it: self._canvas_edit(i))
            b_cm = QPushButton("Comments"); b_cm.setStyleSheet("padding:2px 8px;")
            b_cm.clicked.connect(lambda _=False, i=it: self._canvas_comments(i))
            b_del = QPushButton("Delete"); b_del.setStyleSheet("padding:2px 8px; color:#d33;")
            b_del.clicked.connect(lambda _=False, i=it: self._canvas_delete(i))
            cl.addWidget(b_edit); cl.addWidget(b_cm)
            if it.get("type") == "claim":
                b_ev = QPushButton("Evidence"); b_ev.setStyleSheet("padding:2px 8px;")
                b_ev.setToolTip("Link evidence (document / note) to this claim")
                b_ev.clicked.connect(lambda _=False, i=it: self._canvas_evidence(i))
                cl.addWidget(b_ev)
            cl.addWidget(b_del); cl.addStretch(1)
            t.setCellWidget(row, 3, cell)
            t.item(row, 2).setToolTip(txt + ("\n" + " · ".join(meta) if meta else ""))
        t.resizeRowsToContents()

    def _canvas_load(self, pid):
        _run(lambda: self.client.sydney_canvas(pid),
             lambda r: self._canvas_fill(r),
             lambda e: QMessageBox.warning(self, "Canvas", str(e)))

    def _canvas_save(self, items):
        pid = getattr(self, "_canvas_pid", self._active)
        _run(lambda: self.client.sydney_put_canvas(pid, items),
             lambda r: self._canvas_load(pid),
             lambda e: QMessageBox.warning(self, "Canvas", str(e)))

    def _canvas_add(self, pid):
        text = self.canvas_text.text().strip()
        if not text:
            return
        items = list((getattr(self, "_canvas_doc", None) or {}).get("items") or [])
        items.append({"id": f"item_{uuid.uuid4().hex[:12]}",
                      "type": self.canvas_type.currentText(),
                      "text": text, "refs": [], "evidence_ids": [],
                      "status": None})
        self.canvas_text.clear()
        self._canvas_save(items)

    def _canvas_edit(self, item):
        dlg = QDialog(self); dlg.setWindowTitle("Edit canvas item")
        f = QFormLayout(dlg)
        type_box = QComboBox(); type_box.addItems(self._CANVAS_TYPES)
        type_box.setCurrentText(str(item.get("type") or "note"))
        status_box = QComboBox(); status_box.addItems(self._ITEM_STATUSES)
        status_box.setCurrentText(str(item.get("status") or ""))
        text_edit = QPlainTextEdit(str(item.get("text") or ""))
        text_edit.setMinimumHeight(120)
        f.addRow("Type", type_box); f.addRow("Status", status_box)
        f.addRow("Text", text_edit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject)
        f.addRow(bb)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_text = text_edit.toPlainText().strip()
        if not new_text:
            return
        items = list((getattr(self, "_canvas_doc", None) or {}).get("items") or [])
        for it in items:
            if it.get("id") == item.get("id"):
                it["type"] = type_box.currentText()
                it["status"] = status_box.currentText() or None
                it["text"] = new_text
        self._canvas_save(items)

    def _canvas_delete(self, item):
        if QMessageBox.question(self, "Delete item",
                                "Delete this canvas item?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        items = [i for i in (getattr(self, "_canvas_doc", None) or {}).get("items") or []
                 if i.get("id") != item.get("id")]
        self._canvas_save(items)

    def _canvas_comments(self, item):
        pid = getattr(self, "_canvas_pid", self._active)
        iid = item.get("id")
        dlg = QDialog(self); dlg.setWindowTitle(f"Comments — {str(item.get('text') or '')[:60]}")
        v = QVBoxLayout(dlg); v.setSpacing(8)
        lst = QListWidget(); lst.setMinimumHeight(200)
        v.addWidget(lst, 1)
        row = QHBoxLayout()
        inp = QLineEdit(); inp.setPlaceholderText("Add a comment…")
        addb = QPushButton("Add")
        v.addLayout(row); row.addWidget(inp, 1); row.addWidget(addb)

        def fill():
            lst.clear()
            for c in item.get("comments") or []:
                who = c.get("author_name") or c.get("user_id") or "user"
                ts = _fmt_date(c.get("created_at"))
                it = QListWidgetItem(f"{who} · {ts}\n{c.get('text','')}")
                it.setData(Qt.ItemDataRole.UserRole, c.get("id"))
                lst.addItem(it)
            if not lst.count():
                lst.addItem(QListWidgetItem("No comments yet."))

        def refresh():
            _run(lambda: self.client.sydney_canvas(pid),
                 lambda doc: (self._canvas_fill(doc), fill()),
                 lambda e: QMessageBox.warning(dlg, "Comments", str(e)))

        def add():
            t = inp.text().strip()
            if not t:
                return
            _run(lambda: self.client.sydney_canvas_comment(pid, iid, t),
                 lambda r: (inp.clear(), refresh()),
                 lambda e: QMessageBox.warning(dlg, "Comment", str(e)))

        def delete():
            cur = lst.currentItem()
            cid = cur.data(Qt.ItemDataRole.UserRole) if cur else None
            if not cid:
                return
            _run(lambda: self.client.sydney_canvas_delete_comment(pid, iid, cid),
                 lambda r: refresh(),
                 lambda e: QMessageBox.warning(dlg, "Delete", str(e)))

        addb.clicked.connect(add); inp.returnPressed.connect(add)
        db = QPushButton("Delete selected"); db.setStyleSheet("color:#d33;")
        db.clicked.connect(delete); row.addWidget(db)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dlg.reject); v.addWidget(close)
        fill()
        dlg.exec()

    def _canvas_evidence(self, item):
        pid = getattr(self, "_canvas_pid", self._active)
        iid = item.get("id")
        dlg = QDialog(self); dlg.setWindowTitle("Link evidence to claim")
        f = QFormLayout(dlg)
        doc_box = QComboBox()
        doc_box.addItem("(no document — note only)", "")
        for d in getattr(self, "_canvas_docs", []):
            doc_box.addItem(d.get("title") or d.get("filename") or d.get("document_id", "?"),
                            d.get("document_id"))
        note = QLineEdit(); note.setPlaceholderText("Why this supports the claim…")
        f.addRow("Document", doc_box); f.addRow("Note", note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject)
        f.addRow(bb)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        _run(lambda: self.client.sydney_canvas_evidence(
                pid, iid, doc_box.currentData() or "", note.text().strip()),
             lambda r: self._canvas_load(pid),
             lambda e: QMessageBox.warning(self, "Evidence", str(e)))

    # -- activity tab -----------------------------------------------------------
    def _activity_tab(self, pid):
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(8)
        self.activity_table = _table(["When", "Actor", "Action", "Detail"])
        v.addWidget(self.activity_table, 1)
        _run(lambda: self.client.sydney_activity(pid),
             self._fill_activity,
             lambda e: QMessageBox.warning(self, "Activity", str(e)))
        return w

    def _fill_activity(self, r):
        events = (r or {}).get("events") or []
        t = self.activity_table
        t.setRowCount(0)
        for e in events:
            row = t.rowCount(); t.insertRow(row)
            t.setItem(row, 0, QTableWidgetItem(_fmt_date(e.get("ts"))))
            t.setItem(row, 1, QTableWidgetItem(str(e.get("actor") or "—")))
            t.setItem(row, 2, QTableWidgetItem(str(e.get("action") or "—")))
            t.setItem(row, 3, QTableWidgetItem(str(e.get("detail") or "")))
        if not events:
            t.insertRow(0)
            t.setItem(0, 3, QTableWidgetItem("No activity recorded yet."))
        t.resizeRowsToContents()

    # -- intel tab ---------------------------------------------------------------
    def _intel_tab(self, pid, docs):
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(8)
        self._intel_docs = docs or []
        bar = QHBoxLayout()
        for label, fn in (("Compare documents", self._intel_compare),
                          ("Timeline", self._intel_timeline),
                          ("Contradictions", self._intel_contradictions)):
            b = QPushButton(label); b.clicked.connect(fn); bar.addWidget(b)
        bar.addStretch(1)
        v.addLayout(bar)
        self.intel_findings = QListWidget(); self.intel_findings.setMaximumHeight(180)
        v.addWidget(QLabel("<b>Findings</b> (canvas claims + evidence)"))
        v.addWidget(self.intel_findings)
        self.intel_out = QTextBrowser(); self.intel_out.setOpenExternalLinks(False)
        v.addWidget(self.intel_out, 1)
        _run(lambda: self.client.sydney_findings(pid),
             self._fill_findings,
             lambda e: self.intel_out.setHtml(
                 f"<span style='color:#d33'>{e}</span>"))
        return w

    def _fill_findings(self, r):
        r = r or {}
        lst = self.intel_findings
        lst.clear()
        head = (f"claims: {r.get('claim_count', 0)} · stale: {r.get('stale_claims', 0)}"
                f" · unevidenced: {r.get('unevidenced_claims', 0)}"
                f" · contradictions: {r.get('contradiction_count', 0)}")
        lst.addItem(QListWidgetItem(head))
        for c in r.get("claims") or []:
            flags = []
            if c.get("stale"):
                flags.append("stale")
            if c.get("status"):
                flags.append(str(c.get("status")))
            ev = c.get("evidence") or []
            ev_txt = "; ".join(
                f"{e.get('document_id') or '?'}" + (f" ({e.get('note')})" if e.get("note") else "")
                for e in ev[:4])
            txt = f"[{c.get('type') or 'claim'}] {c.get('text','')}"
            if flags:
                txt += f"  ({', '.join(flags)})"
            if ev_txt:
                txt += f"\n    evidence: {ev_txt}"
            it = QListWidgetItem(txt)
            it.setToolTip(txt)
            lst.addItem(it)
        if not (r.get("claims") or []):
            lst.addItem(QListWidgetItem("No claims on the canvas yet."))

    def _intel_doc_ids(self):
        return [d.get("document_id") for d in getattr(self, "_intel_docs", [])
                if d.get("document_id")]

    def _intel_compare(self):
        pid = getattr(self, "_canvas_pid", self._active)
        self.intel_out.setHtml("<i>Comparing documents… (may take a while)</i>")
        _run(lambda: self.client.sydney_compare(pid, self._intel_doc_ids()),
             self._show_compare,
             lambda e: self.intel_out.setHtml(f"<span style='color:#d33'>{e}</span>"))

    def _show_compare(self, r):
        r = r or {}
        parts = []
        for a in r.get("aspects") or []:
            parts.append(f"<p><b>{a.get('name','aspect')}</b>"
                         + (f" — {a.get('verdict')}" if a.get("verdict") else "") + "</p><ul>")
            for doc, txt in (a.get("per_doc") or {}).items():
                parts.append(f"<li><b>{doc}</b>: {txt}</li>")
            parts.append("</ul>")
        if not parts and r.get("raw_analysis"):
            parts.append(f"<pre>{r['raw_analysis'][:6000]}</pre>")
        if r.get("disclaimer"):
            parts.append(f"<p class='muted'>{r['disclaimer']}</p>")
        if not parts:
            parts.append("<p class='muted'>No comparison produced.</p>")
        self.intel_out.setHtml("".join(parts))

    def _intel_timeline(self):
        pid = getattr(self, "_canvas_pid", self._active)
        self.intel_out.setHtml("<i>Extracting timeline…</i>")
        _run(lambda: self.client.sydney_timeline(pid, self._intel_doc_ids()),
             self._show_timeline,
             lambda e: self.intel_out.setHtml(f"<span style='color:#d33'>{e}</span>"))

    def _show_timeline(self, r):
        r = r or {}
        events = r.get("events") or []
        if not events:
            self.intel_out.setHtml("<p class='muted'>No dated events extracted.</p>")
            return
        parts = ["<ul>"]
        for e in events:
            parts.append(f"<li><b>{e.get('date') or e.get('year') or '?'}</b>: "
                         f"{e.get('text','')}"
                         + (f" <span class='muted'>({e.get('document_id')})</span>"
                            if e.get("document_id") else "")
                         + "</li>")
        parts.append("</ul>")
        if r.get("note"):
            parts.append(f"<p class='muted'>{r['note']}</p>")
        self.intel_out.setHtml("".join(parts))

    def _intel_contradictions(self):
        pid = getattr(self, "_canvas_pid", self._active)
        self.intel_out.setHtml("<i>Scanning for contradictions…</i>")
        _run(lambda: self.client.sydney_contradictions(pid, self._intel_doc_ids()),
             self._show_contradictions,
             lambda e: self.intel_out.setHtml(f"<span style='color:#d33'>{e}</span>"))

    def _show_contradictions(self, r):
        r = r or {}
        pairs = r.get("pairs") or []
        if not pairs:
            self.intel_out.setHtml("<p class='muted'>No contradictions found.</p>")
            return
        parts = [f"<p><b>{len(pairs)} candidate pair(s)</b></p><ul>"]
        for c in pairs:
            parts.append(
                f"<li><b>{c.get('doc_a','?')}</b> vs <b>{c.get('doc_b','?')}</b>"
                + (f" <span class='muted'>[{c.get('severity')}]</span>" if c.get("severity") else "")
                + (f"<br><i>{c.get('reason')}</i>" if c.get("reason") else "")
                + (f"<br>A: {c.get('text_a')}" if c.get("text_a") else "")
                + (f"<br>B: {c.get('text_b')}" if c.get("text_b") else "")
                + "</li>")
        parts.append("</ul>")
        if r.get("note"):
            parts.append(f"<p class='muted'>{r['note']}</p>")
        self.intel_out.setHtml("".join(parts))
        _run(lambda: self.client.sydney_findings(pid), self._fill_findings, lambda e: None)

    # -- project actions ---------------------------------------------------------
    def _new_project(self):
        name, ok = QInputDialog.getText(self, "New project", "Title:")
        if not (ok and name.strip()):
            return
        desc, _ = QInputDialog.getMultiLineText(self, "New project", "Description (optional):")
        _run(lambda: self.client.sydney_create_project(name.strip(), (desc or "").strip()),
             lambda p: (setattr(self, "_active", (p or {}).get("project_id")),
                        self.refresh(),
                        self._load_detail() if self._active else None),
             lambda e: QMessageBox.warning(self, "Project", str(e)))

    def _toggle_archived(self, checked=False):
        self._show_archived = self.sender().isChecked() if self.sender() else checked
        self.refresh()

    def _archive(self, archived):
        _run(lambda: self.client.sydney_archive_project(self._active, archived),
             lambda r: (self.refresh(), self._load_detail()),
             lambda e: QMessageBox.warning(self, "Project", str(e)))

    def _export(self):
        try:
            r = self.client.sydney_export_project(self._active) or {}
            url = r.get("url") or ""
            name = r.get("name") or "project.zip"
            if not url:
                raise PlatformError("Export endpoint returned no download URL.")
            dest = Path.home() / "Downloads" / name
            import urllib.request
            with urllib.request.urlopen(self.client.base + url, timeout=120) as resp, \
                    open(dest, "wb") as fh:
                fh.write(resp.read())
            QMessageBox.information(self, "Export", f"Saved to {dest}")
        except Exception as e:
            QMessageBox.warning(self, "Export", str(e))

    def _delete(self):
        title = (self._detail or {}).get("title", "this project")
        if QMessageBox.question(self, "Delete project",
                                f'Delete "{title}"? Its chats and documents are not deleted.',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        _run(lambda: self.client.sydney_delete_project(self._active),
             lambda r: (setattr(self, "_active", None), self.refresh()),
             lambda e: QMessageBox.warning(self, "Delete", str(e)))

    def _clear_detail(self):
        while self.dlay.count() > 1:
            it = self.dlay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()


# ---------------------------------------------------------------- organizations
class PlatformOrgsPage(QWidget):
    """Sydney organizations — membership registry + org-shared projects
    (sydney_orgs_v1). Org list on the left; detail (rename/delete, members,
    shared projects, new shared project) on the right."""

    def __init__(self, client: PlatformClient):
        super().__init__()
        self.client = client
        self._orgs: list = []
        self._active: str | None = None
        self._org: dict | None = None
        self._org_projects: list = []

        root = QVBoxLayout(self); root.setContentsMargins(20, 16, 20, 16); root.setSpacing(12)
        root.addLayout(_page_head(
            "Organizations",
            "Shared workspaces — members, roles and org-shared projects "
            "(same organizations as the web app).",
            [self._mk_btn("New organization", self._new_org, primary=True),
             self._mk_btn("Refresh", self.refresh)]))

        body = QHBoxLayout(); body.setSpacing(14)
        left = QVBoxLayout(); left.setSpacing(6)
        self.org_box = QVBoxLayout(); self.org_box.setSpacing(6)
        left.addLayout(self.org_box); left.addStretch(1)
        lw = QWidget(); lw.setLayout(left); lw.setFixedWidth(260)
        body.addWidget(lw)

        self.detail = QWidget(); self.dlay = QVBoxLayout(self.detail)
        self.dlay.setContentsMargins(0, 0, 0, 0); self.dlay.setSpacing(12)
        self.dlay.addStretch(1)
        body.addWidget(self.detail, 1)
        root.addLayout(body, 1)
        self.refresh()

    def _mk_btn(self, text, fn, primary=False):
        b = QPushButton(text)
        if primary:
            b.setDefault(True)
        b.clicked.connect(fn)
        return b

    def refresh(self):
        _run(lambda: self.client.sydney_orgs(), self._fill_orgs,
             lambda e: QMessageBox.warning(self, "Organizations", str(e)))

    def _fill_orgs(self, orgs):
        self._orgs = orgs or []
        while self.org_box.count():
            it = self.org_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for o in self._orgs:
            oid = o.get("org_id")
            b = QPushButton()
            b.setCheckable(True)
            b.setChecked(oid == self._active)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setText(f"{o.get('name','?')}\nyour role: {o.get('my_role') or o.get('role') or '?'}")
            b.setStyleSheet(
                "QPushButton { text-align:left; padding:10px 12px; border-radius:10px;"
                " border:1px solid palette(mid); }"
                "QPushButton:checked { background: palette(highlight);"
                " color: palette(highlighted-text); border-color: palette(highlight); }")
            b.clicked.connect(lambda _=False, i=oid: self._select(i))
            self.org_box.addWidget(b)
        if not self._orgs:
            lbl = QLabel("No organizations yet — create one to share projects with teammates.")
            lbl.setStyleSheet("color: palette(mid);"); lbl.setWordWrap(True)
            self.org_box.addWidget(lbl)
        elif self._active:
            self._load_org()
        else:
            self._active = self._orgs[0].get("org_id")
            self._fill_orgs(self._orgs)

    def _select(self, oid):
        self._active = oid
        self._fill_orgs(self._orgs)

    def _load_org(self):
        oid = self._active
        _run(lambda: self.client.sydney_org(oid), self._show_org,
             lambda e: QMessageBox.warning(self, "Organization", str(e)))
        _run(lambda: self.client.sydney_org_projects(oid), self._fill_org_projects,
             lambda e: self._fill_org_projects([]))

    def _show_org(self, org):
        self._org = org or {}
        while self.dlay.count() > 1:
            it = self.dlay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        oid = self._active
        role = org.get("my_role") or ""
        can_manage = role in ("owner", "admin")

        head, hv = _card()
        h = QLabel(f"<b style='font-size:17px'>{org.get('name','')}</b>")
        h.setTextFormat(Qt.TextFormat.RichText)
        hv.addWidget(h)
        hv.addWidget(QLabel(f"Your role: {role or '?'} · created {_fmt_date(org.get('created_at'))}"))
        row = QHBoxLayout()
        if can_manage:
            row.addWidget(self._mk_btn("Rename", lambda: self._rename_org()))
            row.addWidget(self._mk_btn("Delete organization", lambda: self._delete_org()))
        row.addStretch(1)
        hv.addLayout(row)
        self.dlay.insertWidget(0, head)

        # members
        card, mv = _card("Members")
        mt = _table(["User", "Role", "Added"])
        members = org.get("members") or []
        mt.setRowCount(len(members))
        for r, m in enumerate(members):
            who = m.get("username") or m.get("user_id") or "?"
            uid = m.get("user_id") or ""
            mt.setItem(r, 0, QTableWidgetItem(f"{who}  ({uid})" if m.get("username") else uid))
            mt.setItem(r, 1, QTableWidgetItem(str(m.get("role") or "?")))
            mt.setItem(r, 2, QTableWidgetItem(_fmt_date(m.get("added_at"))))
            mt.item(r, 0).setData(Qt.ItemDataRole.UserRole, uid)
        mv.addWidget(mt)
        if can_manage:
            ar = QHBoxLayout()
            uid_edit = QLineEdit(); uid_edit.setPlaceholderText("user id to add")
            uid_edit.setMaximumWidth(220)
            role_box = QComboBox(); role_box.addItems(["member", "admin"])
            add_b = QPushButton("Add member")
            ar.addWidget(uid_edit); ar.addWidget(role_box); ar.addWidget(add_b); ar.addStretch(1)
            mv.addLayout(ar)

            def _add_member():
                uid = uid_edit.text().strip()
                if not uid:
                    return
                _run(lambda: self.client.sydney_add_org_member(oid, uid, role_box.currentText()),
                     lambda r: (self._load_org(), self.refresh()),
                     lambda e: QMessageBox.warning(self, "Add member", str(e)))
            add_b.clicked.connect(_add_member)

            rm_b = QPushButton("Remove selected member")
            mv.addWidget(rm_b)

            def _remove_member():
                row = mt.currentRow()
                if row < 0:
                    return
                uid = mt.item(row, 0).data(Qt.ItemDataRole.UserRole) or ""
                if not uid:
                    return
                _run(lambda: self.client.sydney_remove_org_member(oid, uid),
                     lambda r: (self._load_org(), self.refresh()),
                     lambda e: QMessageBox.warning(self, "Remove member", str(e)))
            rm_b.clicked.connect(_remove_member)
        self.dlay.addWidget(card)

        # shared projects
        pc, pv = _card("Shared projects")
        self._proj_tbl = _table(["Title", "Docs", "Chats", "Updated"])
        pv.addWidget(self._proj_tbl)
        pv.addLayout(self._shared_project_form(oid))
        self.dlay.addWidget(pc)
        self._fill_org_projects(self._org_projects)

    def _shared_project_form(self, oid):
        f = QFormLayout()
        title = QLineEdit(); title.setPlaceholderText("Project title")
        desc = QLineEdit(); desc.setPlaceholderText("Description (optional)")
        f.addRow("Title", title); f.addRow("About", desc)
        b = QPushButton("New shared project"); b.setObjectName("primary")

        def _create():
            t = title.text().strip()
            if not t:
                return
            _run(lambda: self.client.sydney_create_project(
                    t, desc.text().strip(), org_id=oid, visibility="org"),
                 lambda p: (title.clear(), desc.clear(),
                            self._load_org(), self._load_projects_cb()),
                 lambda e: QMessageBox.warning(self, "Shared project", str(e)))
        b.clicked.connect(_create)
        row = QHBoxLayout(); row.addWidget(b); row.addStretch(1)
        wrap = QWidget(); wrap.setLayout(f)
        out = QVBoxLayout(); out.addWidget(wrap); out.addLayout(row)
        return out

    def _load_projects_cb(self):
        """Refresh the parent projects page list if reachable (best effort)."""
        try:
            par = self.parent()
            while par is not None and not hasattr(par, "refresh"):
                par = par.parent()
            if par is not None:
                par.refresh()
        except Exception:
            pass

    def _fill_org_projects(self, projects):
        self._org_projects = projects or []
        t = getattr(self, "_proj_tbl", None)
        if t is None:
            return
        t.setRowCount(len(self._org_projects))
        for r, p in enumerate(self._org_projects):
            t.setItem(r, 0, QTableWidgetItem(str(p.get("title") or "?")))
            t.setItem(r, 1, QTableWidgetItem(str(p.get("document_count", 0))))
            t.setItem(r, 2, QTableWidgetItem(str(p.get("chat_count", 0))))
            t.setItem(r, 3, QTableWidgetItem(_fmt_date(p.get("updated_at") or p.get("created_at"))))

    def _rename_org(self):
        cur = (self._org or {}).get("name", "")
        name, ok = QInputDialog.getText(self, "Rename organization", "Name:", text=cur)
        if not (ok and name.strip()):
            return
        _run(lambda: self.client.sydney_rename_org(self._active, name.strip()),
             lambda r: (self._load_org(), self.refresh()),
             lambda e: QMessageBox.warning(self, "Rename", str(e)))

    def _delete_org(self):
        name = (self._org or {}).get("name", "this organization")
        if QMessageBox.question(self, "Delete organization",
                                f'Delete "{name}"? Shared projects stay with their owners.',
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        _run(lambda: self.client.sydney_delete_org(self._active),
             lambda r: (setattr(self, "_active", None),
                        setattr(self, "_org", None),
                        self.refresh()),
             lambda e: QMessageBox.warning(self, "Delete", str(e)))

    def _new_org(self):
        name, ok = QInputDialog.getText(self, "New organization", "Name:")
        if not (ok and name.strip()):
            return
        _run(lambda: self.client.sydney_create_org(name.strip()),
             lambda o: (setattr(self, "_active", (o or {}).get("org_id")),
                        self.refresh()),
             lambda e: QMessageBox.warning(self, "Organization", str(e)))


# ---------------------------------------------------------------- notifications
class NotificationBell(QPushButton):
    """Header bell — polls unread count every 60s; click opens the list."""

    def __init__(self, client: PlatformClient, parent=None):
        super().__init__("🔔", parent)
        self.client = client
        self.setObjectName("headerButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Notifications")
        self.setFixedWidth(40)
        self._unread = 0
        self.clicked.connect(self._open)
        self._timer = QTimer(self)
        self._timer.setInterval(60_000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        QTimer.singleShot(1500, self.refresh)

    def refresh(self):
        _run(lambda: self.client.sydney_notifications(unread_only=False, limit=1),
             self._fill,
             lambda e: None)   # flag off / backend down — stay silent

    def _fill(self, res):
        try:
            self._unread = int((res or {}).get("unread_count") or 0)
        except (TypeError, ValueError):
            self._unread = 0
        self.setText(f"🔔 {self._unread}" if self._unread else "🔔")

    def _open(self):
        NotificationsDialog(self.client, self).exec()
        self.refresh()


class NotificationsDialog(QDialog):
    """In-app notification list — mark one / all read."""

    def __init__(self, client: PlatformClient, parent=None):
        super().__init__(parent)
        self.client = client
        self.setWindowTitle("Notifications")
        self.resize(560, 420)
        v = QVBoxLayout(self); v.setSpacing(8)
        bar = QHBoxLayout()
        self._unread_only = QCheckBox("Unread only")
        bar.addWidget(self._unread_only); bar.addStretch(1)
        read_all = QPushButton("Mark all read")
        bar.addWidget(read_all)
        v.addLayout(bar)
        self.listw = QListWidget()
        v.addWidget(self.listw, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

        def _reload():
            _run(lambda: self.client.sydney_notifications(
                    unread_only=self._unread_only.isChecked(), limit=100),
                 self._fill, lambda e: QMessageBox.warning(self, "Notifications", str(e)))

        self._unread_only.toggled.connect(lambda _c: _reload())
        read_all.clicked.connect(self._mark_all)
        self.listw.itemDoubleClicked.connect(lambda _i: self._mark_one())
        _reload()

    def _fill(self, res):
        notes = (res or {}).get("notifications") or []
        self.listw.clear()
        for n in notes:
            unread = not n.get("read_at")
            title = n.get("title") or "(untitled)"
            when = _fmt_date(n.get("created_at"))
            body = (n.get("body") or "")[:90]
            text = f"{'● ' if unread else ''}{title}  —  {when}"
            if body:
                text += f"\n{body}"
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, n.get("id"))
            if not unread:
                from PySide6.QtGui import QColor
                it.setForeground(QColor("gray"))
            self.listw.addItem(it)
        if not notes:
            self.listw.addItem(QListWidgetItem("No notifications."))

    def _selected_id(self):
        it = self.listw.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _mark_one(self):
        nid = self._selected_id()
        if not nid:
            return
        _run(lambda: self.client.sydney_notification_read(nid),
             lambda r: self._reload_list(),
             lambda e: QMessageBox.warning(self, "Notification", str(e)))

    def _reload_list(self):
        _run(lambda: self.client.sydney_notifications(
                unread_only=self._unread_only.isChecked(), limit=100),
             self._fill, lambda e: None)

    def _mark_all(self):
        _run(lambda: self.client.sydney_notifications_read_all(),
             lambda r: self._reload_list(),
             lambda e: QMessageBox.warning(self, "Notifications", str(e)))


# ---------------------------------------------------------------- models
BACKENDS = {
    "ollama": ("Ollama", "Local or LAN Ollama server. Recommended for Mac, Windows and Linux.",
               ["base_url", "model", "embedding_model", "context_length"],
               {"base_url": "http://127.0.0.1:11434", "model": "llama3.1:8b",
                "embedding_model": "nomic-embed-text"}),
    "openai": ("OpenAI-compatible", "Any /v1 server: vLLM, LM Studio, llama.cpp server, or a hosted API.",
               ["base_url", "model", "api_key", "embedding_model", "context_length"],
               {"base_url": "http://127.0.0.1:1234/v1", "model": ""}),
    "llamacpp": ("llama.cpp (GGUF)", "Loads a GGUF file in-process. Needs the llama-cpp-python extra.",
                 ["path", "context_length"], {"path": ""}),
    "transformers": ("Transformers", "Hugging Face model directory. Needs torch and transformers.",
                     ["path", "context_length"], {"path": ""}),
    "rama": ("Rama SLM", "Your legacy Rama checkpoint (requires the rama_slm package).",
             ["path"], {"path": ""}),
    "daemon": ("Rama Daemon", "Shared runtime daemon — one model serving the platform, RCS, CLI and monitor.",
               [], {}),
    "echo": ("Echo (test)", "Deterministic development backend. No model required.", [], {}),
}
FIELD_LABELS = {"base_url": "Server URL", "model": "Model name", "embedding_model": "Embedding model",
                "context_length": "Context length", "api_key": "API key", "path": "Model path"}


class PlatformModelsPage(QWidget):
    """Webapp Models: KPIs, daemon card, backend connect form, health, profiles."""

    def __init__(self, client: PlatformClient):
        super().__init__()
        self.client = client
        self._backend = "ollama"
        self._config = dict(BACKENDS["ollama"][3])
        self._profiles = []
        self._status = {}

        root = QVBoxLayout(self); root.setContentsMargins(20, 16, 20, 16); root.setSpacing(12)
        root.addLayout(_page_head("Models",
            "Choose the language model this server uses for every user and API client."))

        self.kpi_host = QWidget(); self.kpi_lay = QHBoxLayout(self.kpi_host)
        self.kpi_lay.setContentsMargins(0, 0, 0, 0); self.kpi_lay.setSpacing(10)
        root.addWidget(self.kpi_host)

        # daemon card
        dc, dv = _card()
        drow = QHBoxLayout()
        self.daemon_lbl = QLabel("<b>Rama Daemon</b><br>"
            "<span style='color:palette(mid)'>Connect to use the shared runtime daemon's loaded model.</span>")
        self.daemon_lbl.setTextFormat(Qt.TextFormat.RichText)
        drow.addWidget(self.daemon_lbl, 1)
        self.daemon_btn = QPushButton("Connect to Rama"); self.daemon_btn.setDefault(True)
        self.daemon_btn.clicked.connect(self._daemon_toggle)
        drow.addWidget(self.daemon_btn)
        dv.addLayout(drow)
        root.addWidget(dc)

        body = QHBoxLayout(); body.setSpacing(14); body.setAlignment(Qt.AlignmentFlag.AlignTop)
        # connect-a-model card
        form_card, fv = _card("Connect a model")
        self.tabs = QListWidget(); self.tabs.setMaximumHeight(190)
        self.tabs.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        for k, (label, _d, _f, _df) in BACKENDS.items():
            QListWidgetItem(f"{label}", self.tabs)
        self.tabs.itemClicked.connect(self._backend_pick)
        self.tabs.item(0).setSelected(True)
        fv.addWidget(self.tabs)
        self.spec_lbl = QLabel(); self.spec_lbl.setWordWrap(True)
        self.spec_lbl.setStyleSheet("color: palette(mid);"); fv.addWidget(self.spec_lbl)
        self.fields_host = QWidget(); self.fields_lay = QFormLayout(self.fields_host)
        self.fields_lay.setContentsMargins(0, 0, 0, 0)
        fv.addWidget(self.fields_host)
        self.save_as = QLineEdit(); self.save_as.setPlaceholderText("e.g. Office Ollama")
        f1 = QFormLayout(); f1.addRow("Save as profile", self.save_as)
        self.make_default = QCheckBox("Load on startup")
        f1.addRow("", self.make_default)
        wrap = QWidget(); wrap.setLayout(f1); fv.addWidget(wrap)
        btns = QHBoxLayout()
        act = QPushButton("Activate"); act.setDefault(True); act.clicked.connect(self._activate)
        self.embed_btn = QPushButton("Use for embeddings"); self.embed_btn.clicked.connect(self._use_embedder)
        self.embed_off = QPushButton("Disable embeddings"); self.embed_off.clicked.connect(
            lambda: _run(lambda: self.client.set_embedder(None), lambda r: self.refresh()))
        btns.addWidget(act); btns.addWidget(self.embed_btn); btns.addWidget(self.embed_off); btns.addStretch(1)
        fv.addLayout(btns)
        form_card.setMinimumWidth(380)
        body.addWidget(form_card)

        # right column: health + profiles
        right = QVBoxLayout(); right.setSpacing(14)
        hc, hv = _card()
        hrow = QHBoxLayout()
        hrow.addWidget(QLabel("<b>Health check</b>")); hrow.addStretch(1)
        tb = QPushButton("Test active model"); tb.clicked.connect(self._test)
        hrow.addWidget(tb); hv.addLayout(hrow)
        self.test_lbl = QLabel("Checks that the active backend responds.")
        self.test_lbl.setStyleSheet("color: palette(mid);"); self.test_lbl.setWordWrap(True)
        hv.addWidget(self.test_lbl)
        right.addWidget(hc)

        pc, pv = _card("Saved profiles")
        self.prof_list = QVBoxLayout(); self.prof_list.setSpacing(6)
        pv.addLayout(self.prof_list)
        pv.addStretch(1)
        right.addWidget(pc)
        rw = QWidget(); rw.setLayout(right); rw.setMinimumWidth(320)
        body.addWidget(rw, 1)
        root.addLayout(body, 1)
        self._backend_pick(self.tabs.item(0))
        self._poll = self.startTimer(5000)
        self.refresh()

    def timerEvent(self, e):
        if e.timerId() == getattr(self, "_poll", -1):
            self.refresh()

    # -- data ---------------------------------------------------------------
    def refresh(self):
        _run(lambda: (self.client.model_status(), self.client.model_profiles()),
             self._fill, lambda e: _err(self.test_lbl, e))

    def _fill(self, res):
        st, profiles = res
        self._status = st or {}
        self._profiles = profiles or []
        backend = st.get("backend", "?")
        blabel = BACKENDS.get(backend, (backend,))[0]
        model = st.get("model") or "—"
        loaded_at = _fmt_date(st.get("loaded_at")) if st.get("loaded_at") else ""
        q = st.get("queue") or {}
        emb = "On" if st.get("embeddings") else "Keyword only"
        emb_sub = st.get("embedding_model") or ("Embedder active" if st.get("embeddings") else "Add an embedding model")
        # rebuild KPI row
        while self.kpi_lay.count():
            it = self.kpi_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for w in _kpi_row_widgets([
                ("Active backend", blabel, st.get("base_url") or st.get("note") or ""),
                ("Model", model, loaded_at),
                ("Generation queue", f"{q.get('active',0)}/{q.get('concurrency','?')}",
                 f"{q.get('waiting',0)} waiting"),
                ("Semantic search", emb, emb_sub)]):
            self.kpi_lay.addWidget(w)
        self.kpi_lay.addStretch(1)
        if st.get("last_error"):
            self.test_lbl.setText(f"⚠ {st.get('last_error')}")
            self.test_lbl.setStyleSheet("color:#d33")
        conn = backend == "daemon"
        self.daemon_lbl.setText(
            "<b>Rama Daemon</b><br><span style='color:palette(mid)'>"
            + ("Connected — generation runs on the shared runtime daemon."
               if conn else
               "Connect to use the shared runtime daemon's loaded model. Disconnect returns to an empty engine slot.")
            + "</span>")
        self.daemon_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.daemon_btn.setText("Disconnect" if conn else "Connect to Rama")
        self.embed_off.setVisible(bool(st.get("embeddings")))
        # profiles
        while self.prof_list.count():
            it = self.prof_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not self._profiles:
            p = QLabel("Save a configuration to switch models in one click.")
            p.setStyleSheet("color: palette(mid);"); self.prof_list.addWidget(p)
        for pr in self._profiles:
            row = QHBoxLayout()
            name = QLabel(f"<b>{pr.get('name','?')}</b>"
                          + (" <span style='color:palette(highlight)'>Startup</span>"
                             if pr.get("is_default") else ""))
            name.setTextFormat(Qt.TextFormat.RichText)
            cfg = pr.get("config", {})
            sub = QLabel(f"{BACKENDS.get(pr.get('backend'),(pr.get('backend'),))[0]} · "
                         f"{cfg.get('model') or cfg.get('path') or ''}")
            sub.setStyleSheet("color: palette(mid); font-size: 11px;")
            col = QVBoxLayout(); col.addWidget(name); col.addWidget(sub); col.setSpacing(0)
            row.addLayout(col, 1)
            ab = QPushButton("Activate")
            ab.clicked.connect(lambda _=False, i=pr.get("profile_id"): self._activate_profile(i))
            db = QPushButton("✕"); db.setToolTip("Delete profile")
            db.clicked.connect(lambda _=False, i=pr.get("profile_id"): self._del_profile(i))
            row.addWidget(ab); row.addWidget(db)
            w = QWidget(); w.setLayout(row)
            self.prof_list.addWidget(w)

    def _backend_pick(self, item):
        idx = self.tabs.row(item)
        key = list(BACKENDS)[idx] if 0 <= idx < len(BACKENDS) else "ollama"
        self._backend = key
        label, desc, fields, defaults = BACKENDS[key]
        self._config = dict(defaults)
        self.spec_lbl.setText(desc)
        # rebuild fields
        while self.fields_lay.count():
            it = self.fields_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                while it.layout().count():
                    sub = it.layout().takeAt(0)
                    if sub.widget():
                        sub.widget().deleteLater()
        self._field_edits = {}
        for f in fields:
            e = QLineEdit(str(self._config.get(f, "")))
            if f == "api_key":
                e.setEchoMode(QLineEdit.EchoMode.Password)
            if f == "context_length":
                e.setPlaceholderText("e.g. 8192")
            lbl = FIELD_LABELS.get(f, f)
            if f == "base_url":
                lbl += f"  (allowed: {', '.join((getattr(self, '_status', None) or {}).get('allowed_hosts') or ['loopback'])})"
            self.fields_lay.addRow(lbl, e)
            self._field_edits[f] = e

    def _clean_config(self) -> dict:
        out = {}
        for k, e in getattr(self, "_field_edits", {}).items():
            v = e.text().strip()
            if v:
                out[k] = int(v) if k == "context_length" and v.isdigit() else v
        return out

    def _activate(self):
        cfg = self._clean_config()
        _run(lambda: self.client.activate_backend(
                self._backend, cfg,
                save_as=self.save_as.text().strip() or None,
                make_default=self.make_default.isChecked() and bool(self.save_as.text().strip())),
             lambda r: (QMessageBox.information(self, "Models", f"Now serving {r.get('model','?')}"), self.refresh()),
             lambda e: _err(self.test_lbl, e))

    def _daemon_toggle(self):
        conn = (self._status or {}).get("backend") == "daemon"
        fn = self.client.daemon_disconnect if conn else self.client.daemon_connect
        _run(fn, lambda r: self.refresh(), lambda e: _err(self.test_lbl, e))

    def _use_embedder(self):
        _run(lambda: self.client.set_embedder(self._backend, self._clean_config()),
             lambda r: (QMessageBox.information(self, "Embedder", "Embedder updated."), self.refresh()),
             lambda e: _err(self.test_lbl, e))

    def _test(self):
        self.test_lbl.setText("Testing…")
        _run(self.client.model_test,
             lambda r: self.test_lbl.setText(
                 "✓ Model is reachable." + (f" Available: {', '.join(map(str, r.get('models', []))[:12])}"
                                            if r.get("models") else "")
                 if r.get("ok") else f"✗ {r.get('error', 'Unreachable')}"),
             lambda e: _err(self.test_lbl, e))

    def _activate_profile(self, pid):
        _run(lambda: self.client.activate_profile(pid),
             lambda r: (QMessageBox.information(self, "Models", f"Now serving {r.get('model','?')}"), self.refresh()),
             lambda e: _err(self.test_lbl, e))

    def _del_profile(self, pid):
        _run(lambda: self.client.delete_profile(pid), lambda r: self.refresh(),
             lambda e: _err(self.test_lbl, e))


def _kpi_row_widgets(cards):
    out = []
    for label, value, sub in cards:
        f = QFrame(); f.setFrameShape(QFrame.Shape.StyledPanel)
        f.setStyleSheet("QFrame { background: palette(base); border: 1px solid palette(mid);"
                        " border-radius: 10px; }")
        v = QVBoxLayout(f); v.setContentsMargins(12, 10, 12, 10); v.setSpacing(2)
        l = QLabel(label); l.setStyleSheet("color: palette(mid); font-size: 11px;")
        val = QLabel(str(value)); val.setTextFormat(Qt.TextFormat.RichText)
        val.setStyleSheet("font-size: 18px; font-weight: 600;")
        val.setWordWrap(True)
        s = QLabel(str(sub)); s.setStyleSheet("color: palette(mid); font-size: 10px;")
        s.setWordWrap(True)
        v.addWidget(l); v.addWidget(val); v.addWidget(s)
        out.append(f)
    return out


# ---------------------------------------------------------------- evaluation
class EvaluationPage(QWidget):
    """Webapp Evaluation: metrics KPIs, charts→tables, benchmark runner, past runs."""

    def __init__(self, client: PlatformClient):
        super().__init__()
        self.client = client
        self._days = 7
        self._tab = "retrieval"
        self._cids = []
        self._runs = []

        root = QVBoxLayout(self); root.setContentsMargins(20, 16, 20, 16); root.setSpacing(12)
        head = QHBoxLayout()
        head.addLayout(_page_head("Evaluation",
            "Live quality and latency, plus repeatable benchmarks for retrieval and answers."))
        head.addStretch(1)
        self.period = QComboBox()
        for d, label in [(1, "Last 24 hours"), (7, "Last 7 days"),
                         (30, "Last 30 days"), (90, "Last 90 days")]:
            self.period.addItem(label, d)
        self.period.setCurrentIndex(1)
        self.period.currentIndexChanged.connect(lambda i: self._set_days(self.period.itemData(i)))
        head.addWidget(self.period)
        root.addLayout(head)

        self.kpi_host = QWidget(); self.kpi_lay = QHBoxLayout(self.kpi_host)
        self.kpi_lay.setContentsMargins(0, 0, 0, 0); self.kpi_lay.setSpacing(10)
        root.addWidget(self.kpi_host)

        charts = QHBoxLayout(); charts.setSpacing(14)
        rc, rv = _card("Requests per day")
        self.daily_table = _table(["Day", "Requests", "Avg latency", "Grounded", "Errors"])
        rv.addWidget(self.daily_table, 1)
        charts.addWidget(rc, 1)
        mc, mv = _card("By model / mode")
        self.by_table = _table(["Model / mode", "Requests", "Avg latency"])
        mv.addWidget(self.by_table, 1)
        charts.addWidget(mc, 1)
        root.addLayout(charts, 1)

        kn, kv = _card("Knowledge")
        self.kn_table = _table(["Metric", "Value"])
        kv.addWidget(self.kn_table)
        root.addWidget(kn)

        bench = QHBoxLayout(); bench.setSpacing(14); bench.setAlignment(Qt.AlignmentFlag.AlignTop)
        bc, bv = _card("Run a benchmark")
        self.bench_tabs = QTabWidget()
        for t in ("Retrieval", "Answers"):
            self.bench_tabs.addTab(self._bench_form(t.lower()), t)
        bv.addWidget(self.bench_tabs)
        bench.addWidget(bc, 1)

        pc, pv = _card("Past runs")
        self.runs_table = _table(["Run", "Headline", "When"])
        self.runs_table.cellDoubleClicked.connect(self._open_run)
        pv.addWidget(self.runs_table, 1)
        bench.addWidget(pc, 1)
        root.addLayout(bench, 1)
        self.refresh()

    def _bench_form(self, kind):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(4, 4, 4, 4); v.setSpacing(8)
        hint = QLabel(
            "Measures precision@k, recall, MRR and nDCG. Leave cases empty to sample Q&A records."
            if kind == "retrieval" else
            "Runs each question through the full pipeline and scores citations, contract compliance, grounding, latency and token F1.")
        hint.setWordWrap(True); hint.setStyleSheet("color: palette(mid);")
        v.addWidget(hint)
        v.addWidget(QLabel("<b>Collections</b>"))
        self._col_checks = {}
        self._col_host = QWidget(); self._col_lay = QVBoxLayout(self._col_host)
        self._col_lay.setContentsMargins(0, 0, 0, 0); self._col_lay.setSpacing(2)
        v.addWidget(self._col_host)
        _run(self.client.collections, lambda cs: self._fill_col_checks(cs or []))
        row = QHBoxLayout()
        if kind == "retrieval":
            self.k_spin = QSpinBox(); self.k_spin.setRange(1, 50); self.k_spin.setValue(5)
            self.mode_combo = QComboBox(); self.mode_combo.addItems(["fast", "standard", "deep"])
            self.mode_combo.setCurrentText("standard")
            self.auto_spin = QSpinBox(); self.auto_spin.setRange(1, 500); self.auto_spin.setValue(30)
            for lbl, wgt in [("k", self.k_spin), ("Mode", self.mode_combo), ("Auto cases", self.auto_spin)]:
                hb = QHBoxLayout(); hb.addWidget(QLabel(lbl)); hb.addWidget(wgt, 1)
                row.addLayout(hb)
        v.addLayout(row)
        v.addWidget(QLabel("Cases (optional)"))
        v.addWidget(QLabel('One question per line, optionally followed by a tab and the expected answer. Or paste JSON.'))
        cases = QPlainTextEdit(); cases.setPlaceholderText('{"question": "...", "expected_answer": "..."}')
        cases.setMaximumHeight(120); cases.setStyleSheet("font-family: monospace;")
        setattr(self, f"cases_{kind}", cases)
        v.addWidget(cases, 1)
        run_btn = QPushButton("Run evaluation"); run_btn.setDefault(True)
        run_btn.clicked.connect(lambda _=False, k=kind: self._run_eval(k))
        v.addWidget(run_btn, 0, Qt.AlignmentFlag.AlignRight)
        return w

    def _fill_col_checks(self, cols):
        while self._col_lay.count():
            it = self._col_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for c in cols:
            cb = QCheckBox(f"{c.get('name','?')}  ({c.get('chunks',0)})")
            cb.setChecked(True)
            self._col_checks[c.get("collection_id")] = cb
            self._col_lay.addWidget(cb)

    def _set_days(self, d):
        self._days = d
        self.refresh()

    def refresh(self):
        _run(lambda: (self.client.eval_metrics_days(self._days), self.client.eval_runs()),
             self._fill, lambda e: QMessageBox.warning(self, "Evaluation", str(e)))

    def _fill(self, res):
        m, runs = res
        m = m or {}
        req = m.get("requests", {}) or {}
        fb = m.get("feedback", {}) or {}
        kn = m.get("knowledge", {}) or {}
        while self.kpi_lay.count():
            it = self.kpi_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for w in _kpi_row_widgets([
                ("Requests", f"{req.get('n',0):,}", f"{req.get('errors') or 0} errors"),
                ("Latency p50 / p95", _fmt_ms(req.get("p50_latency")),
                 f"p95 {_fmt_ms(req.get('p95_latency'))}"),
                ("Grounded answers", _pct(req.get("grounded_rate")),
                 f"Contract pass {_pct(req.get('contract_rate'))}"),
                ("User feedback", f"{fb.get('positive',0)} / {fb.get('negative',0)}",
                 f"{fb.get('corrections',0)} corrections · {fb.get('trusted',0)} trusted")]):
            self.kpi_lay.addWidget(w)
        self.kpi_lay.addStretch(1)
        # daily table
        self.daily_table.setRowCount(0)
        for d in (req.get("daily") or [])[-14:]:
            r = self.daily_table.rowCount(); self.daily_table.insertRow(r)
            for i, v in enumerate([d.get("day",""), str(d.get("requests",0)),
                                   _fmt_ms(d.get("avg_latency")),
                                   _pct(d.get("grounded_rate")), str(d.get("errors",0))]):
                self.daily_table.setItem(r, i, QTableWidgetItem(str(v)))
        # by model + mode
        self.by_table.setRowCount(0)
        for r_ in (req.get("by_model") or []):
            i = self.by_table.rowCount(); self.by_table.insertRow(i)
            for j, v in enumerate([r_.get("model",""), str(r_.get("requests",0)),
                                   _fmt_ms(r_.get("avg_latency"))]):
                self.by_table.setItem(i, j, QTableWidgetItem(str(v)))
        for r_ in (req.get("by_mode") or []):
            i = self.by_table.rowCount(); self.by_table.insertRow(i)
            for j, v in enumerate([f"mode: {r_.get('mode','')}", str(r_.get("requests",0)),
                                   _fmt_ms(r_.get("avg_latency"))]):
                self.by_table.setItem(i, j, QTableWidgetItem(str(v)))
        # knowledge
        self.kn_table.setRowCount(0)
        for label, v in [("Collections", kn.get("collections")), ("Documents", kn.get("documents")),
                         ("Passages", kn.get("chunks")), ("With embeddings", kn.get("embedded_chunks"))]:
            i = self.kn_table.rowCount(); self.kn_table.insertRow(i)
            self.kn_table.setItem(i, 0, QTableWidgetItem(label))
            self.kn_table.setItem(i, 1, QTableWidgetItem(f"{int(v or 0):,}"))
        # runs
        self._runs = runs or []
        self.runs_table.setRowCount(0)
        for run in self._runs[:100]:
            s = run.get("summary", {}) or {}
            if run.get("kind") == "retrieval":
                headline = f"MRR {_num(s.get('mrr'))} · hit {_pct(s.get('hit'))}"
            else:
                headline = f"contract {_pct(s.get('contract_pass_rate'))} · {_fmt_ms(s.get('avg_latency_ms'))}"
            i = self.runs_table.rowCount(); self.runs_table.insertRow(i)
            for j, v in enumerate([f"{run.get('name','?')}\n{run.get('kind','')} · {s.get('cases','—')} cases",
                                   headline, _fmt_date(run.get("created_at"))]):
                self.runs_table.setItem(i, j, QTableWidgetItem(str(v)))

    def _parse_cases(self, text: str):
        t = text.strip()
        if not t:
            return None
        if t.startswith("["):
            return json.loads(t)
        out = []
        for line in t.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            out.append({"question": parts[0],
                        **({"expected_answer": parts[1]} if len(parts) > 1 else {})})
        return out

    def _run_eval(self, kind):
        cases_text = getattr(self, f"cases_{kind}").toPlainText()
        cids = [cid for cid, cb in self._col_checks.items() if cb.isChecked()]
        try:
            cases = self._parse_cases(cases_text)
        except Exception as e:
            QMessageBox.warning(self, "Cases", f"Could not parse cases: {e}")
            return
        if kind == "retrieval" and not cids:
            QMessageBox.warning(self, "Benchmark", "Select at least one collection.")
            return
        if kind == "answers" and not cases_text.strip():
            QMessageBox.warning(self, "Benchmark", "Paste at least one case.")
            return
        fn = (lambda: self.client.eval_retrieval(cids, cases, self.auto_spin.value(),
                                                 self.k_spin.value(), self.mode_combo.currentText())
              if kind == "retrieval" else
              lambda: self.client.eval_answers(cids, cases or []))
        _run(fn,
             lambda r: (QMessageBox.information(self, "Evaluation", "Evaluation complete."),
                        self._open_run_id(r.get("run_id")), self.refresh()),
             lambda e: QMessageBox.warning(self, "Evaluation", str(e)))

    def _open_run(self, row, _col):
        if 0 <= row < len(self._runs):
            self._open_run_id(self._runs[row].get("run_id"))

    def _open_run_id(self, rid):
        if not rid:
            return
        _run(lambda: self.client.eval_run(rid),
             lambda r: RunDialog(self.client, r, self).exec(),
             lambda e: QMessageBox.warning(self, "Run", str(e)))


def _pct(v):
    return "—" if v is None else f"{float(v) * 100:.0f}%"


def _num(v):
    return "—" if v is None else f"{float(v):.2f}"


class RunDialog(QDialog):
    def __init__(self, client, run, parent=None):
        super().__init__(parent)
        self.setWindowTitle(run.get("name") or "Run")
        self.resize(760, 520)
        v = QVBoxLayout(self)
        summ = run.get("summary", {}) or {}
        nums = [(k, v_) for k, v_ in summ.items() if isinstance(v_, (int, float))][:8]
        if nums:
            grid = QGridLayout()
            for i, (k, v_) in enumerate(nums):
                grid.addWidget(QLabel(k), i // 4, (i % 4) * 2)
                grid.addWidget(QLabel(_fmt_ms(v_) if "ms" in k else _pct(v_) if v_ <= 1 else f"{v_:,.2f}"),
                               i // 4, (i % 4) * 2 + 1)
            v.addLayout(grid)
        cases = (run.get("details") or {}).get("cases") or []
        if cases:
            cols = [c for c in cases[0] if c not in ("top", "answer")]
            t = _table(cols)
            for row in cases:
                r = t.rowCount(); t.insertRow(r)
                for j, c in enumerate(cols):
                    val = row.get(c)
                    t.setItem(r, j, QTableWidgetItem(
                        _fmt_ms(val) if "ms" in c else _pct(val) if isinstance(val, float) and val <= 1
                        else f"{val:,}" if isinstance(val, int) else str(val or "—")))
            v.addWidget(t, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject); bb.accepted.connect(self.accept)
        v.addWidget(bb)


# ---------------------------------------------------------------- admin
class AdminPage(QWidget):
    """Webapp Users & trust: unlock gate + Users/Feedback/Recovery/Audit tabs."""

    def __init__(self, client: PlatformClient):
        super().__init__()
        self.client = client
        self._unlocked = False
        self._admin_ready = False

        root = QVBoxLayout(self); root.setContentsMargins(20, 16, 20, 16); root.setSpacing(12)
        head = QHBoxLayout()
        head.addLayout(_page_head("Users & trust",
            "Accounts, verified corrections, password recovery and the audit trail."))
        head.addStretch(1)
        self.lock_btn = QPushButton("Lock"); self.lock_btn.setVisible(False)
        self.lock_btn.clicked.connect(self._lock)
        head.addWidget(self.lock_btn)
        root.addLayout(head)

        self.host = QWidget(); self.hlay = QVBoxLayout(self.host)
        self.hlay.setContentsMargins(0, 0, 0, 0); self.hlay.setSpacing(10)
        root.addWidget(self.host, 1)
        self._show_unlock()

    def _clear(self):
        while self.hlay.count():
            it = self.hlay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def _show_unlock(self):
        self._unlocked = False; self.lock_btn.setVisible(False)
        self._clear()
        wrap = QWidget(); cw = QVBoxLayout(wrap)
        cw.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        card, v = _card()
        card.setMaximumWidth(520)
        cw.addWidget(card)
        self.hlay.addWidget(wrap)
        self._unlock_card = v
        _run(self.client.admin_keys_status, self._unlock_ready,
             lambda e: v.addWidget(QLabel(f"⚠ {e}")))

    def _unlock_ready(self, st):
        try:
            import shiboken6
            if not shiboken6.isValid(self._unlock_card):
                return
        except Exception:
            pass
        v = self._unlock_card
        configured = st.get("configured")
        can_boot = st.get("can_bootstrap")
        title = QLabel("<b>Set up administrator keys</b>" if not configured
                       else "<b>Unlock administration</b>")
        title.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(title)
        sub = QLabel(
            "User management, feedback trust, recovery and audit require a second factor. "
            "Choose a master key and an access key (16–256 chars each). Store them in a password manager."
            if not configured else
            "Enter your administrator access key. It is kept in memory for this session only.")
        sub.setWordWrap(True); sub.setStyleSheet("color: palette(mid);")
        v.addWidget(sub)
        if not configured and not can_boot:
            w = QLabel("Only the first administrator account can configure keys.")
            w.setStyleSheet("color:#d33"); v.addWidget(w)
        self._access = PasswordEdit()
        saved_key = self.client.saved_admin_key()
        if saved_key:
            self._access.setText(saved_key)
        form = QFormLayout()
        if not configured:
            self._master = PasswordEdit()
            self._boot_pw = PasswordEdit()
            form.addRow("Master key", self._master)
        form.addRow("Access key", self._access)
        if not configured:
            form.addRow("Your account password", self._boot_pw)
        self._unlock_btn = QPushButton("Save keys and unlock" if not configured else "Unlock")
        self._unlock_btn.setDefault(True)
        self._unlock_btn.clicked.connect(self._unlock)
        form.addRow(self._unlock_btn)
        v.addLayout(form)
        self._configured = bool(configured)

    def _unlock(self):
        access = self._access.text().strip()
        if not self._configured:
            _run(lambda: self.client.admin_keys_setup(
                    self._master.text(), access, self._boot_pw.text()),
                 lambda r: self._after_unlock(access),
                 lambda e: QMessageBox.warning(self, "Admin", str(e)))
        else:
            _run(lambda: self.client.admin_keys_verify(access),
                 lambda r: self._after_unlock(access),
                 lambda e: QMessageBox.warning(self, "Admin", str(e)))

    def _after_unlock(self, access):
        self.client.admin_key = access
        self.client.save_admin_key(access)
        self._unlocked = True
        self._show_tabs()

    def _lock(self):
        self.client.admin_key = None
        self._show_unlock()

    def _show_tabs(self):
        self._clear()
        self.lock_btn.setVisible(True)
        tabs = QTabWidget()
        tabs.addTab(self._users_tab(), "Users")
        tabs.addTab(self._feedback_tab(), "Feedback trust")
        tabs.addTab(self._recovery_tab(), "Recovery")
        tabs.addTab(self._audit_tab(), "Audit log")
        self.hlay.addWidget(tabs)

    def _users_tab(self):
        w = QWidget(); v = QVBoxLayout(w)
        self.users_table = _table(["User", "Email", "Role", "Status", "Joined", ""])
        v.addWidget(self.users_table, 1)
        _run(self.client.admin_users, self._fill_users,
             lambda e: QMessageBox.warning(self, "Users", str(e)))
        return w

    def _fill_users(self, res):
        users = (res or {}).get("users", [])
        self.users_table.setRowCount(0)
        for u in users:
            r = self.users_table.rowCount(); self.users_table.insertRow(r)
            status = "Active" if u.get("account_status") == "active" else "Disabled"
            role = "Admin" if u.get("is_admin") else "Member"
            unverified = " · Unverified" if u.get("verification_required") else ""
            name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x)
            uname = str(u.get("username","")) + (f"\n{name}" if name else "")
            for i, val in enumerate([uname, u.get("email",""), role,
                                     status + unverified, _fmt_date(u.get("created_at"))]):
                it = QTableWidgetItem(str(val)); self.users_table.setItem(r, i, it)
            self.users_table.item(r, 0).setToolTip(name or str(u.get("username","")))
            if not u.get("is_admin"):
                b = QPushButton("Disable" if u.get("account_status") == "active" else "Enable")
                uid = u.get("user_id")
                b.clicked.connect(lambda _=False, i=uid, cur=u.get("account_status"),
                                         un=u.get("username", ""):
                                  (QMessageBox.question(
                                      self, "Account status",
                                      f"{'Disable' if cur == 'active' else 'Enable'} {un}? "
                                      + ("Their sessions and API keys are revoked." if cur == "active" else ""),
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes)
                                  and self._user_status(i, "disabled" if cur == "active" else "active"))
                self.users_table.setCellWidget(r, 5, b)

    def _user_status(self, uid, status):
        _run(lambda: self.client.admin_user_status(uid, status),
             lambda r: _run(self.client.admin_users, self._fill_users,
                            lambda e: QMessageBox.warning(self, "Users", str(e))),
             lambda e: QMessageBox.warning(self, "Users", str(e)))

    def _feedback_tab(self):
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(8)
        self.fb_filter = {}
        frow = QHBoxLayout()
        for key, label in [("unverified", "Needs review"), ("trusted", "Trusted"),
                           ("excluded", "Excluded"), ("all", "All")]:
            b = QPushButton(label); b.setCheckable(True); b.setChecked(key == "unverified")
            b.clicked.connect(lambda _=False, k=key: self._fb_filter(k))
            self.fb_filter[key] = b
            frow.addWidget(b)
        frow.addStretch(1)
        self.fb_malformed = QLabel("")
        self.fb_malformed.setStyleSheet("color: #d9a514; font-size: 11px;")
        self.fb_malformed.setToolTip("Legacy rows that don't align to the current schema — preserved untouched")
        frow.addWidget(self.fb_malformed)
        v.addLayout(frow)

        # batch action bar
        bar = QHBoxLayout()
        self.fb_select_all = QCheckBox("Select all")
        self.fb_select_all.toggled.connect(self._fb_select_all)
        bar.addWidget(self.fb_select_all)
        bar.addSpacing(12)
        self.fb_count = QLabel("0 selected")
        self.fb_count.setStyleSheet("color: palette(mid);")
        bar.addWidget(self.fb_count)
        bar.addStretch(1)
        for label, rating, tip in [("Trust selected", 1, "Mark selected as verified-correct"),
                                   ("Exclude selected", 0, "Mark selected as wrong/excluded"),
                                   ("Clear selected", None, "Return selected to unverified")]:
            b = _sq(QPushButton(label)); b.setToolTip(tip)
            b.clicked.connect(lambda _=False, r=rating: self._fb_batch(r))
            bar.addWidget(b)
        bar.addSpacing(8)
        bar.addWidget(QLabel("Review:"))
        self.fb_rev_type = QComboBox()
        for t in ("accuracy", "completeness", "clarity", "tone", "factuality",
                  "safety", "style", "grounding", "other"):
            self.fb_rev_type.addItem(t)
        self.fb_rev_type.setMaximumWidth(110)
        bar.addWidget(self.fb_rev_type)
        self.fb_orig_r = QComboBox(); self.fb_corr_r = QComboBox()
        for c in (self.fb_orig_r, self.fb_corr_r):
            c.addItem("—", None)
            for n in range(6): c.addItem(str(n), n)
            c.setMaximumWidth(56)
        bar.addWidget(self.fb_orig_r); bar.addWidget(self.fb_corr_r)
        rvb = _sq(QPushButton("Apply review"))
        rvb.setToolTip("Set review type + original/corrected ratings on selected")
        rvb.clicked.connect(self._fb_batch_review)
        bar.addWidget(rvb)
        v.addLayout(bar)

        self.fb_table = _table(["", "Question", "Type", "Review type",
                                "Orig ★", "Corr ★", "Trust", "User", "Comment", "When", ""])
        for _c in range(self.fb_table.columnCount()):
            self.fb_table.setColumnWidth(_c, 200)
        self.fb_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.fb_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.fb_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        v.addWidget(self.fb_table, 1)
        self._fb_rows = []
        self._fb_filter("unverified")
        return w

    def _fb_filter(self, key):
        for k, b in self.fb_filter.items():
            b.setChecked(k == key)
        self._fb_key = key
        # always refetch — trust ratings may have changed elsewhere (web app, batch ops)
        _run(self.client.admin_feedback, self._fb_loaded,
             lambda e: QMessageBox.warning(self, "Feedback", str(e)))

    def _fb_loaded(self, res):
        self._fb_data = res or {}
        self._fill_fb(self._fb_data)

    def _fill_fb(self, res):
        fb = res.get("feedback", []) or []
        stats = res.get("stats", {}) or {}
        counts = {"unverified": stats.get("unverified", 0), "trusted": stats.get("trusted", 0),
                  "excluded": stats.get("excluded", 0), "all": stats.get("total", 0)}
        labels = {"unverified": "Needs review", "trusted": "Trusted",
                  "excluded": "Excluded", "all": "All"}
        for k, b in self.fb_filter.items():
            b.setText(f"{labels[k]} ({counts.get(k, 0)})")
        mal = stats.get("malformed_rows", 0)
        self.fb_malformed.setText(f"⚠ {mal} malformed legacy rows" if mal else "")
        key = getattr(self, "_fb_key", "unverified")
        rows = list(reversed(fb))
        if key == "trusted":
            rows = [r for r in rows if str(r.get("master_rating")) == "1"]
        elif key == "excluded":
            rows = [r for r in rows if str(r.get("master_rating")) == "0"]
        elif key == "unverified":
            rows = [r for r in rows if not r.get("master_rating")]
        prev_sel = self._selected_ids()   # against OLD _fb_rows/table pairing
        self._fb_rows = rows[:300]
        self.fb_table.setRowCount(0)
        self.fb_table.blockSignals(True)
        for r in self._fb_rows:
            i = self.fb_table.rowCount(); self.fb_table.insertRow(i)
            cb = QCheckBox()
            fid = r.get("feedback_id")
            cb.setChecked(fid in prev_sel)
            cb.stateChanged.connect(lambda _=False: self._fb_update_count())
            cw = QWidget(); cl = QHBoxLayout(cw)
            cl.setContentsMargins(4,0,0,0)
            cl.addWidget(cb)
            self.fb_table.setCellWidget(i, 0, cw)
            trust = ("Trusted" if str(r.get("master_rating")) == "1"
                     else "Excluded" if str(r.get("master_rating")) == "0" else "Pending")
            who = r.get("username") or (r.get("user_id") or "")[:12] or "—"
            comment = (r.get("user_comment") or "")[:80]
            vals = [r.get("question") or "(no question)",
                    r.get("feedback_type") or r.get("record_type", ""),
                    r.get("review_type") or "—",
                    str(r.get("original_rating") if r.get("original_rating") not in (None, "") else "—"),
                    str(r.get("corrected_rating") if r.get("corrected_rating") not in (None, "") else "—"),
                    trust, who, comment or "—",
                    _fmt_date(r.get("timestamp") or r.get("created_at"))]
            for j, v in enumerate(vals, start=1):
                it = QTableWidgetItem(str(v)); self.fb_table.setItem(i, j, it)
            # colored trust cell (col 6) like webapp badges
            from PySide6.QtGui import QColor
            tcol = {"Trusted": QColor("#2e9e5b"), "Excluded": QColor("#d64545"),
                    "Pending": QColor("#d9a514")}.get(trust)
            if tcol:
                self.fb_table.item(i, 6).setForeground(tcol)
            self.fb_table.item(i, 1).setToolTip(str(r.get("question") or ""))
            if comment:
                self.fb_table.item(i, 8).setToolTip(r.get("user_comment") or "")
            b = _sq(QPushButton("Review"))
            b.clicked.connect(lambda _=False, row=r: self._review_fb(row))
            self.fb_table.setCellWidget(i, 10, b)
        self.fb_table.blockSignals(False)
        self._fb_update_count()

    def _selected_ids(self) -> set:
        ids = set()
        for i in range(self.fb_table.rowCount()):
            w = self.fb_table.cellWidget(i, 0)
            if w and w.findChild(QCheckBox).isChecked() and i < len(self._fb_rows):
                ids.add(self._fb_rows[i].get("feedback_id"))
        return ids

    def _fb_select_all(self, on):
        for i in range(self.fb_table.rowCount()):
            w = self.fb_table.cellWidget(i, 0)
            if w:
                cb = w.findChild(QCheckBox)
                cb.blockSignals(True)
                cb.setChecked(on)
                cb.blockSignals(False)
        self._fb_update_count()

    def _fb_update_count(self):
        n = len(self._selected_ids())
        note = ""
        if len(getattr(self, "_fb_rows", [])) >= 300 and getattr(self, "_fb_total", 0) > 300:
            note = f" · {self._fb_total} total"
        self.fb_count.setText(f"{n} selected{note}")
        want = n == self.fb_table.rowCount() and n > 0
        if self.fb_select_all.isChecked() != want:
            self.fb_select_all.blockSignals(True)
            self.fb_select_all.setChecked(want)
            self.fb_select_all.blockSignals(False)

    def _fb_batch_review(self):
        ids = list(self._selected_ids())
        if not ids:
            QMessageBox.information(self, "Feedback", "Select at least one record.")
            return
        rt = self.fb_rev_type.currentText()
        orr, crr = self.fb_orig_r.currentData(), self.fb_corr_r.currentData()
        if QMessageBox.question(self, f"Review {len(ids)} records",
                                f"Apply review '{rt}' (orig {orr}, corr {crr}) to {len(ids)} record(s)?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        _run(lambda: self.client.admin_feedback_batch(
                ids, None, review_type=rt, original_rating=orr, corrected_rating=crr),
             lambda r: (QMessageBox.information(self, "Feedback",
                 f"Reviewed {r.get('updated', 0)} record(s)."),
                 self._fb_filter(self._fb_key)),
             lambda e: QMessageBox.warning(self, "Feedback", str(e)))

    def _fb_batch(self, rating):
        ids = list(self._selected_ids())
        if not ids:
            QMessageBox.information(self, "Feedback", "Select at least one record.")
            return
        verb = {1: "Trust", 0: "Exclude", None: "Clear"}[rating]
        if QMessageBox.question(self, f"{verb} {len(ids)} records",
                                f"{verb} {len(ids)} feedback record(s)?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        _run(lambda: self.client.admin_feedback_batch(ids, rating),
             lambda r: (QMessageBox.information(
                 self, "Feedback",
                 f"Updated {r.get('updated', 0)} record(s)."
                 + (f" {len(r.get('missing', []))} not found." if r.get("missing") else "")),
                 self._fb_filter(self._fb_key)),
             lambda e: QMessageBox.warning(self, "Feedback", str(e)))

    def _fb_sync_row(self, row):
        """Refresh the visible cells for one feedback row after in-dialog edits."""
        fid = row.get("feedback_id")
        for i, r in enumerate(getattr(self, "_fb_rows", [])):
            if r.get("feedback_id") == fid and i < self.fb_table.rowCount():
                def _rv(k):
                    v = r.get(k)
                    return str(v) if v not in (None, "") else "—"
                self.fb_table.item(i, 3).setText(r.get("review_type") or "—")
                self.fb_table.item(i, 4).setText(_rv("original_rating"))
                self.fb_table.item(i, 5).setText(_rv("corrected_rating"))
                break

    def _dlg_rate(self, row, key, rating):
        fid = row["feedback_id"]
        # toggle: clicking the active rating clears it
        if str(row.get(key) or "") == str(rating):
            rating = ""
            row[key] = ""
        else:
            row[key] = rating
        cur = {k: (row.get(k) if row.get(k) not in (None, "") else None)
               for k in ("original_rating", "corrected_rating")}
        cur[key] = rating          # "" clears, int sets, other key keeps row value
        _run(lambda: self.client.admin_feedback_set_review(
                fid, getattr(self, "rev_type", None) and self.rev_type.currentText() or "",
                cur["original_rating"], cur["corrected_rating"]),
             lambda r: self._fb_sync_row(row),
             lambda e: QMessageBox.warning(self, "Review", str(e)))

    def _save_review(self, row):
        fid = row["feedback_id"]
        _run(lambda: self.client.admin_feedback_set_review(
                fid, self.rev_type.currentText(),
                row.get("original_rating") or None, row.get("corrected_rating") or None),
             lambda r: (row.update({"review_type": self.rev_type.currentText()}),
                        self._fb_sync_row(row)),
             lambda e: QMessageBox.warning(self, "Review", str(e)))

    def _review_fb(self, row):
        dlg = QDialog(self); dlg.setWindowTitle("Review feedback"); dlg.resize(640, 560)
        v = QVBoxLayout(dlg); v.setSpacing(10)

        # header card
        head = QFrame(); head.setFrameShape(QFrame.Shape.StyledPanel)
        hv = QVBoxLayout(head); hv.setContentsMargins(12, 10, 12, 10); hv.setSpacing(4)
        def _rt(v): return v if v not in (None, "") else "—"
        meta = QLabel(f"<b>{row.get('feedback_type') or row.get('record_type','feedback')}</b>"
                      f" · orig {_rt(row.get('original_rating'))} · corr {_rt(row.get('corrected_rating'))} · "
                      f"{_fmt_date(row.get('timestamp') or row.get('created_at'))}")
        meta.setTextFormat(Qt.TextFormat.RichText)
        hv.addWidget(meta)
        if row.get("user_id") or row.get("username"):
            who = QLabel(f"from {row.get('username') or row.get('user_id','?')}")
            who.setStyleSheet("color: palette(mid); font-size: 11px")
            hv.addWidget(who)
        v.addWidget(head)

        # question
        q = QLabel("<b>Question</b><br>" + (row.get("question") or "(none)"))
        q.setTextFormat(Qt.TextFormat.RichText); q.setWordWrap(True)
        v.addWidget(q)

        # every field, scrollable both directions
        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        body = QWidget(); body.setMinimumWidth(560)
        bv = QVBoxLayout(body); bv.setSpacing(8)
        LONG = {"original_answer", "correct_answer", "context", "messages", "user_comment"}
        SKIP = {"_valid", "_raw", "tags_list"}
        order = ["question", "feedback_type", "record_type", "feedback_id",
                 "review_type", "original_rating", "corrected_rating", "rating",
                 "master_rating", "user_id", "username", "timestamp", "created_at",
                 "language", "topic", "tags", "source_location", "feedback_category",
                 "error_category", "error-category", "user_comment"]
        seen = set()
        def _emit(key, val):
            if val in (None, "") or key in SKIP:
                return
            if key in LONG:
                bv.addWidget(QLabel(f"<b>{key.replace('_', ' ').capitalize()}</b>"))
                t = QTextBrowser(); t.setPlainText(str(val)); t.setMaximumHeight(160)
                t.setOpenExternalLinks(False); bv.addWidget(t)
            else:
                import html as _html
                bv.addWidget(QLabel(f"<b>{key.replace('_', ' ').capitalize()}:</b> "
                                    f"<span style='color:palette(mid)'>{_html.escape(str(val))}</span>"))
        for k in order:
            if k in row:
                _emit(k, row[k]); seen.add(k)
        for k, val in row.items():          # any remaining fields too
            if k not in seen:
                _emit(k, val)
        bv.addStretch(1)
        scroll.setWidget(body)
        v.addWidget(scroll, 1)

        # review type + dual ratings
        rt_row = QHBoxLayout()
        rt_row.addWidget(QLabel("<b>Review type</b>"))
        self.rev_type = QComboBox()
        for t in ("accuracy", "completeness", "clarity", "tone", "factuality",
                  "safety", "style", "grounding", "other"):
            self.rev_type.addItem(t)
        cur_rt = row.get("review_type") or "accuracy"
        idx = self.rev_type.findText(cur_rt)
        if idx >= 0: self.rev_type.setCurrentIndex(idx)
        rt_row.addWidget(self.rev_type, 1)
        rt_save = _sq(QPushButton("Save review"))
        rt_save.clicked.connect(lambda _=False, r=row: self._save_review(r))
        rt_row.addWidget(rt_save)
        v.addLayout(rt_row)

        def _rate_row(title, key):
            rr = QHBoxLayout()
            lbl = QLabel(f"<b>{title}</b>"); lbl.setFixedWidth(170)
            rr.addWidget(lbl)
            btns = {}
            cur = row.get(key)
            for n in range(1, 6):
                b = _sq(QPushButton(str(n))); b.setCheckable(True)
                b.setFixedSize(34, 26)
                b.setChecked(str(cur) == str(n))
                rr.addWidget(b); btns[n] = b
            rr.addStretch(1)
            return rr, btns

        self._dlg_ratings = {}
        for title, key in [("Original answer rating", "original_rating"),
                           ("Corrected answer rating", "corrected_rating")]:
            rr, btns = _rate_row(title, key)
            for n, b in btns.items():
                b.clicked.connect(lambda _=False, r=row, k=key, v_=n: self._dlg_rate(r, k, v_))
            self._dlg_ratings[key] = btns
            v.addLayout(rr)

        note = QLabel("Trusted records with a suggested answer join the shared 'Trusted feedback' collection.")
        note.setStyleSheet("color: palette(mid); font-size: 11px"); v.addWidget(note)

        row_btns = QHBoxLayout()
        row_btns.addStretch(1)
        for label, rating in [("Exclude", 0), ("Clear", None), ("Trust", 1)]:
            b = _sq(QPushButton(label))
            if rating == 1: b.setDefault(True)
            b.clicked.connect(lambda _=False, r=row, mr=rating, d=dlg: (
                _run(lambda: self.client.admin_feedback_trust(r["feedback_id"], mr),
                     lambda _: (d.accept(), self._fb_filter(self._fb_key)),
                     lambda e: QMessageBox.warning(self, "Trust", str(e)))))
            row_btns.addWidget(b)
        v.addLayout(row_btns)
        dlg.exec()

    def _recovery_tab(self):
        w = QWidget(); v = QVBoxLayout(w)
        self.rec_table = _table(["Requested", "Account", "Message", "Status", ""])
        v.addWidget(self.rec_table, 1)
        _run(self.client.admin_recovery, self._fill_recovery,
             lambda e: QMessageBox.warning(self, "Recovery", str(e)))
        return w

    def _fill_recovery(self, res):
        rows = list(reversed((res or {}).get("requests", [])))
        self.rec_table.setRowCount(0)
        for r in rows:
            i = self.rec_table.rowCount(); self.rec_table.insertRow(i)
            for j, val in enumerate([_fmt_date(r.get("timestamp")),
                                     f"{r.get('username') or r.get('lookup_value','')}\n{r.get('email','')}"
                                     + (" · verified contact" if r.get("contact_verified") else ""),
                                     r.get("request_message",""), r.get("request_status","")]):
                self.rec_table.setItem(i, j, QTableWidgetItem(str(val)))
            if r.get("request_status") == "pending":
                hb = QHBoxLayout()
                rb = QPushButton("Reject"); ab = QPushButton("Approve"); ab.setDefault(True)
                rid = r.get("request_id")
                rb.clicked.connect(lambda _=False, i=rid: self._rec_act(i, False))
                ab.clicked.connect(lambda _=False, i=rid: self._rec_act(i, True))
                hb.addWidget(rb); hb.addWidget(ab)
                cw = QWidget(); cw.setLayout(hb)
                self.rec_table.setCellWidget(i, 4, cw)

    def _rec_act(self, rid, approve):
        _run(lambda: self.client.admin_recovery_act(rid, approve),
             lambda r: (self._show_reset_token(r.get("reset_token")) if approve and r.get("reset_token")
                        else _run(self.client.admin_recovery, self._fill_recovery,
                                  lambda e: QMessageBox.warning(self, "Recovery", str(e)))),
             lambda e: QMessageBox.warning(self, "Recovery", str(e)))

    def _show_reset_token(self, token):
        dlg = QDialog(self); dlg.setWindowTitle("One-time reset token"); dlg.resize(480, 200)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("Send this token to the user over a trusted channel. Shown only once."))
        t = QLineEdit(token); t.setReadOnly(True); v.addWidget(t)
        b = QPushButton("Copy token"); b.clicked.connect(lambda: (self.clipboard().setText(token), b.setText("Copied ✓")))
        v.addWidget(b)
        dlg.exec()
        self._fill_recovery(self.client.admin_recovery())

    def _audit_tab(self):
        w = QWidget(); v = QVBoxLayout(w)
        self.audit_table = _table(["When", "Action", "Admin", "Subject"])
        v.addWidget(self.audit_table, 1)
        _run(self.client.admin_audit, self._fill_audit,
             lambda e: QMessageBox.warning(self, "Audit", str(e)))
        return w

    def _fill_audit(self, res):
        events = (res or {}).get("events", [])
        self.audit_table.setRowCount(0)
        for e in events[:500]:
            i = self.audit_table.rowCount(); self.audit_table.insertRow(i)
            for j, val in enumerate([_fmt_date(e.get("timestamp")), e.get("action",""),
                                     str(e.get("admin_user_id",""))[:10],
                                     str(e.get("subject_user_id") or e.get("request_id") or "")[:16]]):
                self.audit_table.setItem(i, j, QTableWidgetItem(val))


# ---------------------------------------------------------------- logs
class LogsPage(QWidget):
    """Webapp Logs: live activity console — poll /api/logs, mono tail, copy/export/clear/pause."""

    def __init__(self, client: PlatformClient):
        super().__init__()
        self.client = client
        self._rows = []
        self._paused = False

        root = QVBoxLayout(self); root.setContentsMargins(20, 16, 20, 16); root.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(QLabel("<span style='font-size:20px;font-weight:700'>Activity log</span>"))
        head.addWidget(QLabel("Live activity console — every user and system action on this server."))
        head.addStretch(1)
        for label, fn in [("Copy", self._copy), ("Export", self._export),
                          ("Clear", self._clear), ("Pause", self._pause)]:
            b = QPushButton(label); b.clicked.connect(fn); head.addWidget(b)
        self.pause_btn = head.itemAt(head.count() - 2).widget()
        root.addLayout(head)

        card, v = _card()
        v.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout(); bar.setContentsMargins(14, 8, 14, 8)
        bar.addWidget(QLabel("live tail — every API request, UI event and system action"))
        bar.addStretch(1)
        v.addLayout(bar)
        self.console = QTextBrowser()
        self.console.setOpenExternalLinks(False)
        self.console.setStyleSheet("font-family: Menlo, monospace; font-size: 11px;"
                                   " background: palette(dark); color: palette(light);")
        self.console.setMinimumHeight(420)
        v.addWidget(self.console, 1)
        root.addWidget(card, 1)

        self._timer = self.startTimer(3000)
        self.refresh()

    def timerEvent(self, e):
        if e.timerId() == self._timer and not self._paused:
            self.refresh()

    def refresh(self):
        _run(lambda: self.client.logs(limit=100), self._fill,
             lambda e: None)

    def _fill(self, res):
        rows = (res or {}).get("logs", [])
        # merge: prepend new ids not already shown, cap 500
        seen = {r.get("id") for r in self._rows}
        new = [r for r in rows if r.get("id") not in seen]
        if new:
            self._rows = (new + self._rows)[:500]
            self._render()

    def _render(self):
        html = []
        for r in self._rows:
            ts = _fmt_date(r.get("ts"))
            status = r.get("status")
            cat = r.get("category", "?")
            action = r.get("action") or f"{r.get('method','')} {r.get('path','')}".strip()
            who = r.get("username") or r.get("via") or "anon"
            ip = f" · {r['ip']}" if r.get("ip") else ""
            lat = f" · {_fmt_ms(r['latency_ms'])}" if r.get("latency_ms") is not None else ""
            color = "#f66" if isinstance(status, int) and status >= 400 else "#ccc"
            html.append(
                f"<div style='white-space:nowrap;overflow:hidden;text-overflow:ellipsis'>"
                f"<span style='color:#888'>{ts}</span> "
                f"<b>[{status if status is not None else 'event'}]</b> "
                f"<span style='color:#8cf'>{cat}</span> "
                f"<span style='color:{color}'>{action}</span>"
                f"<span style='color:#888'> · {who}{ip}{lat}</span></div>")
            if r.get("detail"):
                html.append(f"<div style='color:#888;padding-left:12px'>{r['detail']}</div>")
        self.console.setHtml("".join(html) or "<i style='color:#888'>Waiting for activity…</i>")

    def _console_text(self) -> str:
        return "\n".join(
            f"[{_fmt_date(r.get('ts'))}] {r.get('status') or 'event'} [{r.get('category','?')}] "
            f"{r.get('action') or ''} · {r.get('username') or r.get('via') or 'anon'}"
            for r in self._rows)

    def _copy(self):
        self.clipboard().setText(self._console_text())

    def _export(self):
        p = Path.home() / "Desktop" / f"rama-console-{int(time.time())}.log"
        p.write_text(self._console_text())
        QMessageBox.information(self, "Export", f"Saved to {p}")

    def _clear(self):
        self._rows = []
        self._render()

    def _pause(self):
        self._paused = not self._paused
        self.pause_btn.setText("Resume" if self._paused else "Pause")


# ---------------------------------------------------------------- settings
class PlatformSettingsPage(QWidget):
    """Webapp Settings: Profile, Preferences, Memory, API keys, Devices, Password, Data."""

    def __init__(self, client: PlatformClient):
        super().__init__()
        self.client = client
        root = QVBoxLayout(self); root.setContentsMargins(20, 16, 20, 16)
        root.addLayout(_page_head("Settings", "Your account, preferences, devices and API access."))
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        host = QWidget(); v = QVBoxLayout(host); v.setSpacing(22)
        v.addWidget(self._section("Profile", "", self._profile_tab()))
        v.addWidget(self._section("Preferences", "", self._prefs_tab()))
        v.addWidget(self._section("Personal memory",
                                  "Facts included as context in your own conversations.",
                                  self._memory_tab()))
        v.addWidget(self._section("API keys",
                                  "Scoped keys for scripts, apps and the OpenAI SDK.",
                                  self._keys_tab()))
        v.addWidget(self._section("Devices", "Where you're signed in.", self._sessions_tab()))
        v.addWidget(self._section("Password", "", self._password_tab()))
        v.addWidget(self._section("Data and deletion", "", self._danger_tab()))
        v.addStretch(1)
        scroll.setWidget(host)
        root.addWidget(scroll, 1)

    def _section(self, title, desc, body) -> QWidget:
        w = QWidget(); v = QVBoxLayout(w); v.setSpacing(8)
        h = QLabel(f"<b style='font-size:15px'>{title}</b>")
        h.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(h)
        if desc:
            d = QLabel(desc); d.setStyleSheet("color: palette(mid);"); v.addWidget(d)
        card, cv = _card()
        if isinstance(body, QWidget):
            cv.addWidget(body)
        else:
            cv.addLayout(body)
        v.addWidget(card)
        return w

    def _profile_tab(self):
        w = QWidget(); f = QFormLayout(w); f.setContentsMargins(0, 0, 0, 0)
        self.p_first = QLineEdit(); self.p_last = QLineEdit()
        self.p_user = QLineEdit(); self.p_email = QLineEdit(); self.p_phone = QLineEdit()
        for lbl, wgt in [("First name", self.p_first), ("Last name", self.p_last),
                         ("Username", self.p_user), ("Email", self.p_email),
                         ("Phone", self.p_phone)]:
            f.addRow(lbl, wgt)
        save = QPushButton("Save profile"); save.setDefault(True)
        save.clicked.connect(self._save_profile)
        f.addRow(save)
        _run(lambda: self.client._req("GET", "/api/account/profile"),
             lambda r: self._fill_profile(r or {}),
             lambda e: QMessageBox.warning(self, "Profile", str(e)))
        return w

    def _fill_profile(self, res):
        prof = res.get("profile", {}) or {}
        user = res.get("user", {}) or {}
        self.p_first.setText(prof.get("first_name") or user.get("first_name") or "")
        self.p_last.setText(prof.get("last_name") or user.get("last_name") or "")
        self.p_user.setText(user.get("username") or "")
        self.p_email.setText(user.get("email") or "")
        self.p_phone.setText(user.get("phone") or "")

    def _save_profile(self):
        fields = {"first_name": self.p_first.text(), "last_name": self.p_last.text(),
                  "username": self.p_user.text(), "email": self.p_email.text(),
                  "phone": self.p_phone.text()}
        _run(lambda: self.client.update_profile(fields),
             lambda r: QMessageBox.information(self, "Profile", "Profile saved."),
             lambda e: QMessageBox.warning(self, "Profile", str(e)))

    def _prefs_tab(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(8)
        row = QHBoxLayout()
        self.p_theme = QComboBox(); self.p_theme.addItems(["Match system", "Light", "Dark"])
        self.p_lang = QComboBox()
        for code, label in [("en", "English"), ("ne", "नेपाली"), ("hi", "हिन्दी"),
                            ("es", "Español"), ("fr", "Français"), ("de", "Deutsch"),
                            ("zh", "中文"), ("ar", "العربية")]:
            self.p_lang.addItem(label, code)
        self.p_tz = QComboBox(); self.p_tz.setEditable(True)
        self.p_tz.addItem("UTC")
        row.addWidget(QLabel("Theme")); row.addWidget(self.p_theme)
        row.addWidget(QLabel("Language")); row.addWidget(self.p_lang)
        row.addWidget(QLabel("Time zone")); row.addWidget(self.p_tz, 1)
        v.addLayout(row)
        self.p_stream = QCheckBox("Stream answers as they're written")
        self.p_memory = QCheckBox("Personal memory — let Rama remember facts you save below")
        v.addWidget(self.p_stream); v.addWidget(self.p_memory)
        for wgt, sig in [(self.p_theme, lambda: self._save_pref("theme",
                        ["system", "light", "dark"][self.p_theme.currentIndex()])),
                         (self.p_lang, lambda: self._save_pref("language", self.p_lang.currentData())),
                         (self.p_tz, lambda: self._save_pref("timezone", self.p_tz.currentText())),
                         (self.p_stream, lambda: self._save_pref("streaming_enabled",
                        self.p_stream.isChecked())),
                         (self.p_memory, lambda: self._save_pref("memory_enabled",
                        self.p_memory.isChecked()))]:
            if isinstance(wgt, QComboBox):
                wgt.currentIndexChanged.connect(lambda _=False, f=sig: f())
            else:
                wgt.toggled.connect(lambda _=False, f=sig: f())
        _run(self.client.preferences, self._fill_prefs,
             lambda e: QMessageBox.warning(self, "Preferences", str(e)))
        return w

    def _fill_prefs(self, p):
        p = p or {}
        theme_map = {"system": 0, "auto": 0, "light": 1, "dark": 2}
        self.p_theme.setCurrentIndex(theme_map.get(p.get("theme", "system"), 0))
        idx = self.p_lang.findData(p.get("language", "en"))
        if idx >= 0:
            self.p_lang.setCurrentIndex(idx)
        self.p_tz.setCurrentText(p.get("timezone") or "UTC")
        self.p_stream.setChecked(bool(p.get("streaming_enabled", True)))
        self.p_memory.setChecked(bool(p.get("memory_enabled", False)))

    def _save_pref(self, key, value):
        _run(lambda: self.client.update_preferences({key: value}), lambda r: None,
             lambda e: QMessageBox.warning(self, "Preferences", str(e)))

    def _memory_tab(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(6)
        self.mem_hint = QLabel("Turn on personal memory in Preferences to save facts.")
        self.mem_hint.setStyleSheet("color: palette(mid);")
        v.addWidget(self.mem_hint)
        row = QHBoxLayout()
        self.mem_input = QLineEdit(); self.mem_input.setPlaceholderText("e.g. I work on the Kathmandu water project")
        add = QPushButton("Add"); add.clicked.connect(self._mem_add)
        self.mem_input.returnPressed.connect(self._mem_add)
        row.addWidget(self.mem_input, 1); row.addWidget(add)
        v.addLayout(row)
        self.mem_list = QVBoxLayout(); self.mem_list.setSpacing(4)
        v.addLayout(self.mem_list)
        _run(self.client.memory, self._fill_memory,
             lambda e: QMessageBox.warning(self, "Memory", str(e)))
        return w

    def _fill_memory(self, res):
        res = res or {}
        enabled = res.get("enabled")
        self.mem_hint.setVisible(not enabled)
        self.mem_input.setEnabled(bool(enabled)); 
        while self.mem_list.count():
            it = self.mem_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for m in res.get("entries", []) or []:
            row = QHBoxLayout()
            lbl = QLabel(m.get("content","")); lbl.setWordWrap(True)
            row.addWidget(lbl, 1)
            b = QPushButton("✕"); b.setToolTip("Delete memory")
            mid = m.get("memory_id")
            b.clicked.connect(lambda _=False, i=mid: _run(
                lambda: self.client.memory_delete(i),
                lambda r: self._fill_memory(self.client.memory()),
                lambda e: QMessageBox.warning(self, "Memory", str(e))))
            row.addWidget(b)
            cw = QWidget(); cw.setLayout(row)
            self.mem_list.addWidget(cw)

    def _mem_add(self):
        text = self.mem_input.text().strip()
        if not text:
            return
        _run(lambda: self.client.memory_add(text),
             lambda r: (self.mem_input.clear(), self._fill_memory(self.client.memory())),
             lambda e: QMessageBox.warning(self, "Memory", str(e)))

    def _keys_tab(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(6)
        hint = QLabel(f"Use keys with any OpenAI-compatible client: base URL "
                      f"<code>{self.client.base}/v1</code>, model <code>rama</code>.")
        hint.setTextFormat(Qt.TextFormat.RichText); hint.setWordWrap(True)
        v.addWidget(hint)
        self.keys_list = QVBoxLayout(); self.keys_list.setSpacing(4)
        v.addLayout(self.keys_list)
        nb = QPushButton("New API key"); nb.clicked.connect(self._new_key)
        v.addWidget(nb, 0, Qt.AlignmentFlag.AlignLeft)
        _run(self.client.api_keys, self._fill_keys,
             lambda e: QMessageBox.warning(self, "API keys", str(e)))
        return w

    def _fill_keys(self, rows):
        while self.keys_list.count():
            it = self.keys_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        active = [k for k in (rows or []) if not k.get("revoked")]
        if not active:
            p = QLabel("No API keys yet."); p.setStyleSheet("color: palette(mid);")
            self.keys_list.addWidget(p)
        for k in active:
            row = QHBoxLayout()
            col = QVBoxLayout(); col.setSpacing(0)
            name = QLabel(f"<b>{k.get('name','')}</b>  <code style='color:#888'>{k.get('prefix','')}…</code>")
            name.setTextFormat(Qt.TextFormat.RichText)
            col.addWidget(name)
            used = ("used " + _fmt_date(k["last_used_at"])) if k.get("last_used_at") else "never used"
            exp = (" · expires " + _fmt_date(k["expires_at"])) if k.get("expires_at") else ""
            sub = QLabel(f"{', '.join(k.get('scopes', []))} · {used}{exp}")
            sub.setStyleSheet("color: palette(mid); font-size: 11px")
            col.addWidget(sub)
            row.addLayout(col, 1)
            b = QPushButton("Revoke"); kid = k.get("key_id") or k.get("id")
            b.clicked.connect(lambda _=False, i=kid: _run(
                lambda: self.client.revoke_api_key(i),
                lambda r: self._fill_keys(self.client.api_keys()),
                lambda e: QMessageBox.warning(self, "API keys", str(e))))
            row.addWidget(b)
            cw = QWidget(); cw.setLayout(row)
            self.keys_list.addWidget(cw)

    def _new_key(self):
        dlg = QDialog(self); dlg.setWindowTitle("New API key"); dlg.resize(420, 300)
        v = QVBoxLayout(dlg)
        name = QLineEdit(); name.setPlaceholderText("e.g. Laptop script")
        v.addWidget(QLabel("Name")); v.addWidget(name)
        scopes_row = QWidget(); sl = QHBoxLayout(scopes_row); sl.setContentsMargins(0,0,0,0)
        scope_checks = {}
        all_scopes = ["chat", "knowledge:read", "knowledge:write"] + \
            (["admin"] if (self.client.user or {}).get("is_admin") else [])
        for sc in all_scopes:
            cb = QCheckBox(sc); cb.setChecked(sc == "chat")
            scope_checks[sc] = cb; sl.addWidget(cb)
        sl.addStretch(1)
        v.addWidget(QLabel("Permissions")); v.addWidget(scopes_row)
        days = QComboBox(); days.addItem("30 days", 30); days.addItem("90 days", 90)
        days.addItem("1 year", 365); days.addItem("Never", None)
        days.setCurrentIndex(1)
        v.addWidget(QLabel("Expires")); v.addWidget(days)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel |
                              QDialogButtonBox.StandardButton.Ok)
        bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        if dlg.exec() != QDialog.DialogCode.Accepted or not name.text().strip():
            return
        scopes = [s for s, cb in scope_checks.items() if cb.isChecked()]
        if not scopes:
            return
        _run(lambda: self.client.create_api_key(name.text().strip(), scopes, days.currentData()),
             lambda r: self._show_new_key(r),
             lambda e: QMessageBox.warning(self, "API keys", str(e)))

    def _show_new_key(self, res):
        key = (res or {}).get("key", "")
        dlg = QDialog(self); dlg.setWindowTitle("Copy your API key"); dlg.resize(480, 180)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("This is the only time the key is shown. It is stored as a hash."))
        e = QLineEdit(key); e.setReadOnly(True); v.addWidget(e)
        b = QPushButton("Copy key"); b.clicked.connect(lambda: self.clipboard().setText(key))
        v.addWidget(b)
        dlg.exec()
        self._fill_keys(self.client.api_keys())

    def _sessions_tab(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(6)
        self.sess_list = QVBoxLayout(); self.sess_list.setSpacing(4)
        v.addLayout(self.sess_list)
        _run(self.client.sessions, self._fill_sessions,
             lambda e: QMessageBox.warning(self, "Devices", str(e)))
        return w

    def _fill_sessions(self, rows):
        while self.sess_list.count():
            it = self.sess_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for s in rows or []:
            row = QHBoxLayout()
            row.addWidget(QLabel(f"Signed in {_fmt_date(s.get('created_at'))}"))
            if s.get("current"):
                cur = QLabel("This device"); cur.setStyleSheet("color: palette(highlight)")
                row.addWidget(cur)
            row.addStretch(1)
            if not s.get("current"):
                sid = s.get("session_id") or s.get("id")
                b = QPushButton("Sign out")
                b.clicked.connect(lambda _=False, i=sid: _run(
                    lambda: self.client.delete_session(i),
                    lambda r: self._fill_sessions(self.client.sessions()),
                    lambda e: QMessageBox.warning(self, "Devices", str(e))))
                row.addWidget(b)
            cw = QWidget(); cw.setLayout(row)
            self.sess_list.addWidget(cw)

    def _password_tab(self):
        w = QWidget(); f = QFormLayout(w); f.setContentsMargins(0, 0, 0, 0)
        self.pw_cur = PasswordEdit()
        self.pw_new = PasswordEdit()
        self.pw_conf = PasswordEdit()
        for lbl, wgt in [("Current password", self.pw_cur), ("New password", self.pw_new),
                         ("Confirm", self.pw_conf)]:
            f.addRow(lbl, wgt)
        note = QLabel("Changing your password signs you out everywhere and revokes your API keys.")
        note.setStyleSheet("color: palette(mid); font-size: 11px")
        f.addRow(note)
        save = QPushButton("Change password"); save.setDefault(True)
        save.clicked.connect(self._change_pw)
        f.addRow(save)
        return w

    def _change_pw(self):
        _run(lambda: self.client.change_password(self.pw_cur.text(),
                                                 self.pw_new.text(), self.pw_conf.text()),
             lambda r: (QMessageBox.information(self, "Password", "Password changed."),
                        self.pw_cur.clear(), self.pw_new.clear(), self.pw_conf.clear()),
             lambda e: QMessageBox.warning(self, "Password", str(e)))

    def _danger_tab(self):
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(QLabel("Download your profile, conversations, memory and key list as JSON."), 1)
        ex = QPushButton("Export data"); ex.clicked.connect(self._export_data)
        row.addWidget(ex)
        v.addLayout(row)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Permanently delete your account and personal collections."), 1)
        dele = QPushButton("Delete account"); dele.setStyleSheet("color:#d33")
        dele.clicked.connect(self._delete_account)
        row2.addWidget(dele)
        v.addLayout(row2)
        return w

    def _export_data(self):
        try:
            data = self.client.export_data()
            p = Path.home() / "Desktop" / f"rama-export-{(self.client.user or {}).get('username','me')}.json"
            p.write_bytes(data if isinstance(data, bytes) else str(data).encode())
            QMessageBox.information(self, "Export", f"Saved to {p}")
        except Exception as e:
            QMessageBox.warning(self, "Export", str(e))

    def _delete_account(self):
        dlg = QDialog(self); dlg.setWindowTitle("Delete account"); dlg.resize(420, 260)
        v = QVBoxLayout(dlg)
        warn = QLabel("This cannot be undone."); warn.setStyleSheet("color:#d33")
        v.addWidget(warn)
        pw = PasswordEdit()
        v.addWidget(QLabel("Password")); v.addWidget(pw)
        username = (self.client.user or {}).get("username", "")
        conf = QLineEdit(); conf.setPlaceholderText(f"Type your username ({username}) to confirm")
        v.addWidget(conf)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel |
                              QDialogButtonBox.StandardButton.Ok)
        ok_btn = bb.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText("Delete forever"); ok_btn.setEnabled(False)
        conf.textChanged.connect(lambda t: ok_btn.setEnabled(t == username))
        bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        _run(lambda: self.client._req("POST", "/api/account/delete",
                                      {"password": pw.text(), "confirmation": conf.text()}),
             lambda r: (self.client.logout(), QMessageBox.information(
                 self, "Account", "Account deleted.")),
             lambda e: QMessageBox.warning(self, "Delete", str(e)))
