"""RBSM — Rama Backend Stats & Manager.

Unified admin console on rama_shell_v5: one window, every monitor function —
overview stats, live requests + trace waterfall, sessions, API keys, activity,
cost/token accounting, quality/eval signals, alerting rules, deploy state and
audit trail — all driven by /api/admin/monitor + /api/admin endpoints.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import rama_shell_v5  # noqa: F401
except ImportError:
    _c = Path(__file__).resolve().parents[3] / "one_wireframe"
    if _c.is_dir() and str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QSpinBox, QTableWidget,
    QTableWidgetItem, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from rama_shell_v5 import WidgetShell

from .client import AdminClient, ApiError
from .costing import default_rates_path, load_rates, request_cost

BASE = os.environ.get("RBSM_BASE", "http://127.0.0.1:8798")
ROOT = Path(__file__).resolve().parents[3]
DAEMON_SOCK = ROOT / "runtime" / "rama-runtime.sock"
_SETTINGS = QSettings("Rama", "Rbsm")


def daemon_call(cmd: dict, timeout: float = 10.0) -> dict:
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    try:
        s.connect(str(DAEMON_SOCK))
        s.sendall((json.dumps(cmd, ensure_ascii=False) + "\n").encode())
        buf = b""
        while b"\n" not in buf and len(buf) < 4 * 1024 * 1024:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.split(b"\n", 1)[0].decode() or "{}")
    finally:
        s.close()


def daemon_up() -> bool:
    try:
        return DAEMON_SOCK.exists() and bool(daemon_call({"cmd": "ping"}, 2).get("ok", True))
    except Exception:
        return False


class _Done(QObject):
    sig = Signal(object)


def run_bg(fn, on_done):
    """Run fn() on a daemon thread; on_done(result-or-exception) on the GUI thread."""
    done = _Done()
    done.sig.connect(on_done)

    def work():
        try:
            res = fn()
        except Exception as exc:  # noqa: BLE001
            res = exc
        done.sig.emit(res)

    threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _fmt_uptime(s: float) -> str:
    s = int(s or 0)
    d, s = divmod(s, 86400); h, s = divmod(s, 3600); m, s = divmod(s, 60)
    return f"{d}d {h}h {m}m" if d else f"{h}h {m}m {s}s" if h else f"{m}m {s}s"


def _tbl(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    return t


# ---------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------

class _Page(QWidget):
    """Base page: owns a client + a poll timer; subclasses implement render.

    NEEDS: subset of snapshot parts this page actually uses (None = all).
    """

    NEEDS = None
    POLL_MS = 2000

    def __init__(self, client: AdminClient, title: str):
        super().__init__()
        self.client = client
        self._snap: dict = {}
        self._paused = False
        self._auto_paused = False
        self._visible = False
        lay = QVBoxLayout(self); lay.setContentsMargins(12, 12, 12, 12)
        head_row = QHBoxLayout()
        self.head = QLabel(title)
        self.head.setStyleSheet("font-size: 16px; font-weight: 700;")
        head_row.addWidget(self.head); head_row.addStretch(1)
        self.pause_btn = QPushButton("⏸ Pause")
        self.pause_btn.setCheckable(True)
        self.pause_btn.setFixedWidth(90)
        self.pause_btn.setToolTip("Pause live polling on this tab")
        self.pause_btn.toggled.connect(self._on_pause_toggled)
        head_row.addWidget(self.pause_btn)
        lay.addLayout(head_row)
        self.body = QWidget(); self._body_lay = QVBoxLayout(self.body)
        self._body_lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.body, 1)
        self.timer = QTimer(self); self.timer.setInterval(self.POLL_MS)
        self.timer.timeout.connect(self.refresh)

    # -- lifecycle ------------------------------------------------------------
    def start(self):
        self._visible = True
        self._apply_timer()

    def stop(self):
        self._visible = False
        self.timer.stop()

    def set_poll_ms(self, ms: int):
        self.timer.setInterval(int(ms))

    def set_paused(self, paused: bool, auto: bool = False):
        self._paused = paused
        self._auto_paused = auto and paused
        self.pause_btn.setChecked(paused)
        self.pause_btn.setText("▶ Resume" if paused else "⏸ Pause")
        self._apply_timer()

    def pause_auto(self, on: bool):
        """Window blur/focus: pause only if the user hasn't paused manually."""
        if on and not self._paused:
            self.set_paused(True, auto=True)
        elif not on and self._auto_paused:
            self.set_paused(False)

    def _on_pause_toggled(self, checked: bool):
        self.set_paused(checked)

    def _apply_timer(self):
        if self._visible and not self._paused:
            self.timer.start()
        else:
            self.timer.stop()

    # -- data -----------------------------------------------------------------
    def refresh(self):
        try:
            snap = self.client.snapshot(limit=80, parts=self.NEEDS)
            self._snap = snap
            self.render(snap)
        except ApiError as e:
            self.render_error(str(e))
        except Exception as e:  # noqa: BLE001
            self.render_error(str(e))

    def render(self, snap: dict): raise NotImplementedError

    def render_error(self, msg: str):
        self.clear_body()
        lbl = QLabel(msg); lbl.setStyleSheet("color:#ff6b6b;")
        self._body_lay.addWidget(lbl)

    def clear_body(self):
        while self._body_lay.count():
            item = self._body_lay.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()


def _kv_table(rows: list[tuple[str, str]]) -> QTableWidget:
    t = _tbl(["Metric", "Value"])
    t.setRowCount(len(rows))
    for i, (k, v) in enumerate(rows):
        t.setItem(i, 0, QTableWidgetItem(k)); t.setItem(i, 1, QTableWidgetItem(str(v)))
    t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    return t


def _fill_table(t: QTableWidget, rows: list[list]):
    t.setUpdatesEnabled(False)
    t.setRowCount(len(rows))
    for i, vals in enumerate(rows):
        for j, v in enumerate(vals):
            t.setItem(i, j, QTableWidgetItem(str(v)))
    t.setUpdatesEnabled(True)


def _err_rate(snap: dict) -> float:
    reqs = snap.get("requests", [])
    if not reqs: return 0.0
    bad = sum(1 for r in reqs if (r.get("status") or 0) >= 500)
    return bad / len(reqs) * 100


class OverviewPage(_Page):
    NEEDS = ("overview",)

    def __init__(self, c): super().__init__(c, "Overview — live platform stats")

    def render(self, snap):
        self.clear_body()
        ov = snap.get("overview", {})
        model = ov.get("model", {}); counts = ov.get("counts", {}); m = ov.get("metrics", {})
        rows = [
            ("Version", ov.get("version")), ("Uptime", _fmt_uptime(ov.get("uptime_s"))),
            ("Model", f"{model.get('model') or '—'} ({model.get('backend','?')})"),
            ("Model loaded", "yes" if model.get("loaded") else "no"),
            ("Queue depth", model.get("queue")),
            ("Active generations", ov.get("active_generations")),
            ("Background tasks", ov.get("background_tasks")),
            ("Users", counts.get("users")), ("Active API keys", counts.get("active_api_keys")),
            ("Knowledge docs", (counts.get("knowledge") or {}).get("documents",
                              (counts.get("knowledge") or {}).get("total","—"))),
            ("Requests (24h)", m.get("requests", m.get("total","—"))),
            ("Tokens (24h)", m.get("tokens", "—")),
            ("Avg generation", f"{m.get('avg_generation','—')} ms" if m.get("avg_generation") else "—"),
            ("Model error", model.get("last_error") or "none"),
        ]
        self._body_lay.addWidget(_kv_table(rows))


class RequestsPage(_Page):
    """Live request table + click for span waterfall."""
    NEEDS = ("requests", "active")

    def __init__(self, c):
        super().__init__(c, "Requests — live feed & trace")
        # active generations + cancel (legacy feature)
        act_row = QHBoxLayout()
        self.act_list = QListWidget(); self.act_list.setMaximumHeight(80)
        act_row.addWidget(QLabel("Active:")); act_row.addWidget(self.act_list, 1)
        self.cancel_btn = QPushButton("Cancel selected")
        self.cancel_btn.clicked.connect(self._cancel)
        act_row.addWidget(self.cancel_btn)
        self.act_status = QLabel("")
        self._body_lay.addLayout(act_row)
        self.act_status.setStyleSheet("color:#8b93a5;"); self._body_lay.addWidget(self.act_status)
        filt = QHBoxLayout(); filt.addWidget(QLabel("Filter:"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("path, user, status…")
        self.filter_edit.textChanged.connect(lambda _t: self._apply_filter())
        filt.addWidget(self.filter_edit, 1); self._body_lay.addLayout(filt)
        self.table = _tbl(["ID", "User", "Path", "Method", "Status", "ms", "Tokens", "When"])
        self.table.itemSelectionChanged.connect(self._show_trace)
        self._body_lay.addWidget(self.table)
        self._body_lay.addWidget(QLabel("Span waterfall"))
        self.trace = QTextEdit(); self.trace.setReadOnly(True)
        self.trace.setMaximumHeight(260)
        self._body_lay.addWidget(self.trace)
        self._reqs: list[dict] = []
        self._sig = None

    def _cancel(self):
        item = self.act_list.currentItem()
        if not item:
            self.act_status.setText("select an active generation"); return
        rid = item.data(Qt.ItemDataRole.UserRole)
        try:
            self.client.post(f"/api/admin/monitor/requests/{rid}/cancel")
            self.act_status.setText(f"cancel requested: {rid}")
        except ApiError as e:
            self.act_status.setText(f"cancel failed: {e}")

    @staticmethod
    def _req_id(r, i):
        return r.get("id") or r.get("request_id") or i

    def _signature(self, reqs, active):
        return (
            tuple((self._req_id(r, i), r.get("status"), r.get("latency_ms")
                   or r.get("duration_ms"), r.get("ts") or r.get("created_at"),
                   (r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0))
                  for i, r in enumerate(reqs)),
            tuple(a.get("request_id") for a in active),
        )

    def render(self, snap):
        reqs = snap.get("requests", [])
        active = snap.get("active", [])
        sig = self._signature(reqs, active)
        if sig == self._sig:
            return
        self._sig = sig
        self._reqs = reqs
        # remember selection by request id so it survives the rebuild
        sel_id = None
        row = self.table.currentRow()
        if 0 <= row < len(self._reqs):
            sel_id = self._req_id(self._reqs[row], row)
        # active generations list (legacy)
        self.act_list.clear()
        for a in active:
            it = QListWidgetItem(f"{a.get('request_id')}  user={a.get('user_id')}")
            it.setData(Qt.ItemDataRole.UserRole, a.get("request_id"))
            self.act_list.addItem(it)
        rows = []
        for i, r in enumerate(reqs):
            tok = (r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0)
            rows.append([
                self._req_id(r, i),
                r.get("username") or r.get("user_id") or "—",
                r.get("path") or r.get("route") or "—",
                r.get("method") or "—", r.get("status") or "—",
                r.get("latency_ms") or r.get("duration_ms") or "—",
                tok or "—",
                r.get("ts") or r.get("created_at") or "—",
            ])
        _fill_table(self.table, rows)
        self._apply_filter()
        if sel_id is not None:
            for i, r in enumerate(reqs):
                if self._req_id(r, i) == sel_id:
                    self.table.selectRow(i)
                    break

    def _apply_filter(self):
        text = self.filter_edit.text().strip().lower()
        for row in range(self.table.rowCount()):
            hide = False
            if text:
                hide = not any(
                    text in (self.table.item(row, c).text().lower()
                             if self.table.item(row, c) else "")
                    for c in range(self.table.columnCount()))
            self.table.setRowHidden(row, hide)

    def _show_trace(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._reqs): return
        r = self._reqs[row]
        data_row = row
        # stage_ms arrives as a JSON string of timings — parse defensively
        stages = r.get("stage_ms") or {}
        if isinstance(stages, str):
            try: stages = json.loads(stages)
            except Exception: stages = {}
        total = float(r.get("latency_ms") or r.get("duration_ms")
                      or r.get("generation_ms") or 1)
        ptok = r.get("prompt_tokens") or 0
        ctok = r.get("completion_tokens") or 0
        lines = [
            f"request {self._req_id(r, data_row)}",
            f"  user:    {r.get('username') or r.get('user_id') or '—'}",
            f"  route:   {r.get('method','')} {r.get('path') or r.get('route','')}",
            f"  status:  {r.get('status') or '—'}",
            f"  latency: {total:.0f} ms",
            f"  tokens:  {ptok} prompt + {ctok} completion",
            f"  when:    {r.get('ts') or r.get('created_at') or '—'}",
            "",
        ]
        for k in ("model", "key_name", "api_key", "ip", "user_agent"):
            if r.get(k):
                lines.append(f"  {k}: {r[k]}")
        if lines[-1] == "":
            lines.pop()
        lines.append("")
        if isinstance(stages, dict) and stages:
            lines.append("span waterfall:")
            for k, v in sorted(stages.items(), key=lambda kv: -(kv[1] or 0)):
                pct = (v or 0) / total * 100 if total else 0
                lines.append(f"{'█' * int(pct/2):<50} {k:<24} {v:>7.0f} ms  {pct:5.1f}%")
        else:
            lines.append("span waterfall:")
            lines.append(f"{'█' * 50} {'end-to-end':<24} {total:>7.0f} ms  100.0%")
            lines.append("(stage_ms not recorded for this request)")
        self.trace.setPlainText("\n".join(lines))


class SessionsPage(_Page):
    NEEDS = ("sessions",)

    def __init__(self, c):
        super().__init__(c, "Sessions — active logins")
        btns = QHBoxLayout()
        self.kick_btn = QPushButton("Kick selected (revoke sessions + keys)")
        self.kick_btn.clicked.connect(self._kick)
        btns.addWidget(self.kick_btn); btns.addStretch(1)
        self._body_lay.addLayout(btns)
        self.table = _tbl(["User", "Session", "Created", "Expires"])
        self._body_lay.addWidget(self.table)
        self.status = QLabel(""); self.status.setStyleSheet("color:#8b93a5;")
        self._body_lay.addWidget(self.status)
        self._sig = None

    def _sel(self):
        row = self.table.currentRow()
        it = self.table.item(row, 0) if row >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _kick(self):
        uid = self._sel()
        if uid is None:
            self.status.setText("select a session row first"); return
        try:
            r = self.client.post("/api/admin/monitor/kick", {"user_id": uid})
            name = self.table.item(self.table.currentRow(), 0).text()
            self.status.setText(
                f"kicked {name}: "
                f"{r.get('sessions_removed','?')} sessions, {r.get('keys_revoked','?')} keys revoked")
        except ApiError as e:
            self.status.setText(f"kick failed: {e}")

    def render(self, snap):
        sess = snap.get("sessions", [])
        sig = tuple((s.get("user_id"), s.get("session_id"), s.get("expires_at"))
                    for s in sess)
        if sig == self._sig:
            return
        self._sig = sig
        sel = self._sel()
        rows = []
        for s in sess:
            uid = s.get("user_id")
            rows.append([s.get("username") or uid,
                         (s.get("session_id") or "")[:16],
                         s.get("created_at"), s.get("expires_at"), uid])
        _fill_table(self.table, [r[:4] for r in rows])
        for i, r in enumerate(rows):
            self.table.item(i, 0).setData(Qt.ItemDataRole.UserRole, r[4])
        if sel is not None:
            for i, r in enumerate(rows):
                if r[4] == sel:
                    self.table.selectRow(i)
                    break


class KeysPage(_Page):
    NEEDS = ("keys",)

    def __init__(self, c):
        super().__init__(c, "API keys — active credentials")
        row = QHBoxLayout()
        self.revoke_btn = QPushButton("Revoke selected key")
        self.revoke_btn.clicked.connect(self._revoke)
        row.addWidget(self.revoke_btn); row.addStretch(1)
        self.status = QLabel(""); self.status.setStyleSheet("color:#8b93a5;")
        row.addWidget(self.status)
        self._body_lay.addLayout(row)
        self.table = _tbl(["Key", "User", "Created", "Last used", "Scopes"])
        self._body_lay.addWidget(self.table)
        self._sig = None

    def _sel(self):
        row = self.table.currentRow()
        it = self.table.item(row, 0) if row >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _revoke(self):
        sel = self._sel()
        if sel is None:
            self.status.setText("select a key row first"); return
        kid, name = sel
        try:
            self.client.post("/api/admin/monitor/revoke-key", {"key_id": kid})
            self.status.setText(f"revoked {name or kid}")
        except ApiError as e:
            self.status.setText(f"revoke failed: {e}")

    def render(self, snap):
        keys = snap.get("keys", [])
        sig = tuple((k.get("key_id") or k.get("id"), k.get("last_used"))
                    for k in keys)
        if sig == self._sig:
            return
        self._sig = sig
        sel = self._sel()
        rows = []
        for k in keys:
            kid = k.get("key_id") or k.get("id")
            name = k.get("name") or kid
            rows.append([name, k.get("username") or k.get("user_id"),
                         k.get("created_at"), k.get("last_used") or "never",
                         k.get("scopes") or k.get("scope") or "—", (kid, name)])
        _fill_table(self.table, [r[:5] for r in rows])
        for i, r in enumerate(rows):
            self.table.item(i, 0).setData(Qt.ItemDataRole.UserRole, r[5])
        if sel is not None:
            for i, r in enumerate(rows):
                if r[5] == sel:
                    self.table.selectRow(i)
                    break


class ActivityPage(_Page):
    NEEDS = ("logs",)

    def __init__(self, c):
        super().__init__(c, "Activity — audit feed (admin scope)")
        self._sig = None

    def render(self, snap):
        logs = snap.get("logs", [])
        sig = tuple((l.get("ts"), l.get("action"), l.get("status")) for l in logs)
        if sig == self._sig:
            return
        self._sig = sig
        self.clear_body()
        t = _tbl(["Time", "User", "Category", "Action", "Status", "ms"])
        _fill_table(t, [[l.get("ts"), l.get("username") or l.get("user_id"),
                         l.get("category"), l.get("action"),
                         l.get("status"), l.get("latency_ms")] for l in logs])
        self._body_lay.addWidget(t)


class CostPage(_Page):
    """$/1k tokens per model/user/feature — rates from rbsm/rates.json or env."""
    NEEDS = ("requests", "overview")
    _RATES_FILE = default_rates_path()

    @classmethod
    def _rates(cls) -> dict:
        return load_rates(cls._RATES_FILE)

    def __init__(self, c):
        super().__init__(c, "Cost — token accounting")
        self._sig = None

    def render(self, snap):
        reqs = snap.get("requests", [])
        sig = tuple((r.get("id") or r.get("request_id"),
                     r.get("prompt_tokens"), r.get("completion_tokens"))
                    for r in reqs)
        if sig == self._sig:
            return
        self._sig = sig
        self.clear_body()
        rates = self._rates()
        default_model = ((snap.get("overview", {}).get("model") or {})
                         .get("model"))
        # dim -> [prompt_tok, completion_tok, requests, cost_usd]
        by_user, by_path, by_model = {}, {}, {}
        total_cost = 0.0
        for r in reqs:
            pt = r.get("prompt_tokens") or 0
            ct = r.get("completion_tokens") or 0
            u = r.get("username") or r.get("user_id") or "?"
            p = r.get("path") or "?"
            mdl = r.get("model") or default_model or "default"
            cost = request_cost(pt, ct, mdl, rates)
            total_cost += cost
            for dim, store in ((u, by_user), (p, by_path), (mdl, by_model)):
                a = store.setdefault(dim, [0, 0, 0, 0.0])
                a[0] += pt; a[1] += ct; a[2] += 1; a[3] += cost
        self._body_lay.addWidget(QLabel(
            f"Estimated cost @ ${rates.get('default_per_1m', 0.30):.2f}/1M tokens default "
            f"(rates: rbsm/rates.json — {len(rates.get('by_model', {}))} model overrides; "
            f"window total ≈ ${total_cost:.4f})"))
        t = _tbl(["Dimension", "Prompt tok", "Completion tok", "Requests", "Est. cost"])
        def cost_key(item):
            return -(item[1][0] + item[1][1])
        rows = ([("MODEL:" + k, v) for k, v in sorted(by_model.items(), key=cost_key)]
                + [("USER:" + k, v) for k, v in sorted(by_user.items(), key=cost_key)]
                + [("PATH:" + k, v) for k, v in
                   sorted(by_path.items(), key=cost_key)[:10]])
        out = [[label, pt, ct, n, f"${cost:.4f}"]
               for label, (pt, ct, n, cost) in rows]
        _fill_table(t, out)
        self._body_lay.addWidget(t)


class QualityPage(_Page):
    """Thumbs-down clustering + feedback signals from /api/admin/feedback."""
    NEEDS = ()

    def __init__(self, c):
        super().__init__(c, "Quality — feedback & eval signals")
        self.fb = QTextEdit(); self.fb.setReadOnly(True)
        self._body_lay.addWidget(self.fb)

    def render(self, snap):
        try:
            fb = self.client.get("/api/admin/feedback?limit=200")
        except ApiError as e:
            self.fb.setPlainText(f"feedback endpoint: {e}")
            return
        items = fb.get("feedback") or fb.get("items") or []
        down = [f for f in items if str(f.get("rating", "")).lower() in ("down", "-1", "0")
                or f.get("thumbs") == "down" or f.get("score", 1) < 0]
        cats = {}
        for f in down:
            k = f.get("category") or (f.get("path") or "?").split("?")[0]
            cats[k] = cats.get(k, 0) + 1
        lines = [f"feedback rows: {len(items)}   thumbs-down: {len(down)}", ""]
        for k, v in sorted(cats.items(), key=lambda x: -x[1])[:15]:
            lines.append(f"{'█' * min(v, 40):<40} {k:<40} {v}")
        lines += ["", "drift: compare down-rate vs prior window (manual for now)"]
        self.fb.setPlainText("\n".join(lines))


class AlertsPage(_Page):
    """Local rules engine over the snapshot — fires in-page + optional webhook."""
    NEEDS = ("overview", "requests")
    RULES = [
        ("server_error_rate", "5xx error responses > 5%", lambda s: _err_rate(s) > 5),
        ("queue", "model queue > 10", lambda s: (s.get("overview", {}).get("model", {}) or {}).get("queue", 0) > 10),
        ("gen_slow", "avg generation > 30s", lambda s: (s.get("overview", {}).get("metrics", {}) or {}).get("avg_generation", 0) > 30000),
        ("model_down", "model not loaded", lambda s: not (s.get("overview", {}).get("model", {}) or {}).get("loaded")),
        ("active_spike", "active generations > 20", lambda s: (s.get("overview", {}) or {}).get("active_generations", 0) > 20),
    ]

    def __init__(self, c):
        super().__init__(c, "Alerts — rule engine")
        self.listw = QListWidget()
        self._body_lay.addWidget(self.listw)
        self.hist = QListWidget(); self.hist.setMaximumHeight(120)
        self._body_lay.addWidget(QLabel("Fired alerts"))
        self._body_lay.addWidget(self.hist)
        row = QHBoxLayout(); self.webhook = QLineEdit()
        self.webhook.setText(_SETTINGS.value("alert_webhook", ""))
        self.webhook.setPlaceholderText("optional paging webhook URL")
        self.webhook.editingFinished.connect(
            lambda: _SETTINGS.setValue("alert_webhook", self.webhook.text()))
        self.test_btn = QPushButton("Test page"); self.test_btn.clicked.connect(self._test)
        row.addWidget(self.webhook, 1); row.addWidget(self.test_btn)
        self._body_lay.addLayout(row)
        self.fired: set[str] = set()

    def render(self, snap):
        self._snap = snap
        self.listw.clear()
        for key, label, fn in self.RULES:
            try: hit = bool(fn(snap))
            except Exception: hit = False
            if hit and key not in self.fired:
                self.fired.add(key)
                self._record_fire(key, label)
                self._page(key, label)
            if not hit: self.fired.discard(key)
            item = QListWidgetItem(("🔴 " if hit else "🟢 ") + label)
            self.listw.addItem(item)

    def _record_fire(self, key, label):
        self.hist.insertItem(0, QListWidgetItem(
            f"{time.strftime('%H:%M:%S')}  {label}"))
        while self.hist.count() > 50:
            self.hist.takeItem(self.hist.count() - 1)

    def _page(self, key, label):
        url = self.webhook.text().strip()
        if url:
            try:
                import urllib.request
                urllib.request.urlopen(urllib.request.Request(
                    url, data=json.dumps({"alert": key, "text": label}).encode(),
                    headers={"Content-Type": "application/json"}), timeout=5)
            except Exception:
                pass

    def _test(self):
        self._page("test", "RBSM test page")


class DeployPage(_Page):
    """Version/uptime/restart + backend deploy info."""
    NEEDS = ("overview",)

    def __init__(self, c): super().__init__(c, "Deploy — build & runtime state")

    def render(self, snap):
        ov = snap.get("overview", {}); model = ov.get("model", {})
        self.clear_body()
        self._body_lay.addWidget(_kv_table([
            ("Version", ov.get("version")), ("Uptime", _fmt_uptime(ov.get("uptime_s"))),
            ("Backend", model.get("backend")), ("Model", model.get("model")),
            ("Model loaded", model.get("loaded")), ("Last model error", model.get("last_error") or "none"),
            ("Embeddings", model.get("embeddings")),
        ]))
        note = QLabel("Blue/green & canary deploys are orchestrated outside this console "
                      "(reverse proxy / CI). This panel reports the live build.")
        note.setWordWrap(True); note.setStyleSheet("color:#888;")
        self._body_lay.addWidget(note)


class DaemonPage(_Page):
    """Legacy daemon tab: start/stop/load/unload + test generate over unix socket."""
    NEEDS = ()

    def __init__(self, c):
        super().__init__(c, "Daemon — runtime model control")
        self.timer.setInterval(5000)
        self._pending = 0
        self._status_pending = False
        self._online = False
        self._ready = False
        self.status_lbl = QLabel("checking…")
        self.status_lbl.setStyleSheet("font-size:12px; padding:4px;")
        self._body_lay.addWidget(self.status_lbl)
        row = QHBoxLayout()
        self.start_btn = QPushButton("Start daemon")
        self.stop_btn = QPushButton("Stop daemon")
        self.load_btn = QPushButton("Load model")
        self.unload_btn = QPushButton("Unload model")
        for b in (self.start_btn, self.stop_btn, self.load_btn, self.unload_btn):
            row.addWidget(b)
        row.addStretch(1); self._body_lay.addLayout(row)
        self.start_btn.clicked.connect(self._start)
        self.stop_btn.clicked.connect(self._stop)
        self.load_btn.clicked.connect(self._load)
        self.unload_btn.clicked.connect(lambda: self._cmd({"cmd": "unload"}, "unloaded"))
        cfg = QHBoxLayout(); cfg.addWidget(QLabel("config:"))
        self.cfg_path = QLineEdit(str(ROOT / "config" / "config.json")); cfg.addWidget(self.cfg_path, 1)
        self._body_lay.addLayout(cfg)
        trow = QHBoxLayout(); trow.addWidget(QLabel("test prompt:"))
        self.test_prompt = QLineEdit("Say OK"); trow.addWidget(self.test_prompt, 1)
        self.gen_btn = QPushButton("Generate"); self.gen_btn.clicked.connect(self._generate)
        trow.addWidget(self.gen_btn); self._body_lay.addLayout(trow)
        self.out = QTextEdit(); self.out.setReadOnly(True)
        self.out.setStyleSheet("font-family: Menlo, monospace; font-size: 11px;")
        self._body_lay.addWidget(self.out, 1)

    # -- background jobs -------------------------------------------------------
    def _bg(self, fn, on_done):
        self._pending += 1
        self._sync_buttons()
        def done(res):
            self._pending = max(0, self._pending - 1)
            on_done(res)
            self._sync_buttons()
        run_bg(fn, done)

    def _sync_buttons(self):
        idle = self._pending == 0
        self.start_btn.setEnabled(idle and not self._online)
        self.stop_btn.setEnabled(idle and self._online)
        self.load_btn.setEnabled(idle and self._online and not self._ready)
        self.unload_btn.setEnabled(idle and self._online and self._ready)
        self.gen_btn.setEnabled(idle and self._online)

    def _log(self, msg):
        self.out.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def _start(self):
        if daemon_up(): return
        def work():
            log = open(ROOT / "runtime" / "daemon_monitor.log", "ab", buffering=0)
            subprocess.Popen([sys.executable, "-m", "rama_slm.runtime_daemon"],
                             cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT,
                             start_new_session=True)
        self._bg(work, lambda _r: QTimer.singleShot(1500, lambda: self.render({})))

    def _stop(self):
        def work():
            try: daemon_call({"cmd": "shutdown"}, 10)
            except Exception: pass
        self._bg(work, lambda _r: QTimer.singleShot(800, lambda: self.render({})))

    def _load(self):
        path = self.cfg_path.text().strip()
        if path: self._cmd({"cmd": "load", "config": path}, "model loaded")

    def _cmd(self, cmd, ok_msg):
        def work():
            return daemon_call(cmd, 300 if cmd.get("cmd") == "load" else 30)
        def done(res):
            if isinstance(res, Exception):
                self._log(f"{cmd['cmd']} failed: {res}")
            else:
                self._log(f"{cmd['cmd']} → {res.get('status') or res}")
                if res.get("status") == "error":
                    self._log(f"error: {res.get('error') or res}")
            self.render({})
        self._bg(work, done)

    def _generate(self):
        prompt = self.test_prompt.text().strip() or "Say OK"
        def work():
            return daemon_call({"cmd": "generate",
                                "messages": [{"role": "user", "content": prompt}],
                                "max_tokens": 60}, 120)
        def done(res):
            if isinstance(res, Exception):
                self._log(f"generate failed: {res}")
            else:
                self._log(f"generate → {str(res.get('text') or res)[:500]}")
            self.render({})
        self._bg(work, done)

    def render(self, _snap):
        if self._status_pending:
            return
        self._status_pending = True
        def work():
            if not daemon_up():
                return None
            return daemon_call({"cmd": "status"}, 5)
        def done(res):
            self._status_pending = False
            try:
                if isinstance(res, Exception):
                    raise res
                if res is None:
                    self._online = self._ready = False
                    self.status_lbl.setText("● daemon: OFFLINE")
                    self.status_lbl.setStyleSheet("color:#f87171; font-size:12px;")
                    self._sync_buttons()
                    return
                st = res
                slots = st.get("slots") or []
                slot_txt = ", ".join(f"{s.get('name','?')}={s.get('state','?')}" for s in slots) or "—"
                self.status_lbl.setText(
                    f"● daemon: {st.get('status','?').upper()}   model: {st.get('config_path') or '—'}   "
                    f"slots: {slot_txt}   busy: {st.get('busy')}")
                self.status_lbl.setStyleSheet("color:#4ade80; font-size:12px;")
                self._online = True
                self._ready = st.get("status") == "ready"
                self._sync_buttons()
            except Exception as exc:
                self._online = self._ready = False
                self.status_lbl.setText(f"● daemon: error — {exc}")
                self.status_lbl.setStyleSheet("color:#f59e0b; font-size:12px;")
                self._sync_buttons()
        run_bg(work, done)


class AuditPage(_Page):
    NEEDS = ()
    _sig = None

    def __init__(self, c): super().__init__(c, "Audit — immutable admin trail")

    def render(self, snap):
        try:
            audit = self.client.get("/api/admin/audit?limit=300")
            rows = audit.get("audit") or audit.get("entries") or audit.get("rows") or []
        except ApiError as e:
            self.clear_body()
            self._body_lay.addWidget(QLabel(f"audit endpoint: {e}")); return
        sig = tuple((a.get("ts") or a.get("created_at"), a.get("action"))
                    for a in rows)
        if sig == self._sig:
            return
        self._sig = sig
        self.clear_body()
        t = _tbl(["Time", "Actor", "Action", "Target", "Detail"])
        _fill_table(t, [[a.get("ts") or a.get("created_at"),
                         a.get("actor") or a.get("username") or a.get("user_id"),
                         a.get("action"), a.get("target") or a.get("path"),
                         str(a.get("detail") or "")[:120]] for a in rows])
        self._body_lay.addWidget(t)


class AuthPage(QWidget):
    """Shown for every tab until admin auth succeeds."""

    def __init__(self, client: AdminClient, on_success):
        super().__init__()
        self.client = client
        self._on_success = on_success
        lay = QVBoxLayout(self); lay.setContentsMargins(40, 40, 40, 40)
        lay.addWidget(QLabel("RBSM — sign in"))
        lay.addWidget(QLabel(f"backend: {client.base}"))
        self.user = QLineEdit(); self.user.setPlaceholderText("username")
        self.pw = QLineEdit(); self.pw.setPlaceholderText("password")
        self.pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.status = QLabel(""); self.status.setStyleSheet("color:#ff6b6b;")
        row = QHBoxLayout()
        login_btn = QPushButton("Sign in"); login_btn.clicked.connect(self._login)
        dev_btn = QPushButton("Dev login"); dev_btn.clicked.connect(self._dev)
        row.addWidget(login_btn); row.addWidget(dev_btn); row.addStretch(1)
        for w in (self.user, self.pw): lay.addWidget(w)
        lay.addWidget(self.status); lay.addLayout(row); lay.addStretch(1)
        self.user.returnPressed.connect(self._login)
        self.pw.returnPressed.connect(self._login)

    def _login(self):
        try:
            self.client.login(self.user.text().strip(), self.pw.text())
            self._on_success()
        except ApiError as e:
            self.status.setText(f"login failed: {e}")
        except Exception as e:  # noqa: BLE001
            self.status.setText(f"login failed: {e}")

    def _dev(self):
        try:
            self.client.dev_login()
            self._on_success()
        except ApiError as e:
            self.status.setText(f"dev login failed: {e}")
        except Exception as e:  # noqa: BLE001
            self.status.setText(f"dev login failed: {e}")


class SettingsPage(_Page):
    """RBSM settings: poll interval, webhook default, connection test."""
    NEEDS = ()

    def __init__(self, c, shell=None):
        super().__init__(c, "Settings")
        self.shell = shell
        self.timer.stop()  # nothing to poll

        def row(*widgets):
            h = QHBoxLayout()
            for w in widgets: h.addWidget(w)
            self._body_lay.addLayout(h)

        # poll interval
        r = QHBoxLayout(); r.addWidget(QLabel("Poll interval (ms):"))
        self.poll = QSpinBox(); self.poll.setRange(500, 60000)
        self.poll.setSingleStep(500)
        self.poll.setValue(int(_SETTINGS.value("poll_ms", 2000)))
        self.poll.valueChanged.connect(self._poll_changed)
        r.addWidget(self.poll); r.addStretch(1); self._body_lay.addLayout(r)

        # base url (read-only; set via RBSM_BASE env or argv)
        row(QLabel("Backend:"), QLabel(self.client.base))
        note = QLabel("Change via RBSM_BASE env var or `python -m rbsm <url>` — restart to apply.")
        note.setWordWrap(True); note.setStyleSheet("color:#888;")
        self._body_lay.addWidget(note)

        # alert webhook default (shared with Alerts tab)
        r = QHBoxLayout(); r.addWidget(QLabel("Alert webhook:"))
        self.webhook = QLineEdit(_SETTINGS.value("alert_webhook", ""))
        self.webhook.setPlaceholderText("optional paging webhook URL")
        self.webhook.editingFinished.connect(
            lambda: _SETTINGS.setValue("alert_webhook", self.webhook.text()))
        r.addWidget(self.webhook, 1); self._body_lay.addLayout(r)

        # rates file
        row(QLabel("Rates file:"), QLabel(str(default_rates_path())))

        # actions
        r = QHBoxLayout()
        self.test_btn = QPushButton("Test connection")
        self.test_btn.clicked.connect(self._test_conn)
        r.addWidget(self.test_btn)
        if shell is not None:
            open_btn = QPushButton("Shell settings… (Ctrl+,)")
            open_btn.clicked.connect(shell._open_settings)
            r.addWidget(open_btn)
        r.addStretch(1); self._body_lay.addLayout(r)
        self.conn_lbl = QLabel(""); self.conn_lbl.setStyleSheet("color:#8b93a5;")
        self._body_lay.addWidget(self.conn_lbl)
        self._body_lay.addStretch(1)

    def _poll_changed(self, ms):
        _SETTINGS.setValue("poll_ms", ms)
        if self.shell is not None:
            self.shell._set_poll_ms(ms)

    def _test_conn(self):
        self.conn_lbl.setText("testing…")
        def done(res):
            if isinstance(res, Exception):
                self.conn_lbl.setText(f"connection failed: {res}")
                self.conn_lbl.setStyleSheet("color:#ff6b6b;")
            else:
                self.conn_lbl.setText(f"ok — user: {res.get('username') or res.get('id') or '?'}")
                self.conn_lbl.setStyleSheet("color:#4ade80;")
        run_bg(lambda: self.client.me() or {}, done)


# ---------------------------------------------------------------------------
# shell
# ---------------------------------------------------------------------------

class RbsmApp(WidgetShell):
    app_name = "Rama Backend Stats & Manager"
    org = "Rama"
    defaults = {"theme": "midnight"}
    TABS = ["Overview", "Requests", "Sessions", "Keys", "Activity",
            "Cost", "Quality", "Alerts", "Daemon", "Deploy", "Audit",
            "Settings"]

    _PAGE_FOR = {
        "Overview": OverviewPage, "Requests": RequestsPage,
        "Sessions": SessionsPage, "Keys": KeysPage,
        "Activity": ActivityPage, "Cost": CostPage,
        "Quality": QualityPage, "Alerts": AlertsPage,
        "Daemon": DaemonPage, "Deploy": DeployPage,
        "Audit": AuditPage,
    }

    def __init__(self, *a, **kw):
        self._base = kw.pop("base", BASE)
        self.client = AdminClient(self._base)
        self._page_cache: dict[str, _Page] = {}
        self._auth_error: str | None = None
        try:
            self.client.ensure_admin()
        except Exception as e:  # noqa: BLE001 - backend may be offline
            self._auth_error = str(e)
        super().__init__(*a, **kw)
        # apply persisted poll interval + start only the visible tab's timer
        self._set_poll_ms(int(_SETTINGS.value("poll_ms", 2000)))
        self._sync_timers(getattr(self.top.rail, "current", 0))

    # -- tab/timer management ---------------------------------------------------
    def _tab_changed(self, i):
        self.main.update()
        if hasattr(self, "v4_stack"):
            self.v4_stack.setCurrentIndex(i)
        self._sync_timers(i)

    def _sync_timers(self, current_index: int):
        for tab, page in self._page_cache.items():
            try:
                idx = self.TABS.index(tab)
            except ValueError:
                continue
            if idx == current_index:
                page.start()
            else:
                page.stop()

    def _set_poll_ms(self, ms: int):
        for page in self._page_cache.values():
            page.set_poll_ms(ms)

    def changeEvent(self, e):
        if e.type() == QEvent.Type.WindowDeactivate:
            for p in self._page_cache.values():
                p.pause_auto(True)
        elif e.type() == QEvent.Type.WindowActivate:
            for p in self._page_cache.values():
                p.pause_auto(False)
        super().changeEvent(e)

    # -- pages -------------------------------------------------------------------
    def _v4_page(self, tab):
        if self._auth_error is not None:
            return AuthPage(self.client, self._on_auth_success)
        if tab == "Settings":
            return SettingsPage(self.client, shell=self)
        cls = self._PAGE_FOR.get(tab)
        if cls is None:
            return super()._v4_page(tab)
        if tab not in self._page_cache:
            page = cls(self.client)
            self._page_cache[tab] = page
        return self._page_cache[tab]

    def _on_auth_success(self):
        self._auth_error = None
        self._rebuild_pages()

    def _rebuild_pages(self):
        stack = getattr(self, "v4_stack", None)
        if stack is None:
            return
        while stack.count():
            w = stack.widget(0)
            stack.removeWidget(w)
            w.deleteLater()
        self._page_cache.clear()
        for tab in self.TABS:
            page = self._v4_page(tab)
            page.setStyleSheet("background: transparent;")
            stack.addWidget(page)
        self._set_poll_ms(int(_SETTINGS.value("poll_ms", 2000)))
        self._sync_timers(getattr(self.top.rail, "current", 0))

    def closeEvent(self, e):
        for p in self._page_cache.values():
            p.stop()
        super().closeEvent(e)


def main():
    from PySide6.QtWidgets import QApplication
    base = sys.argv[1] if len(sys.argv) > 1 else BASE
    app = QApplication.instance() or QApplication(sys.argv[:1])
    win = RbsmApp(base=base)
    win.resize(1440, 900)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
