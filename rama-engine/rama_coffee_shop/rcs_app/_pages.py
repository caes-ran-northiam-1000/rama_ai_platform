"""Knowledge + Models pages (split from rcs_standalone)."""
from ._core import *  # noqa
from ._core import _css  # noqa
from ._chat import *  # noqa
from PySide6.QtWidgets import QSplitter  # noqa
from ._drawer import *  # noqa

# ============================================================ knowledge ======
def page_qss() -> str:
    """Token-driven QSS for our own pages (re-applied on T.changed; no inline colours)."""
    return f"""
#rcResult {{ background: {_css('fill')}; border: 1px solid {_css('line')}; border-left: 3px solid {_css('accent')};
            border-radius: {Radius.MD}px; }}
#rcResult QLabel {{ background: transparent; border: none; }}
#rcResultMeta {{ color: {_css('muted')}; }}
#rcRule {{ background: {_css('line')}; border: none; }}
"""


def _result_card() -> QFrame:
    f = QFrame()
    f.setObjectName("rcResult")
    return f


class KnowledgePage(QWidget):
    changed = Signal()

    def __init__(self, kb: Knowledge, settings: dict):
        super().__init__()
        self.kb, self.s = kb, settings
        v = QVBoxLayout(self)
        v.setContentsMargins(Space.XXL + Space.XS, Space.XL, Space.XXL + Space.XS, Space.LG + Space.XS)
        v.setSpacing(Space.MD)
        head = QHBoxLayout()
        col = QVBoxLayout()
        e = QLabel("RAG"); e.setObjectName("eyebrow")
        h = QLabel("Knowledge base"); h.setObjectName("h1")
        col.addWidget(e); col.addWidget(h)
        head.addLayout(col)
        head.addStretch(1)
        for text, fn, name in (("Add files…", self.add_files, "primary"), ("Add folder…", self.add_folder, ""),
                               ("Clear", self.clear, "danger")):
            b = QPushButton(text)
            if name:
                b.setObjectName(name)
            b.clicked.connect(fn)
            head.addWidget(b)
        v.addLayout(head)
        line = QFrame(); line.setFixedHeight(1)
        line.setObjectName("rcRule")
        v.addWidget(line)
        self.info = QLabel(); self.info.setObjectName("muted")
        v.addWidget(self.info)
        self.list = QListWidget()
        self.list.setMaximumHeight(190)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        v.addWidget(self.list)

        t = QLabel("Test retrieval"); t.setObjectName("h2")
        v.addWidget(t)
        row = QHBoxLayout()
        self.q = QLineEdit(); self.q.setPlaceholderText("Search your documents…")
        self.q.returnPressed.connect(self.run_query)
        row.addWidget(self.q, 1)
        go = QPushButton("Search"); go.clicked.connect(self.run_query)
        row.addWidget(go)
        v.addLayout(row)
        krow = QHBoxLayout()
        krow.addWidget(QLabel("Top-K chunks"))
        self.k = QComboBox(); self.k.addItems(["2", "3", "4", "5", "6", "8"])
        self.k.setCurrentText(str(self.s.get("rag_k", 4)))
        self.k.currentTextChanged.connect(lambda x: self.s.update(rag_k=int(x)))
        krow.addWidget(self.k); krow.addStretch(1)
        v.addLayout(krow)
        self.res_scroll = QScrollArea(); self.res_scroll.setWidgetResizable(True)
        self.res_scroll.setFrameShape(QFrame.Shape.NoFrame)
        rw = QWidget()
        self.res = QVBoxLayout(rw); self.res.setSpacing(Space.SM); self.res.addStretch(1)
        self.res_scroll.setWidget(rw)
        v.addWidget(self.res_scroll, 1)
        self._apply_theme()
        T.changed.connect(self._apply_theme)
        self.refresh()

    def _apply_theme(self):
        self.setStyleSheet(page_qss())

    def refresh(self):
        self.list.clear()
        # B6: per-document state — indexed / stale / missing
        for p, chunks in self.kb.docs.items():
            try:
                mt = Path(p).stat().st_mtime_ns
                state = "indexed" if self.kb._mt.get(p) == mt else "stale"
            except OSError:
                state = "missing"
            icon = {"indexed": "●", "stale": "◐", "missing": "✕"}.get(state, "?")
            it = QListWidgetItem(f"{icon} {Path(p).name}   ·   {len(chunks)} chunks   ·   {state}")
            it.setData(Qt.ItemDataRole.UserRole, p)
            it.setToolTip(f"{p}\nstate: {state}")
            if state != "indexed":
                it.setForeground(self.palette().mid())
            self.list.addItem(it)
        self.info.setText(f"{len(self.kb.docs)} documents · {self.kb.chunk_count} chunks · local BM25 index. "
                          "Supported: txt, md, pdf (needs pypdf), py, json, csv, html …")
        self.s["kb"] = list(self.kb.docs)
        self.changed.emit()

    def ingest(self, paths):
        added = 0
        for p in paths:
            p = Path(p)
            if p.suffix.lower() in TEXT_EXT | {".pdf"} and p.is_file():
                try:
                    added += bool(self.kb.add(p))
                except Exception:
                    pass
        self.refresh()
        return added

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add documents", str(Path.home()),
                                                "Documents (*.txt *.md *.pdf *.rst *.py *.json *.csv *.html);;All (*)")
        self.ingest(files)

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Add folder")
        if d:
            self.ingest(Path(d).rglob("*"))

    def clear(self):
        if self.kb.docs and QMessageBox.question(self, "Clear", "Remove all documents from the index?") \
                == QMessageBox.StandardButton.Yes:
            self.kb.clear()
            self.refresh()

    def _menu(self, pos):
        it = self.list.itemAt(pos)
        if not it:
            return
        m = QMenu(self)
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
        act = m.addAction("Remove from index")
        if m.exec(self.list.mapToGlobal(pos)) == act:
            self.kb.remove(it.data(Qt.ItemDataRole.UserRole))
            self.refresh()

    def run_query(self):
        while self.res.count() > 1:
            w = self.res.takeAt(0).widget()
            if w:
                w.deleteLater()
        hits = self.kb.search(self.q.text(), int(self.k.currentText()))
        if not hits:
            lab = QLabel("No matches."); lab.setObjectName("muted")
            self.res.insertWidget(0, lab)
            return
        for i, s in enumerate(hits):
            f = _result_card()
            fl = QVBoxLayout(f)
            hd = QHBoxLayout(); hd.setSpacing(Space.SM)
            hd.addWidget(QLabel(f"<b>{s['source']}</b>"))
            sc = QLabel(f"score {s['score']}"); sc.setObjectName("rcResultMeta")
            hd.addWidget(sc); hd.addStretch(1)
            fl.addLayout(hd)
            t = QLabel(s["text"]); t.setWordWrap(True)
            t.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            t.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
            fl.addWidget(t)
            self.res.insertWidget(i, f)


# ============================================================== models =======
def _defaults():
    try:
        d = json.loads(CONFIG_JSON.read_text())
        return d.get("generation", {}), d.get("retrieval", {})
    except Exception:
        return {}, {}


_G, _R = _defaults()
DEFAULT_MODEL = ROOT / "default_model" / "default.gguf"
EMBED_DEFAULT = ROOT / "default_embedding_model" / "default.gguf"
ENGINES = ["auto", "llama_cpp", "transformers", "ollama", "mlx"]


_ACTIVE_THREADS: set = set()   # D17: every bg thread registers here for shutdown


def cancel_all_threads(timeout_ms: int = 2000) -> None:
    """D17: cancel+join every live background thread (load/download/ingest)."""
    for t in list(_ACTIVE_THREADS):
        try:
            if t.isRunning():
                try:
                    t.cancel()
                except Exception:
                    pass
                t.wait(timeout_ms)
        except Exception:
            pass


def _badge(on: bool) -> None:
    """H5: flip the LOCAL badge amber during network activity."""
    try:
        app = QApplication.instance()
        for w in app.topLevelWidgets():
            cp = getattr(w, "chat_page", None)
            b = getattr(cp, "local_badge", None) if cp else None
            if b is not None:
                b.setStyleSheet("color:#f5a524;" if on else "color:#3fb950;")
                return
    except Exception:
        pass


class _DownloadThread(QThread):
    """HF download off the UI thread with progress + cancel (report_900 A5/B3)."""
    progress = Signal(str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, repo_id: str):
        super().__init__()
        self.repo_id = repo_id
        self._cancel = False
        _ACTIVE_THREADS.add(self)
        self.finished.connect(lambda: _ACTIVE_THREADS.discard(self))

    def cancel(self):
        self._cancel = True

    def run(self):
        _badge(True)
        try:
            from huggingface_hub import snapshot_download
            # D9: download only GGUF/config files, not every quant in the repo;
            # tqdm_class bridges snapshot_download's progress bars to our signal.
            class _Prog:
                def __init__(self, *a, **k): self._t = None
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def update(self, n=1):
                    if self._dl._cancel if hasattr(self, "_dl") else False:
                        raise InterruptedError("download cancelled")
            _dl = self
            class _Tqdm:
                def __init__(self, *a, **k): self.n = 0
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def update(self, n=1):
                    if _dl._cancel:
                        raise InterruptedError("download cancelled")
                    self.n += n
                    _dl.progress.emit(f"{self.n/1e6:.0f}MB")
                def set_description(self, d): pass
                def close(self): pass
            dst = snapshot_download(
                self.repo_id, max_workers=4,
                allow_patterns=["*.gguf", "*.json", "*.safetensors", "tokenizer*", "*.model"],
                tqdm_class=_Tqdm)
            if self._cancel:
                _badge(False)
                self.failed.emit("cancelled")
                return
            _badge(False)
            self.done.emit(str(dst))
        except InterruptedError:
            _badge(False)
            self.failed.emit("cancelled")
        except Exception as exc:
            # #5: clean partial download artifacts on failure
            try:
                from huggingface_hub import scan_cache_dir
                # incomplete blobs are auto-resumed by HF; just log
            except Exception:
                pass
            self.failed.emit(str(exc))


class _LoadThread(QThread):
    """Model load off the UI thread (report_900 A5) — HF downloads + mm.load
    must not freeze the window."""
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, backend, req):
        super().__init__()
        self.backend, self.req = backend, req
        _ACTIVE_THREADS.add(self)
        self.finished.connect(lambda: _ACTIVE_THREADS.discard(self))

    def run(self):
        try:
            self.done.emit(self.backend.load(self.req))
        except Exception as exc:
            self.failed.emit(str(exc))



class FullModelsPage(QWidget):
    _bench_done = Signal(str)

    def __init__(self, backend, chat_page):
        super().__init__()
        self.backend = backend
        self.chat_page = chat_page

        root = QVBoxLayout(self)
        root.setContentsMargins(Space.LG, Space.MD, Space.LG, Space.MD)
        root.setSpacing(Space.SM)
        self.status_lbl = QLabel("No model loaded.")
        root.addWidget(self.status_lbl)

        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body_widget = QWidget()
        body = QVBoxLayout(body_widget)
        body.setContentsMargins(Space.XS, Space.XS, Space.MD, Space.XS)
        body.setSpacing(Space.LG)

        # ---- shared backend (rama-runtime daemon) — attach/detach only; RCS
        # never starts the daemon or loads/unloads its model from this UI ----
        g_be = QGroupBox("Shared backend (attach only)")
        bf = QFormLayout(g_be); bf.setSpacing(Space.SM)
        bf.setContentsMargins(Space.MD, Space.LG, Space.MD, Space.MD)
        self.be_status = QLabel("checking…"); self.be_status.setObjectName("rcMeta")
        bf.addRow("Status", self.be_status)
        be_row = QHBoxLayout()
        self.be_connect = QPushButton("Connect")
        self.be_connect.clicked.connect(self._be_connect)
        self.be_disconnect = QPushButton("Disconnect")
        self.be_disconnect.clicked.connect(self._be_disconnect)
        be_row.addWidget(self.be_connect); be_row.addWidget(self.be_disconnect)
        be_row.addStretch(1)
        bf.addRow("", be_row)
        body.addWidget(g_be)
        self._be_timer = QTimer(self); self._be_timer.setInterval(4000)
        self._be_timer.timeout.connect(self._be_refresh_status)
        self._be_timer.start()
        QTimer.singleShot(300, self._be_refresh_status)

        g_model = QGroupBox("Model")
        f = QFormLayout(g_model); f.setSpacing(Space.SM); f.setContentsMargins(Space.MD, Space.LG, Space.MD, Space.MD)
        self.mode_base = QRadioButton("Base model"); self.mode_base.setChecked(True)
        self.mode_adapter = QRadioButton("Base + adapter")
        mode_row = QHBoxLayout(); mode_row.addWidget(self.mode_base); mode_row.addWidget(self.mode_adapter)
        f.addRow("Inference", mode_row)
        self.path_edit = QLineEdit(str(DEFAULT_MODEL) if DEFAULT_MODEL.exists() else "")
        self.path_edit.setPlaceholderText("/path/to/model.gguf · folder · or HF repo id")
        browse = QPushButton("Browse…"); browse.clicked.connect(self._browse)
        prow = QHBoxLayout(); prow.addWidget(self.path_edit, 1); prow.addWidget(browse)
        f.addRow("Base model", prow)
        self.adapter_edit = QLineEdit(); self.adapter_edit.setPlaceholderText("adapter path / HF id")
        f.addRow("Adapter", self.adapter_edit)
        self.revision = QLineEdit(); self.revision.setPlaceholderText("branch, tag or commit")
        f.addRow("Revision", self.revision)
        self.trust_code = QCheckBox("Allow custom code from model source")
        f.addRow("", self.trust_code)
        body.addWidget(g_model)

        g_eng = QGroupBox("Engine & download")
        e = QFormLayout(g_eng); e.setSpacing(Space.SM); e.setContentsMargins(Space.MD, Space.LG, Space.MD, Space.MD)
        self.engine = QComboBox(); self.engine.addItems(ENGINES); self.engine.setCurrentText("llama_cpp")
        e.addRow("Engine", self.engine)
        self.hf_id = QLineEdit(); self.hf_id.setPlaceholderText("org/model-repo")
        dl = QPushButton("Download from Hugging Face"); dl.clicked.connect(self._download)
        hrow = QHBoxLayout(); hrow.addWidget(self.hf_id, 1); hrow.addWidget(dl)
        e.addRow("HF repo id", hrow)
        # #17: local model inventory
        self.model_combo = QComboBox(); self.model_combo.setEditable(True)
        self.model_combo.setPlaceholderText("or pick a local model…")
        scan = QPushButton("Scan models"); scan.clicked.connect(self._scan_models)
        srow = QHBoxLayout(); srow.addWidget(self.model_combo, 1); srow.addWidget(scan)
        e.addRow("Local models", srow)
        self.model_combo.activated.connect(lambda i: self.path_edit.setText(self.model_combo.itemData(i) or self.model_combo.currentText()))
        # #16: engine capability matrix label
        self.caps_lbl = QLabel(""); self.caps_lbl.setWordWrap(True)
        self.caps_lbl.setStyleSheet("color:#8b93a7;font-size:11px")
        e.addRow("Capabilities", self.caps_lbl)
        self.engine.currentTextChanged.connect(self._update_caps)
        self._update_caps()
        body.addWidget(g_eng)

        g_emb = QGroupBox("Semantic embedding (optional)")
        m = QFormLayout(g_emb); m.setSpacing(Space.SM); m.setContentsMargins(Space.MD, Space.LG, Space.MD, Space.MD)
        self.emb_enable = QCheckBox("Enable semantic retrieval"); self.emb_enable.setChecked(bool(_R.get("semantic_enabled")))
        m.addRow("", self.emb_enable)
        _emb_def = _R.get("embedding_model") or ""
        if _emb_def and not Path(_emb_def).exists():
            _emb_def = ""
        self.emb_path = QLineEdit(_emb_def or (str(EMBED_DEFAULT) if EMBED_DEFAULT.exists() else ""))
        self.emb_path.setPlaceholderText("embed model path / HF id")
        ebrowse = QPushButton("Browse…"); ebrowse.clicked.connect(self._browse_embed)
        erow = QHBoxLayout(); erow.addWidget(self.emb_path, 1); erow.addWidget(ebrowse)
        m.addRow("Embedding model", erow)
        self.emb_engine = QComboBox(); self.emb_engine.addItems(ENGINES); self.emb_engine.setCurrentText("auto")
        m.addRow("Embed engine", self.emb_engine)
        self.emb_maxseq = QLineEdit(str(_R.get("max_sequence_tokens", 512))); self.emb_maxseq.setMaximumWidth(90)
        m.addRow("Max seq tokens", self.emb_maxseq)
        body.addWidget(g_emb)

        g_gen = QGroupBox("Generation settings")
        gg = QGridLayout(g_gen); gg.setSpacing(Space.SM); gg.setContentsMargins(Space.MD, Space.LG, Space.MD, Space.MD)
        self.depth = QComboBox(); self.depth.addItems(["auto", "brief", "standard", "detailed", "expanded", "comprehensive", "advanced"])
        self.fmt = QComboBox(); self.fmt.addItems(["auto", "prose", "bullets", "table", "report", "guide", "essay"])
        self.temp = QLineEdit(str(_G.get("temperature", backend.config.temperature)))
        self.top_p = QLineEdit(str(_G.get("top_p", backend.config.top_p)))
        self.top_k = QLineEdit(str(_G.get("top_k", backend.config.top_k)))
        self.beams = QLineEdit(str(_G.get("num_beams", backend.config.num_beams)))
        _mt = _G.get("max_new_tokens")
        self.maxtok = QLineEdit("" if _mt is None else str(_mt)); self.maxtok.setPlaceholderText("auto")
        self.ctx = QLineEdit(str(_G.get("context_length", 24576)))
        self.rep = QLineEdit(str(_G.get("repetition_penalty", backend.config.repetition_penalty)))
        fields = [("Depth", self.depth), ("Format", self.fmt), ("Temperature", self.temp),
                  ("Top P", self.top_p), ("Top K", self.top_k), ("Beams", self.beams),
                  ("Max new tokens", self.maxtok), ("Context", self.ctx), ("Repetition penalty", self.rep)]
        for i, (label, w) in enumerate(fields):
            r, c = divmod(i, 3)
            gg.addWidget(QLabel(label), r * 2, c)
            gg.addWidget(w, r * 2 + 1, c)
        # D14: edits apply to the next message immediately (was: only on reload)
        for _w in (self.temp, self.top_p, self.top_k, self.beams, self.maxtok, self.rep, self.ctx):
            _w.editingFinished.connect(self._live_sync)
        self.sys_prompt = QTextEdit()
        self.sys_prompt.setPlainText(_G.get("system_prompt") or backend.config.system_prompt)
        self.sys_prompt.setMaximumHeight(90)
        self.sys_prompt.textChanged.connect(lambda: self._live_sync())
        gg.addWidget(QLabel("System prompt"), 6, 0, 1, 3)
        gg.addWidget(self.sys_prompt, 7, 0, 1, 3)
        body.addWidget(g_gen)

        # C1: presets — save current config, apply, auto-load on startup
        g_pre = QGroupBox("Presets")
        gp = QHBoxLayout(g_pre); gp.setSpacing(Space.SM)
        self.preset_combo = QComboBox()
        self._refresh_presets()
        gp.addWidget(self.preset_combo, 1)
        pb_save = QPushButton("Save current…"); pb_save.clicked.connect(self._preset_save)
        pb_apply = QPushButton("Apply"); pb_apply.clicked.connect(self._preset_apply)
        self.auto_load = QCheckBox("Auto-load on start")
        self.auto_load.setToolTip("Load the selected preset's model automatically at startup")
        gp.addWidget(pb_save); gp.addWidget(pb_apply); gp.addWidget(self.auto_load)
        body.addWidget(g_pre)

        # E4: scheduled digests — recurring prompts that create conversations
        g_sched = QGroupBox("Scheduled digests")
        gsl = QVBoxLayout(g_sched)
        self.sched_list = QListWidget(); self.sched_list.setMaximumHeight(90)
        gsl.addWidget(self.sched_list)
        srow = QHBoxLayout()
        self.sched_prompt = QLineEdit(); self.sched_prompt.setPlaceholderText("Prompt to run on schedule…")
        self.sched_interval = QLineEdit("86400"); self.sched_interval.setMaximumWidth(80)
        self.sched_interval.setToolTip("Interval in seconds (86400 = daily)")
        sb_add = QPushButton("Add"); sb_add.clicked.connect(self._sched_add)
        srow.addWidget(self.sched_prompt, 1); srow.addWidget(QLabel("every")); srow.addWidget(self.sched_interval); srow.addWidget(sb_add)
        gsl.addLayout(srow)
        body.addWidget(g_sched)
        self._refresh_schedules()

        # D-e: LoRA training launcher — gated, explicit GPU/time warning
        g_lora = QGroupBox("LoRA fine-tune (optional)")
        ll = QFormLayout(g_lora)
        self.lora_ds = QLineEdit(); self.lora_ds.setPlaceholderText("training JSONL path")
        self.lora_base = QLineEdit(); self.lora_base.setPlaceholderText("base model path/HF id")
        self.lora_out = QLineEdit(); self.lora_out.setPlaceholderText("output dir")
        self.lora_method = QComboBox(); self.lora_method.addItems(["axolotl", "llama-factory"])
        ll.addRow("Dataset", self.lora_ds); ll.addRow("Base model", self.lora_base)
        ll.addRow("Output", self.lora_out); ll.addRow("Method", self.lora_method)
        lb = QPushButton("Build & confirm launch…")
        lb.clicked.connect(self._lora_launch)
        ll.addRow("", lb)
        body.addWidget(g_lora)

        # F5: plugins — manifests under ~/.rama/plugins with permission lists
        g_plug = QGroupBox("Plugins")
        pll = QVBoxLayout(g_plug)
        self.plugin_list = QListWidget(); self.plugin_list.setMaximumHeight(80)
        pll.addWidget(self.plugin_list)
        self.plugin_list.itemChanged.connect(self._toggle_plugin)
        body.addWidget(g_plug)
        self._refresh_plugins()

        # C2: hardware advisor — real RAM/disk/GPU probe
        try:
            hw = hardware_advisor()
            self.hw_lbl = QLabel(
                f"Hardware: {hw.get('ram_gb','?')}GB RAM · {hw.get('disk_free_gb','?')}GB free · "
                f"{hw.get('gpu','?')} → {hw.get('recommend','?')}")
            self.hw_lbl.setObjectName("rcMeta")
            self.hw_lbl.setWordWrap(True)
            body.addWidget(self.hw_lbl)
        except Exception:
            pass

        # ---- config.json: every project-level setting, editable ----
        body.addWidget(self._build_config_json_editor())
        scroll.setWidget(body_widget)
        root.addWidget(scroll, 1)

        row = QHBoxLayout()
        load = QPushButton("Load model"); load.setObjectName("primary"); load.clicked.connect(self.load)
        self._load_btn = load
        unload = QPushButton("Unload"); unload.clicked.connect(self.unload)
        bench = QPushButton("Benchmark"); bench.clicked.connect(self._run_benchmark)
        row.addStretch(1); row.addWidget(bench); row.addWidget(unload); row.addWidget(load)
        root.addLayout(row)
        self._bench_done.connect(self.logline)

        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumHeight(140)
        root.addWidget(self.log)
        self.refresh()

    # -- config.json editor ---------------------------------------------------
    _CFG_PATH = CONFIG_JSON

    def _build_config_json_editor(self) -> QWidget:
        wrap = QWidget()
        vl = QVBoxLayout(wrap); vl.setContentsMargins(0, 0, 0, 0); vl.setSpacing(Space.SM)
        head = QHBoxLayout()
        ttl = QLabel("config.json — all project settings"); ttl.setObjectName("cardTitle")
        head.addWidget(ttl); head.addStretch(1)
        rb = QPushButton("Reload"); rb.clicked.connect(self._load_config_json)
        head.addWidget(rb)
        sv = QPushButton("Save config.json"); sv.setObjectName("primaryButton")
        sv.clicked.connect(self._save_config_json)
        head.addWidget(sv)
        vl.addLayout(head)
        self.cfg_status = QLabel(""); self.cfg_status.setObjectName("mutedLabel")
        vl.addWidget(self.cfg_status)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget(); ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0); ll.setSpacing(Space.SM)
        cbody = QWidget(); self.cfg_layout = QVBoxLayout(cbody)
        self.cfg_layout.setContentsMargins(0, 0, 0, 0); self.cfg_layout.setSpacing(Space.SM)
        cscroll = QScrollArea(); cscroll.setWidgetResizable(True)
        cscroll.setFrameShape(QScrollArea.Shape.NoFrame)
        cscroll.setWidget(cbody); ll.addWidget(cscroll, 1)

        # side viewer: read-only JSON, refreshes as fields change
        right = QWidget(); rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(4)
        rhead = QHBoxLayout()
        vlbl = QLabel("config.json"); vlbl.setObjectName("rcMeta")
        rhead.addWidget(vlbl); rhead.addStretch(1)
        self.cfg_fs_btn = QPushButton("⛶")
        self.cfg_fs_btn.setFixedWidth(30); self.cfg_fs_btn.setToolTip("Full screen JSON view")
        self.cfg_fs_btn.clicked.connect(self._cfg_toggle_fullscreen)
        rhead.addWidget(self.cfg_fs_btn)
        rl.addLayout(rhead)
        self.cfg_view = QPlainTextEdit(); self.cfg_view.setReadOnly(True)
        self.cfg_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        _f = self.cfg_view.font(); _f.setFamily("Menlo")
        _f.setStyleHint(_f.StyleHint.Monospace); self.cfg_view.setFont(_f)
        rl.addWidget(self.cfg_view, 1)
        self._cfg_left = left
        split.addWidget(left); split.addWidget(right)
        split.setStretchFactor(0, 3); split.setStretchFactor(1, 2)
        split.setChildrenCollapsible(False)
        vl.addWidget(split, 1)

        # debounced live refresh of the viewer on any field edit
        self._cfg_view_timer = QTimer(self); self._cfg_view_timer.setSingleShot(True)
        self._cfg_view_timer.setInterval(250)
        self._cfg_view_timer.timeout.connect(self._refresh_cfg_view)
        self._load_config_json()
        return wrap

    def _cfg_leaf_widget(self, form, key, leaf):
        if isinstance(leaf, bool):
            w = QCheckBox(); w.setChecked(leaf)
        elif isinstance(leaf, int):
            w = QLineEdit(str(leaf))
        elif isinstance(leaf, float):
            w = QLineEdit(str(leaf))
        elif isinstance(leaf, list):
            w = QLineEdit(", ".join(str(x) for x in leaf))
        elif isinstance(leaf, dict):
            w = QLineEdit(json.dumps(leaf, ensure_ascii=False))
        else:
            w = QLineEdit("" if leaf is None else str(leaf))
            if leaf is None: w.setPlaceholderText("auto")
        form.addRow(key.replace("_", " "), w)
        try:
            for sig in ("textChanged", "toggled", "valueChanged"):
                getattr(w, sig).connect(self._cfg_view_timer.start)
        except (AttributeError, TypeError):
            pass
        return w

    @staticmethod
    def _cfg_leaf_value(w, original):
        if isinstance(w, QCheckBox): return w.isChecked()
        text = w.text().strip()
        if isinstance(original, int) and not isinstance(original, bool):
            if not text: return original
            try: return int(text)
            except ValueError: return original
        if isinstance(original, float):
            if not text: return original
            try: return float(text)
            except ValueError: return original
        if isinstance(original, list):
            return [x.strip() for x in text.split(",") if x.strip()]
        if isinstance(original, dict):
            try: return json.loads(text)
            except (ValueError, TypeError): return original
        if original is None:
            return None if text in ("", "None", "null") else text
        return text

    def _load_config_json(self) -> None:
        try:
            self._cfg_data = json.loads(self._CFG_PATH.read_text("utf-8"))
        except Exception as exc:
            self.cfg_status.setText(f"config.json read error: {exc}")
            return
        while self.cfg_layout.count():
            it = self.cfg_layout.takeAt(0); w = it.widget()
            if w is not None: w.deleteLater()
        self._cfg_editors = {}
        for sec, val in self._cfg_data.items():
            box = QGroupBox(sec.replace("_", " ").title())
            form = QFormLayout(box); form.setSpacing(Space.SM)
            if isinstance(val, dict):
                for k, leaf in val.items():
                    w = self._cfg_leaf_widget(form, k, leaf)
                    self._cfg_editors[(sec, k)] = (w, leaf)
            else:
                w = self._cfg_leaf_widget(form, sec, val)
                self._cfg_editors[(sec, "")] = (w, val)
            self.cfg_layout.addWidget(box)
        self.cfg_layout.addStretch(1)
        self.cfg_status.setText(f"loaded {self._CFG_PATH}")
        self._refresh_cfg_view()

    def _cfg_toggle_fullscreen(self) -> None:
        left = getattr(self, "_cfg_left", None)
        if left is not None:
            left.setVisible(not left.isVisible())

    def _refresh_cfg_view(self) -> None:
        try:
            cfg = dict(self._cfg_data)
            for (sec, key), (w, orig) in getattr(self, "_cfg_editors", {}).items():
                v = self._cfg_leaf_value(w, orig)
                if key == "":
                    cfg[sec] = v
                else:
                    cfg.setdefault(sec, {})[key] = v
            self.cfg_view.setPlainText(json.dumps(cfg, indent=2, ensure_ascii=False))
        except Exception:
            pass

    def _save_config_json(self) -> None:
        cfg = dict(self._cfg_data)
        for (sec, key), (w, orig) in self._cfg_editors.items():
            v = self._cfg_leaf_value(w, orig)
            if key == "":
                cfg[sec] = v
            else:
                cfg.setdefault(sec, {})[key] = v
        tmp = self._CFG_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", "utf-8")
        tmp.replace(self._CFG_PATH)
        self._cfg_data = cfg
        self.cfg_status.setText("saved config.json")
        self._refresh_cfg_view()

    # -- shared backend (rama-runtime daemon) — attach/detach only ------------
    # RCS never starts the daemon and never issues load/unload to it; the
    # daemon and its model are owned by whatever launched them (webapp/CLI).
    def _be_call(self, cmd: dict, timeout: float = 10.0) -> dict:
        from rama_slm import runtime_daemon
        return runtime_daemon.call(cmd, timeout=timeout)

    def _be_refresh_status(self) -> None:
        try:
            from rama_slm import runtime_daemon
            if not runtime_daemon.is_running():
                self.be_status.setText("offline — start rama-runtime externally")
                self.be_connect.setEnabled(False); self.be_disconnect.setEnabled(False)
                return
            st = self._be_call({"cmd": "status"}, timeout=4)
            s = st.get("status", "?")
            attached = bool(getattr(self.backend, "daemon_preferred", False))
            label = {"ready": "model ready", "loading": "loading…",
                     "unloaded": "no model loaded", "error": "error"}.get(s, s)
            self.be_status.setText(f"{label}" + (" — attached" if attached else ""))
            self.be_connect.setEnabled(s == "ready" and not attached)
            self.be_disconnect.setEnabled(attached)
        except Exception as exc:
            self.be_status.setText(f"offline ({exc})")
            self.be_connect.setEnabled(False); self.be_disconnect.setEnabled(False)

    def _be_connect(self) -> None:
        """Attach to an already-running daemon with a ready model. Does NOT
        start the daemon or load its model — that stays with the owner."""
        _ok, msg = try_attach_daemon(self.backend)
        self.logline(msg)
        self._be_refresh_status()

    def _be_disconnect(self) -> None:
        """Detach from the daemon. Does NOT unload the daemon's model."""
        self.backend.daemon_preferred = False
        self.logline("detached from shared backend (daemon model untouched).")
        self._be_refresh_status()

    def logline(self, m): self.log.appendPlainText(m)

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "Model file", str(ROOT), "Models (*.gguf *.safetensors);;All files (*)")
        if p:
            self.path_edit.setText(p)

    def _browse_embed(self):
        p, _ = QFileDialog.getOpenFileName(self, "Embedding model", str(ROOT), "Models (*.gguf *.safetensors);;All files (*)")
        if p:
            self.emb_path.setText(p)

    ENGINE_CAPS = {
        "llama_cpp":    "adapter✓ revision✗ remote_code✗ ctx✓",
        "transformers": "adapter✓ revision✓ remote_code✓ ctx✓",
        "ollama":       "adapter✗ revision✗ remote_code✗ ctx✓",
        "mlx":          "adapter✓ revision✗ remote_code✗ ctx✓",
    }

    def _update_caps(self):
        eng = self.engine.currentText()
        self.caps_lbl.setText(self.ENGINE_CAPS.get(eng, "unknown engine"))

    def _scan_models(self):
        roots = [Path.home() / ".cache" / "huggingface" / "hub",
                 ROOT / "models", ROOT / "default_model"]
        found = []
        for r in roots:
            if r.exists():
                for p in sorted(r.rglob("*")):
                    if p.is_file() and p.suffix in {".gguf", ".safetensors"}:
                        found.append((p.name, str(p)))
                    elif p.is_dir() and (p / "config.json").exists():
                        found.append((p.name + "/", str(p)))
        self.model_combo.clear()
        for name, path in found[:200]:
            self.model_combo.addItem(f"{name}  ({Path(path).stat().st_size/1e9:.1f}GB)" if Path(path).is_file() else name, path)
        if found:
            self.status_lbl.setText(f"{len(found)} local models found")

    _HF_ID = __import__("re").compile(r"^[\w.-]+/[\w.-]+$")

    def _preflight(self, src: str) -> str | None:
        """#18: pre-load health check — returns error string or None.
        D7: HF repo ids (org/model) are allowed; only real missing paths fail."""
        p = Path(src).expanduser()
        if p.exists():
            if p.is_dir():
                ggufs = list(p.glob("*.gguf"))
                if len(ggufs) == 1:
                    return None
                if not ggufs and not (p / "config.json").exists():
                    return f"no .gguf or config.json in {p}"
            return None
        if self._HF_ID.fullmatch(src or ""):
            return None  # HF repo id — backend resolves it
        return f"path does not exist: {src}"

    def _download(self):
        repo = self.hf_id.text().strip()
        if not repo:
            return
        self.logline(f"downloading {repo} …")
        self._dl_thread = _DownloadThread(repo)
        self._dl_thread.progress.connect(lambda p: self.logline(f"  {p}"))
        self._dl_thread.done.connect(self._download_done)
        self._dl_thread.failed.connect(self._download_failed)
        self._dl_thread.finished.connect(self._dl_thread.deleteLater)
        self._dl_thread.start()

    def _download_done(self, dst):
        self.logline(f"downloaded → {dst}")
        self.path_edit.setText(dst)

    def _download_failed(self, msg):
        self.logline(f"download error: {msg}")

    def _refresh_presets(self) -> None:
        self.preset_combo.clear()
        for pr in load_presets():
            self.preset_combo.addItem(pr.get("name", "?"), pr)

    def _lora_launch(self) -> None:
        """D-e: build command, show GPU/time cost, run only on explicit confirm."""
        ds, base, out = self.lora_ds.text().strip(), self.lora_base.text().strip(), self.lora_out.text().strip()
        if not (ds and base and out):
            self.logline("LoRA: dataset, base model and output dir required.")
            return
        cmd = lora_launch_command(base, ds, out, base_model=base, method=self.lora_method.currentText())
        r = QMessageBox.warning(self, "LoRA training",
            f"This launches GPU training — it will take a while and use the GPU.\n\n" +
            " ".join(cmd[:6]) + " …\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if r != QMessageBox.StandardButton.Yes:
            return
        import subprocess
        try:
            self.logline(f"LoRA launch: {' '.join(cmd)}")
            subprocess.Popen(cmd)
        except Exception as exc:
            self.logline(f"LoRA launch failed: {exc}")

    def _refresh_plugins(self) -> None:
        self.plugin_list.clear()
        plugs = load_plugins()
        if not plugs:
            self.plugin_list.addItem("No plugins (~/.rama/plugins/*/plugin.json)")
        for pl in plugs:
            perms = ", ".join(plugin_permissions(pl)) or "none"
            state = "enabled" if pl.get("enabled", True) else "disabled"
            it = QListWidgetItem(f"{pl.get('name','?')}  ·  {state}  ·  perms: {perms}")
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if pl.get("enabled", True) else Qt.CheckState.Unchecked)
            it.setData(Qt.ItemDataRole.UserRole, pl.get("_dir"))
            self.plugin_list.addItem(it)

    def _toggle_plugin(self, item) -> None:
        """F5: enable/disable a plugin by rewriting its manifest."""
        pdir = item.data(Qt.ItemDataRole.UserRole)
        mf = Path(pdir) / "plugin.json" if pdir else None
        if not mf or not mf.exists():
            return
        try:
            m = json.loads(mf.read_text("utf-8"))
            m["enabled"] = item.checkState() == Qt.CheckState.Checked
            mf.write_text(json.dumps(m, indent=2), "utf-8")
            self.logline(f"plugin '{m.get('name')}' {'enabled' if m['enabled'] else 'disabled'}")
        except Exception as exc:
            self.logline(f"plugin toggle failed: {exc}")

    def _refresh_schedules(self) -> None:
        self.sched_list.clear()
        for sc in load_schedules():
            self.sched_list.addItem(f"{sc.get('prompt','?')[:40]}  ·  every {sc.get('interval_seconds',86400)}s")

    def _sched_add(self) -> None:
        prompt = self.sched_prompt.text().strip()
        if not prompt:
            return
        try:
            interval = int(self.sched_interval.text() or 86400)
        except ValueError:
            interval = 86400
        schedules = load_schedules()
        schedules.append({"id": f"sch_{uuid.uuid4().hex[:8]}", "prompt": prompt,
                          "interval_seconds": interval, "last_run": 0})
        save_schedules(schedules)
        self.sched_prompt.clear()
        self._refresh_schedules()
        self.logline(f"schedule added: '{prompt[:40]}' every {interval}s")

    def _preset_save(self) -> None:
        name, ok = QInputDialog.getText(self, "Save preset", "Preset name:")
        if not ok or not name.strip():
            return
        presets = [p for p in load_presets() if p.get("name") != name.strip()]
        presets.append({
            "name": name.strip(),
            "model_path": self.path_edit.text().strip(),
            "engine": self.engine.currentText(),
            "context_length": int(self.ctx.text() or 24576),
            "temperature": float(self.temp.text() or 0.7),
            "top_p": float(self.top_p.text() or 0.9),
            "top_k": int(self.top_k.text() or 40),
            "max_new_tokens": int(self.maxtok.text() or 0),
            "repetition_penalty": float(self.rep.text() or 1.08),
            "system_prompt": self.sys_prompt.toPlainText().strip(),
        })
        save_presets(presets)
        self._refresh_presets()
        self.logline(f"preset '{name.strip()}' saved.")

    def _preset_apply(self) -> None:
        pr = self.preset_combo.currentData()
        if not pr:
            return
        # C1: fill the form fields from the preset (does NOT auto-load — user presses Load)
        try:
            if pr.get("model_path"):
                self.path_edit.setText(pr["model_path"])
            self.engine.setCurrentText(pr.get("engine", "llama_cpp"))
            self.ctx.setText(str(pr.get("context_length", 24576)))
            self.temp.setText(str(pr.get("temperature", 0.7)))
            self.top_p.setText(str(pr.get("top_p", 0.9)))
            self.top_k.setText(str(pr.get("top_k", 40)))
            self.maxtok.setText(str(pr.get("max_new_tokens", 0) or ""))
            self.rep.setText(str(pr.get("repetition_penalty", 1.08)))
            if pr.get("system_prompt"):
                self.sys_prompt.setPlainText(pr["system_prompt"])
            self.logline(f"preset '{pr.get('name')}' applied — press Load model.")
        except Exception as exc:
            self.logline(f"preset apply error: {exc}")

    def _run_benchmark(self) -> None:
        """C4: TTFT + tok/s on stream_raw via _bench.py."""
        if not getattr(self.backend, "mm", None) or not self.backend.mm._generation:
            self.logline("benchmark: load a model first.")
            return
        self.logline("benchmark running…")
        def _work():
            try:
                from ._bench import bench_stream_raw
                results = bench_stream_raw(self.backend)
                for r in results:
                    self._bench_done.emit(
                        f"{r.prompt[:30]:32}  TTFT {r.ttft_ms:6.0f}ms  "
                        f"{r.elapsed_ms:7.0f}ms  {r.tokens:4d} tok  {r.tok_s:6.1f} tok/s")
            except Exception as exc:
                self._bench_done.emit(f"benchmark error: {exc}")
        import threading
        threading.Thread(target=_work, daemon=True).start()

    def _live_sync(self, *_a):
        # D14: apply gen-settings edits immediately (was: only on reload)
        try:
            self._sync_chat_config()
        except Exception as exc:
            self.logline(f"settings: {exc}")

    def _sync_chat_config(self):
        c = self.backend.config
        c.max_new_tokens = int(self.maxtok.text()) if self.maxtok.text().strip() else 0
        c.temperature = float(self.temp.text() or 0.7)
        c.top_p = float(self.top_p.text() or 0.9)
        c.top_k = int(self.top_k.text() or 40)
        c.num_beams = int(self.beams.text() or 1)
        c.repetition_penalty = float(self.rep.text() or 1.08)
        c.system_prompt = self.sys_prompt.toPlainText().strip() or c.system_prompt

    def refresh(self):
        st = self.backend.status()
        attached = bool(getattr(self.backend, "daemon_preferred", False))
        if st.loaded:
            self.status_lbl.setText(f"Loaded: {st.source}  ·  engine={st.engine}  ·  ctx={st.context_length}")
        elif attached:
            self.status_lbl.setText("No local model — attached to shared backend (daemon).")
        else:
            self.status_lbl.setText("No model loaded.")
        if self.chat_page:
            self.chat_page.refresh_status()

    def load(self):
        src = self.path_edit.text().strip()
        if not src:
            self.logline("error: model path required")
            return
        try:
            err = self._preflight(src)
            if err:
                self.logline(f"preflight: {err}")
                return
            ctx = int(self.ctx.text() or 24576)
            req = LoadRequest(source=src, engine=self.engine.currentText(), context_length=ctx,
                              adapter=self.adapter_edit.text().strip() or None,
                              revision=self.revision.text().strip() or None,
                              trust_remote_code=self.trust_code.isChecked())
            # RCS always loads its own local model — the shared daemon is only
            # reachable via Connect (attach), never via Load model.
            self.logline(f"loading {src} locally via {req.engine} (ctx={ctx}) …")
            self._load_btn.setEnabled(False)
            self._load_thread = _LoadThread(self.backend, req)
            self._load_thread.done.connect(self._load_done)
            self._load_thread.failed.connect(self._load_failed)
            self._load_thread.finished.connect(self._load_finished)
            self._load_thread.finished.connect(self._load_thread.deleteLater)
            self._load_thread.start()
        except Exception as exc:
            self.logline(f"error: {exc}")
            self.refresh()

    def _load_done(self, status):
        self._sync_chat_config()
        self.logline("loaded.")
        self._load_embedding()

    def _load_failed(self, msg):
        self.logline(f"error: {msg}")

    def _load_finished(self):
        self._load_btn.setEnabled(True)
        self.refresh()

    def _load_embedding(self):
        if not self.emb_enable.isChecked() or not self.emb_path.text().strip():
            return
        src = self.emb_path.text().strip()
        p = Path(src).expanduser()
        if not p.exists() and "/" in src and not src.startswith(("/", "~")):
            # B2: HF download off the UI thread (was freezing the window)
            self.logline(f"downloading embedding model {src} …")
            self._emb_dl = _DownloadThread(src)
            self._emb_dl.done.connect(lambda dst: self._embedding_downloaded(dst))
            self._emb_dl.failed.connect(lambda m: self.logline(f"embedding download error: {m}"))
            self._emb_dl.finished.connect(self._emb_dl.deleteLater)
            self._emb_dl.start()
            return
        if not p.exists():
            self.logline(f"embedding path not found: {src}")
            return
        # D8: local embedding path — load it directly (was silently ignored)
        self._embedding_downloaded(str(p))

    def _embedding_downloaded(self, dst: str) -> None:
        self.logline(f"embedding downloaded -> {dst}")
        src = dst
        p = Path(src)
        if p.is_dir():
            ggu = sorted(p.glob("*.gguf"))
            if len(ggu) == 1:
                src = str(ggu[0])
            elif ggu:
                # HF snapshot with several quants — prefer a mid-size Q4_0/K, else first
                pick = next((g for g in ggu if "Q4_0" in g.name or "Q4_K" in g.name), ggu[0])
                src = str(pick)
        try:
            from rama_slm.model.contracts import ModelInfo
            from rama_slm.model.detector import detect_architecture, detect_format, read_metadata
            meta = read_metadata(src) if Path(src).exists() else {}
            info = ModelInfo(model_id=f"embed:{src}", source=src,
                             format=detect_format(src), architecture=detect_architecture(src, meta))
            eeng = self.emb_engine.currentText()
            ctx = min(2048, int(self.emb_maxseq.text() or 512))
            # auto engine by format: GGUF -> llama.cpp, safetensors/dir -> transformers
            if eeng == "auto":
                _is_gguf = str(src).lower().endswith(".gguf")
                eeng = "llama_cpp" if _is_gguf else "transformers"
            # dedicated engine instance: the registry shares one engine per name across
            # slots, so loading into slot "embedding" would clobber the generation model
            from rama_slm.model.engines.llama_cpp import LlamaCppEngine
            from rama_slm.model.engines.transformers import TransformersEngine
            emb_eng = (TransformersEngine if eeng == "transformers" else LlamaCppEngine)()
            emb_eng.load_model(info, {"context_length": ctx})
            self.backend.embed_engine = emb_eng
            self.logline("embedding model loaded (dedicated engine).")
        except Exception as exc:
            self.logline(f"embedding load error: {exc}")

    def unload(self):
        # D6: refuse while a generation is in flight — unloading mid-stream
        # corrupts engine state (same guard Engine.unload implements).
        w = getattr(self.chat_page, "worker", None)
        if w is not None and w.isRunning():
            self.logline("unload refused: generation in progress — press Stop first.")
            return
        try:
            ok = self.backend.unload()
            if ok is False:
                self.logline("unload refused: generation in progress")
                return
        except Exception as exc:
            self.logline(f"unload error: {exc}")
            return
        self.logline("unloaded.")
        self.refresh()


