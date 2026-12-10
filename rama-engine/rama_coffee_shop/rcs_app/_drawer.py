"""Conversations drawer (split from rcs_standalone)."""
from PySide6.QtWidgets import QAbstractItemView  # noqa
from ._core import *  # noqa
from ._core import _css, _ms  # noqa
from ._chat import *  # noqa

# ============================================================== drawer =======
def _parse_ts(v):
    try:
        if isinstance(v, (int, float)) and v:
            return datetime.fromtimestamp(v / 1000 if v > 1e11 else v)
        if isinstance(v, str) and v:
            d = datetime.fromisoformat(v.replace("Z", "+00:00"))
            return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
    except Exception:
        pass
    return None


def _bucket(d: datetime, now: datetime) -> str:
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if d >= today:
        return "Today"
    if d >= today - timedelta(days=1):
        return "Yesterday"
    if d >= today - timedelta(days=7):
        return "Previous 7 days"
    if d >= today - timedelta(days=30):
        return "Previous 30 days"
    return "Older"


def drawer_qss(side: str) -> str:
    ln, fl, mu, ac = _css("line"), _css("fill"), _css("muted"), _css("accent")
    return f"""
#convDrawer {{ border-{side}: 1px solid {ln}; }}
#convTitle {{ font-size: 13px; font-weight: 600; }}
#convMeta {{ color: {mu}; font-size: {Type.MICRO}px; }}
#convNew {{ text-align: left; padding: {Space.SM}px {Space.LG}px; background: transparent; border: none; font-weight: 600; }}
#convSearch {{ padding: {Space.SM}px {Space.MD}px; border-radius: {Radius.LG}px; border: 1px solid {ln}; background: {fl}; }}
#convSearch:focus {{ border: 1px solid {ac}; }}
#convList {{ border: none; background: transparent; outline: 0; }}
#convEmpty {{ color: {mu}; padding: {Space.XL}px {Space.SM}px; }}
"""


class HistoryDelegate(QStyledItemDelegate):
    """Paints conversation rows itself: eased hover fade between rows, tonal selection, elided text."""

    def __init__(self, view: QListWidget):
        super().__init__(view)
        self._view, self._row, self._prev, self._t = view, -1, -1, 1.0
        self._kbd = False                                   # ring only after Tab focus, not mouse
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._tick)
        view.setMouseTracking(True)
        view.entered.connect(lambda idx: self._hover(idx.row()))
        view.viewport().installEventFilter(self)
        view.installEventFilter(self)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.Type.Leave:
            self._hover(-1)
        elif t == QEvent.Type.FocusIn and obj is self._view:
            self._kbd = ev.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
            self._view.viewport().update()
        elif t == QEvent.Type.FocusOut and obj is self._view:
            self._kbd = False
            self._view.viewport().update()
        elif t == QEvent.Type.MouseButtonPress:
            self._kbd = False
        return False

    def _hover(self, row: int) -> None:
        if row == self._row:
            return
        self._prev, self._row = self._row, row
        self._anim.stop()
        ms = _ms(Motion.HOVER_MS)
        if ms == 0:
            self._tick(1.0)
            return
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(ms)
        self._anim.setEasingCurve(QEasingCurve(Motion.TACTILE))
        self._anim.start()

    def _tick(self, v) -> None:
        self._t = float(v)
        self._view.viewport().update()

    def _progress(self, row: int) -> float:
        return self._t if row == self._row else (1.0 - self._t if row == self._prev else 0.0)

    @staticmethod
    def _is_header(index) -> bool:
        return not (index.flags() & Qt.ItemFlag.ItemIsEnabled)

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), Space.XL if self._is_header(index) else Space.XXL + Space.XS)

    def paint(self, p, option, index):
        hdr = self._is_header(index)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect).adjusted(0, 1, 0, -1)
        if not hdr:
            clear = T.color("fill_hover")
            clear.setAlpha(0)
            fill = lerp_color(clear, T.color("fill_hover"), self._progress(index.row()))
            if option.state & QStyle.StateFlag.State_Selected:
                fill = T.color("fill_sel")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(r, Radius.MD, Radius.MD)
            if self._kbd and (option.state & QStyle.StateFlag.State_HasFocus):      # keyboard focus ring
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(T.color("accent"), 2))
                p.drawRoundedRect(r.adjusted(2, 2, -2, -2), Radius.MD - 2, Radius.MD - 2)
        font = index.data(Qt.ItemDataRole.FontRole)
        p.setFont(font if isinstance(font, QFont) else option.font)
        p.setPen(T.color("muted") if hdr else option.palette.color(QPalette.ColorRole.Text))
        tr = r.adjusted(Space.MD, 0, -Space.MD, 0)
        txt = p.fontMetrics().elidedText(str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
                                         Qt.TextElideMode.ElideRight, int(tr.width()))
        p.drawText(tr, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), txt)
        p.restore()


class ConversationsDrawer(QWidget):
    """Chat history: new chat, search, date-grouped list, rename/delete."""

    def __init__(self, chat_page: ChatPage, side: str = "right"):
        super().__init__()
        self.chat_page = chat_page
        self.setObjectName("convDrawer")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._side = side
        self._apply_theme()
        T.changed.connect(self._apply_theme)

        v = QVBoxLayout(self)
        v.setContentsMargins(Space.MD, Space.LG, Space.SM, Space.MD)
        v.setSpacing(Space.SM)
        head = QHBoxLayout()
        t = QLabel("Chats"); t.setObjectName("convTitle")
        m = QLabel("● LOCAL"); m.setObjectName("convMeta")
        head.addWidget(t); head.addStretch(1); head.addWidget(m)
        v.addLayout(head)

        nb = HoverButton("＋   New chat", "outline", Radius.LG); nb.setObjectName("convNew")
        nb.setCursor(Qt.CursorShape.PointingHandCursor)
        nb.setToolTip("New chat (Ctrl+Shift+O)")
        nb.setAccessibleName("New chat")
        nb.clicked.connect(self.chat_page.new_chat)
        v.addWidget(nb)

        self.search = QLineEdit(); self.search.setObjectName("convSearch")
        self.search.setPlaceholderText("Search chats…  (Ctrl+K)")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search chats")
        # D18: debounce — Store.search parses every chat file; don't run it
        # per keystroke on the UI thread
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self.fill)
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        # A7: toggle to reveal archived chats
        imp_btn = QPushButton("Import…")
        imp_btn.setFlat(True)
        imp_btn.clicked.connect(self._import_chat)
        v.addWidget(imp_btn)
        self.arch_toggle = QCheckBox("Show archived")
        self.arch_toggle.toggled.connect(self._toggle_archived)
        v.addWidget(self.arch_toggle)
        v.addWidget(self.search)
        self.del_btn = HoverButton("Delete selected", "outline", Radius.LG)
        self.del_btn.setObjectName("convDelete")
        self.del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.del_btn.setToolTip("Delete selected conversation(s)")
        self.del_btn.clicked.connect(self._delete_selected)
        v.addWidget(self.del_btn)

        self.list = QListWidget(); self.list.setObjectName("convList")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setItemDelegate(HistoryDelegate(self.list))
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self.open_chat)
        self.list.setAccessibleName("Conversations")
        self.list.installEventFilter(self)                  # Enter on a focused row opens it
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.chat_menu)
        v.addWidget(self.list, 1)

        self.empty = QLabel(); self.empty.setObjectName("convEmpty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter); self.empty.setWordWrap(True)
        v.addWidget(self.empty)

        QShortcut(QKeySequence("Ctrl+K"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Ctrl+Shift+O"), self, activated=self.chat_page.new_chat)
        self.fill()

    def _apply_theme(self):
        self.setStyleSheet(drawer_qss(self._side) + scrollbar_qss())
        lst = getattr(self, "list", None)                   # first call happens before the list exists
        if lst is not None:
            lst.viewport().update()                         # delegate paints from T.*
        for b in self.findChildren(HoverButton):
            b.update()

    def eventFilter(self, obj, ev):
        if obj is self.list and ev.type() == QEvent.Type.KeyPress and ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            it = self.list.currentItem()
            if it is not None:
                self.open_chat(it)
                return True
        return super().eventFilter(obj, ev)

    def _focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def _add_header(self, text: str):
        it = QListWidgetItem(text.upper())
        it.setFlags(Qt.ItemFlag.NoItemFlags)
        f = QFont(self.list.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() - 2)); f.setBold(True)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.0)
        it.setFont(f)
        it.setForeground(self.palette().mid())
        self.list.addItem(it)

    def _import_chat(self) -> None:
        """F3: import Markdown or JSONL chat export into the store."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Import conversation", "", "Chat exports (*.md *.jsonl *.txt);;All files (*)")
        if not path:
            return
        try:
            p = Path(path)
            if p.suffix.lower() in (".jsonl",):
                chat = import_chat_jsonl(p)
            else:
                chat = import_chat_markdown(p)
            if not chat.get("messages"):
                QMessageBox.warning(self, "Import", "No user/assistant messages found.")
                return
            Store.save(chat)
            self.chat_page.load_chat(chat)
            self.fill()
        except Exception as exc:
            QMessageBox.warning(self, "Import failed", str(exc))

    def _chat_to_text(self, c: dict) -> str:
        """Whole chat as readable text (role + body per message)."""
        lines = [f"# {c.get('title','Chat')}", ""]
        for m in c.get("messages", []):
            who = "You" if m.get("role") == "user" else "Rama"
            lines += [f"**{who}:**", str(m.get("text", "")), ""]
        return "\n".join(lines)

    def _copy_chat(self, cid: str) -> None:
        c = Store.load(cid)
        if c:
            QApplication.clipboard().setText(self._chat_to_text(c))

    def _copy_many(self, cids: list[str]) -> None:
        parts = []
        for cid in cids:
            c = Store.load(cid)
            if c:
                parts.append(self._chat_to_text(c))
        if parts:
            QApplication.clipboard().setText("\n\n---\n\n".join(parts))

    def _export_many(self, cids: list[str]) -> None:
        """Batch export selected chats to a directory (one .md each)."""
        d = QFileDialog.getExistingDirectory(self, "Export chats to folder")
        if not d:
            return
        n = 0
        for cid in cids:
            c = Store.load(cid)
            if not c:
                continue
            safe = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in (c.get("title") or cid))[:60].strip()
            Path(d, f"{safe or cid}.md").write_text(self._chat_to_text(c), "utf-8")
            n += 1
        QMessageBox.information(self, "Export", f"Exported {n} chat(s) to {d}")

    def _toggle_archived(self, on: bool) -> None:
        self._show_archived = on
        self.fill()

    def _platform_active(self) -> bool:
        pf = getattr(getattr(self.chat_page, "_platform", None), "user", None)
        return pf is not None

    def _fetch_platform_chats(self):
        """Async fetch of server-side conversations; re-fills on completion."""
        class _W(QThread):
            done = Signal(list)
            def __init__(self, pf):
                super().__init__()
                self._pf = pf
            def run(self):
                try:
                    self.done.emit(self._pf.conversations() or [])
                except Exception:
                    self.done.emit([])
        w = _W(self.chat_page._platform)
        w.done.connect(self._plat_chats_ready)
        w.finished.connect(w.deleteLater)
        self._plat_worker = w
        w.start()

    def _plat_chats_ready(self, rows):
        self._plat_chats = [{"id": f"plat_{c.get('id')}", "title": c.get("title") or "Chat",
                             "updated": (c.get("updatedAt") or 0) / 1000.0,
                             "pinned": bool(c.get("pinned")), "platform": True}
                            for c in rows]
        self._plat_loading = False
        self.fill()

    def fill(self):
        q = self.search.text().strip().lower()
        now = datetime.now()
        pf = getattr(self.chat_page, "_platform", None)
        if pf is not None and getattr(pf, "user", None):
            _now = time.time()
            if (not hasattr(self, "_plat_chats")
                    or _now - getattr(self, "_plat_last_fetch", 0) > 15):
                if not getattr(self, "_plat_loading", False):
                    self._plat_loading = True
                    self._plat_last_fetch = _now
                    self._fetch_platform_chats()
            all_chats = getattr(self, "_plat_chats", [])
            if q:
                chats = [c for c in all_chats if q in (c.get("title") or "").lower()]
            else:
                _show_arch = getattr(self, "_show_archived", False)
                chats = [c for c in all_chats
                         if (not c.get("archived") or c.get("pinned") or _show_arch)]
            self._render_chat_list(chats, now, q)
            return
        # title match OR content match (Store.search scans message text)
        all_chats = Store.list()
        if q:
            content_ids = {h["id"] for h in Store.search(q, 200)}
            chats = [c for c in all_chats
                     if q in (c["title"] or "").lower() or c["id"] in content_ids]
        else:
            # A7: archived chats hidden by default; "Show archived" reveals them
            _show_arch = getattr(self, "_show_archived", False)
            chats = [c for c in all_chats
                     if (not c.get("archived") or c.get("pinned") or _show_arch)]
        self._render_chat_list(chats, now, q)

    def _render_chat_list(self, chats, now, q):
        pinned = [c for c in chats if c.get("pinned")]
        rest = [c for c in chats if not c.get("pinned")]
        ordered = pinned + rest
        self.list.blockSignals(True)
        self.list.clear()
        current_id = self.chat_page.chat["id"]
        last = None
        _emitted_pinned_header = False
        for c in ordered:
            # A7: 'Pinned' header once, before the pinned group
            if c.get("pinned") and not _emitted_pinned_header:
                self._add_header("Pinned")
                _emitted_pinned_header = True
                last = "Pinned"
            d = _parse_ts(c.get("updated"))
            b = _bucket(d, now) if d else "Older"
            if not c.get("pinned") and b != last:
                self._add_header(b)
                last = b
            it = QListWidgetItem(c["title"] or "New chat")
            it.setData(Qt.ItemDataRole.UserRole, c["id"])
            it.setToolTip(c["title"] or "")
            self.list.addItem(it)
            if c["id"] == current_id:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        has = bool(chats)
        self.list.setVisible(has)
        self.empty.setVisible(not has)
        self.empty.setText("No chats match your search." if q else "No conversations yet.\nStart a new chat to begin.")

    def open_chat(self, item):
        cid = item.data(Qt.ItemDataRole.UserRole)
        if cid is None:
            return
        if cid.startswith("plat_"):
            self.chat_page.load_platform_conversation(cid[5:])
            return
        c = Store.load(cid)
        if c:
            self.chat_page.load_chat(c)

    def _selected_cids(self) -> list[str]:
        """All selected conversation ids (multi-select aware)."""
        cids = []
        for it in self.list.selectedItems():
            cid = it.data(Qt.ItemDataRole.UserRole)
            if cid:
                cids.append(cid)
        return cids or ([self.list.currentItem().data(Qt.ItemDataRole.UserRole)]
                        if self.list.currentItem() else [])

    def chat_menu(self, pos):
        """Right-click menu for a conversation. Rebuilt cleanly: opaque themed
        QMenu, actions collected first, single dispatch, refresh at the end."""
        it = self.list.itemAt(pos)
        if not it or it.data(Qt.ItemDataRole.UserRole) is None:
            return
        cid = it.data(Qt.ItemDataRole.UserRole)
        sel = self._selected_cids()
        c0 = Store.load(cid) or {}

        m = QMenu(self)
        # opaque themed surface — plain QMenu inherits the translucent
        # window and renders see-through/distorted on macOS; the stylesheet
        # alone isn't enough, the popup window must drop translucency too
        m.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        m.setStyleSheet(
            "QMenu { background: palette(window); color: palette(window-text);"
            " border: 1px solid palette(mid); border-radius: 10px; padding: 4px; }"
            "QMenu::item { padding: 5px 22px 5px 10px; border-radius: 6px; }"
            "QMenu::item:selected { background: palette(highlight);"
            " color: palette(highlighted-text); }"
            "QMenu::separator { height: 1px; background: palette(mid);"
            " margin: 4px 8px; }")
        m.ensurePolished()

        acts: dict[str, object] = {}
        def _add(key, label, *, separator_before=False):
            if separator_before:
                m.addSeparator()
            acts[key] = m.addAction(label)

        _add("select_all", "Select all")
        _add("clear_sel", "Clear selection")
        _add("rename", "Rename", separator_before=True)
        _add("pin", "Unpin" if c0.get("pinned") else "Pin")
        _add("archive", "Unarchive" if c0.get("archived") else "Archive")
        _add("private", "Make public" if c0.get("private") else "Make private")
        _add("export", "Export…")
        _add("copy", "Copy whole chat")
        _add("duplicate", "Duplicate")
        _add("delete", "Delete")
        if len(sel) > 1:
            _add("export_many", f"Export {len(sel)} chats…", separator_before=True)
            _add("copy_many", f"Copy {len(sel)} chats")
            _add("delete_many", f"Delete {len(sel)} chats…")

        chosen = m.exec(self.list.mapToGlobal(pos))
        key = next((k for k, a in acts.items() if a == chosen), None)
        if key is None:
            return

        if key == "select_all":
            self._select_all()
        elif key == "clear_sel":
            self.list.clearSelection()
        elif key == "pin":
            Store.set_flag(cid, "pinned", not c0.get("pinned"))
        elif key == "private":
            # H3: toggle encryption-at-rest flag on the chat
            c = Store.load(cid)
            if c is not None:
                c["private"] = not c.get("private", False)
                c["_dirty"] = {"private"}
                Store.save(c)
                if cid == self.chat_page.chat["id"]:
                    self.chat_page.chat["private"] = c["private"]
        elif key == "archive":
            new_archived = not c0.get("archived")
            Store.set_flag(cid, "archived", new_archived)
            # D10: c0 is the OLD state — new chat when ARCHIVING the open chat
            if new_archived and cid == self.chat_page.chat["id"]:
                self.chat_page.new_chat()
        elif key == "duplicate":
            import copy as _copy
            c = Store.load(cid)
            if c:
                b = _copy.deepcopy(c)
                b["id"] = uuid.uuid4().hex[:12]
                b["title"] = (c.get("title") or "Chat") + " (copy)"
                b["branched_from"] = cid
                Store.save(b)
        elif key == "export":
            self._export_chat(cid)
        elif key == "copy":
            self._copy_chat(cid)
        elif key == "rename":
            c = Store.load(cid)
            title, ok = QInputDialog.getText(self, "Rename chat", "Title:",
                                             text=c["title"] if c else "")
            if ok and title.strip() and c:
                c["title"] = title.strip()[:80]
                c["_dirty"] = {"title"}   # D-04: merge-preserve would revert it
                Store.save(c)
                if cid == self.chat_page.chat["id"]:
                    self.chat_page.chat["title"] = c["title"]
        elif key == "delete":
            self._delete_cids([cid])
            return
        elif key == "export_many":
            self._export_many(sel)
        elif key == "copy_many":
            self._copy_many(sel)
        elif key == "delete_many":
            self._delete_cids(sel)
            return
        self.fill()

    def _export_chat(self, cid: str) -> None:
        """D-d: format picker — JSON (full fidelity), Markdown, JSONL."""
        fmt, ok = QInputDialog.getItem(self, "Export format", "Format:",
                                       ["Markdown (.md)", "JSON (.json)", "JSONL (.jsonl)"], 0, False)
        if not ok:
            return
        ext = {"Markdown (.md)": "md", "JSON (.json)": "json", "JSONL (.jsonl)": "jsonl"}[fmt]
        path, _ = QFileDialog.getSaveFileName(self, "Export conversation", "", f"*.{ext}")
        if not path:
            return
        c = Store.export(cid)
        if ext == "json":
            Path(path).write_text(json.dumps(c, ensure_ascii=False, indent=2), "utf-8")
        elif ext == "jsonl":
            lines = [json.dumps({"role": m.get("role"), "content": m.get("text", "")},
                                ensure_ascii=False)
                     for m in c.get("messages", []) if m.get("text")]
            Path(path).write_text("\n".join(lines) + "\n", "utf-8")
        else:
            md = [f"# {c.get('title','Chat')}", ""]
            for m in c.get("messages", []):
                who = "**You**" if m.get("role") == "user" else "**Rama**"
                md.append(f"{who}:\n\n{m.get('text','')}")
                md.append("")
            Path(path).write_text("\n".join(md), "utf-8")

    def _delete_cids(self, cids: list[str]) -> None:
        """Delete one or more conversations (with confirm) and refresh."""
        if not cids:
            return
        n = len(cids)
        msg = ("Delete this conversation? This can't be undone."
               if n == 1 else f"Delete {n} conversations? This can't be undone.")
        r = QMessageBox.question(self, "Delete chat", msg,
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                 QMessageBox.StandardButton.No)
        if r != QMessageBox.StandardButton.Yes:
            return
        for cid in cids:
            try:
                Store.delete(cid)
            except Exception:
                pass
        cur = self.chat_page.chat.get("id")
        if cur in cids:
            self.chat_page.new_chat()
        self.fill()

    def _delete_selected(self) -> None:
        self._delete_cids(self._selected_cids())

    def _select_all(self) -> None:
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.selectAll()


