"""Insights: traffic mix, per-endpoint latency/error table, latency histogram,
slowest endpoints, error clusters and two-window comparison."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QPushButton, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .client import LogRow
from .stats import (category_counts, diff_windows, endpoint_table, error_clusters, fmt_ms,
                    latency_histogram, summarize)
from .theme import Theme
from .widgets import CategoryBar, Histogram, Segmented, scroll_page


class _Card(QFrame):
    def __init__(self, caption: str):
        super().__init__()
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(5)
        self.value = QLabel("—")
        self.value.setObjectName("cardvalue")
        cap = QLabel(caption.upper())
        cap.setObjectName("cardcap")
        lay.addWidget(cap)
        lay.addWidget(self.value)


class _Table(QTableWidget):
    def __init__(self, headers: list[str], parent=None):
        super().__init__(0, len(headers), parent)
        self.setHorizontalHeaderLabels(headers)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(30)
        self.setShowGrid(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        hh = self.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, len(headers)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
            self.setColumnWidth(c, 86)


COMPARE_WINDOWS = [("15 min", 900), ("1 hour", 3600), ("6 hours", 21600), ("24 hours", 86400)]


class _CompareDialog(QDialog):
    """Rows in window B vs the same-length window before it."""

    def __init__(self, rows: list[LogRow], window_s: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Compare — last {window_s // 60} min vs previous")
        self.setMinimumSize(620, 420)
        now = time.time()
        a = [r for r in rows if now - window_s <= r.ts < now]
        b = [r for r in rows if now - 2 * window_s <= r.ts < now - window_s]
        d = diff_windows(a, b)
        lay = QVBoxLayout(self)
        sum_lbl = QLabel(
            f"<b>A (recent)</b>: {d['a']['count']:,} rows · {d['a']['err_pct']:.1f}% issues · "
            f"p95 {fmt_ms(d['a']['p95'])} &nbsp;&nbsp;→&nbsp;&nbsp; "
            f"<b>B (previous)</b>: {d['b']['count']:,} rows · {d['b']['err_pct']:.1f}% issues · "
            f"p95 {fmt_ms(d['b']['p95'])}")
        sum_lbl.setWordWrap(True)
        lay.addWidget(sum_lbl)
        self.table = _Table(["ENDPOINT", f"CALLS A", f"CALLS B", "Δ", "ISSUES A", "ISSUES B", "P95 A", "P95 B"])
        self.table.setColumnCount(8)
        self.table.setHorizontalHeaderLabels(["ENDPOINT", "CALLS A", "CALLS B", "Δ", "ISSUES A", "ISSUES B", "P95 A", "P95 B"])
        movers = d["movers"]
        self.table.setRowCount(len(movers))
        for i, m in enumerate(movers):
            a_d, b_d = m["a"], m["b"]
            vals = [m["key"],
                    int(a_d.get("count") or 0), int(b_d.get("count") or 0),
                    f"{m['dcount']:+,}",
                    f"{a_d.get('err_pct', 0):.1f}%", f"{b_d.get('err_pct', 0):.1f}%",
                    fmt_ms(a_d.get("p95")), fmt_ms(b_d.get("p95"))]
            for col, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if col == 3:
                    it.setForeground(Qt.GlobalColor.darkGreen if str(v).startswith("+") else Qt.GlobalColor.darkRed)
                if col > 0:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(i, col, it)
        lay.addWidget(self.table, 1)
        note = QLabel("Endpoints whose call count moved ≥3 or issue-rate moved ≥10 pts. "
                      "Based on rows currently held by the pane (ring buffer, max 20k).")
        note.setObjectName("faint")
        note.setWordWrap(True)
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class InsightsView(QWidget):
    filterRequested = Signal(str)

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.t = theme
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        self.tabs = Segmented([("overview", "Overview"), ("latency", "Latency"), ("errors", "Errors")],
                              compact=True)
        lay.addWidget(self.tabs)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        # ---------------------------------------------------------- overview page
        ov = QWidget()
        ol = QVBoxLayout(ov)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(14)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.cards = {k: _Card(k) for k in ("Rows", "Issues", "p50", "p95", "p99", "Slowest")}
        for c in self.cards.values():
            top.addWidget(c)
        self.compare_btn = QPushButton("Compare…")
        self.compare_btn.setToolTip("Diff the last N minutes against the previous N minutes")
        self.compare_btn.clicked.connect(self._compare)
        top.addWidget(self.compare_btn)
        ol.addLayout(top)
        self.bar = CategoryBar(theme)
        self.hist = Histogram(theme)
        mix = QHBoxLayout()
        mix.setSpacing(16)
        mix.addWidget(self.bar, 3)
        mix.addWidget(self.hist, 2)
        ol.addLayout(mix)
        self.scope_lbl = QLabel("")
        self.scope_lbl.setObjectName("faint")
        ol.addWidget(self.scope_lbl)
        self.table = _Table(["ENDPOINT", "CALLS", "ISSUES %", "P50 ms", "P95 ms", "MAX ms"])
        self.table.setToolTip("Double-click an endpoint to filter the active pane to it")
        self.table.cellDoubleClicked.connect(self._activated)
        ol.addWidget(self.table, 1)
        self.overview_scroll = scroll_page(ov, 620)
        self.stack.addWidget(self.overview_scroll)

        # ------------------------------------------------------------ latency page
        lat = QWidget()
        ll = QVBoxLayout(lat)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(14)
        cap1 = QLabel("LATENCY DISTRIBUTION (visible rows)")
        cap1.setObjectName("cardcap")
        ll.addWidget(cap1)
        self.lat_hist = Histogram(theme)
        ll.addWidget(self.lat_hist, 1)
        cap2 = QLabel("SLOWEST ENDPOINTS by p95")
        cap2.setObjectName("cardcap")
        ll.addWidget(cap2)
        self.slow_table = _Table(["ENDPOINT", "CALLS", "P50 ms", "P95 ms", "MAX ms"])
        self.slow_table.setColumnCount(5)
        self.slow_table.setHorizontalHeaderLabels(["ENDPOINT", "CALLS", "P50 ms", "P95 ms", "MAX ms"])
        ll.addWidget(self.slow_table, 1)
        self.latency_scroll = scroll_page(lat, 620)
        self.stack.addWidget(self.latency_scroll)

        # -------------------------------------------------------------- errors page
        err = QWidget()
        el = QVBoxLayout(err)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(14)
        cap3 = QLabel("ERROR CLUSTERS — one row per failure signature")
        cap3.setObjectName("cardcap")
        el.addWidget(cap3)
        self.err_table = _Table(["SIGNATURE", "COUNT", "LAST SEEN", "SAMPLE"])
        self.err_table.setColumnCount(4)
        self.err_table.setHorizontalHeaderLabels(["SIGNATURE", "COUNT", "LAST SEEN", "SAMPLE"])
        el.addWidget(self.err_table, 1)
        self.errors_scroll = scroll_page(err, 620)
        self.stack.addWidget(self.errors_scroll)

        self.tabs.changed.connect(lambda k: self.stack.setCurrentIndex(
            {"overview": 0, "latency": 1, "errors": 2}[k]))
        self.stack.setCurrentIndex(0)

        self._rows: list[LogRow] = []
        self._endpoints: list[dict] = []
        self._clusters: list[dict] = []

    def set_theme(self, t: Theme) -> None:
        self.t = t
        self.bar.set_theme(t)
        self.hist.set_theme(t)
        self.lat_hist.set_theme(t)

    # ------------------------------------------------------------------ data
    def _activated(self, row: int, _col: int) -> None:
        item = self.table.item(row, 0)
        tok = item.data(Qt.ItemDataRole.UserRole) if item else None
        if tok:
            self.filterRequested.emit(tok)

    def _compare(self) -> None:
        if not self._rows:
            return
        from PySide6.QtWidgets import QInputDialog
        labels = [f"{lbl} vs previous {lbl}" for lbl, _ in COMPARE_WINDOWS]
        pick, ok = QInputDialog.getItem(self, "Compare windows", "Window:", labels, 1, False)
        if not ok:
            return
        window_s = next(w for lbl, w in COMPARE_WINDOWS if pick.startswith(lbl))
        _CompareDialog(self._rows, window_s, self).exec()

    def update_rows(self, rows: list[LogRow], scope_title: str) -> None:
        self._rows = rows
        s = summarize(rows)
        self.cards["Rows"].value.setText(f"{s['count']:,}")
        self.cards["Issues"].value.setText(f"{s['err_pct']:.1f}%")
        for k in ("p50", "p95", "p99"):
            self.cards[k].value.setText(fmt_ms(s[k]))
        self.cards["Slowest"].value.setText(fmt_ms(s["max"]))
        self.bar.set_items(category_counts(rows))
        self.hist.set_items(latency_histogram(rows))
        self.scope_lbl.setText(f"{scope_title} — {len(rows):,} visible rows (after filters)")

        self._endpoints = endpoint_table(rows)[:200]
        self._fill_endpoint_table(self.table, self._endpoints, 6)

        # latency page: distribution + slowest by p95
        self.lat_hist.set_items(latency_histogram(rows))
        slow = sorted((d for d in self._endpoints if d["p95"] is not None),
                      key=lambda d: -d["p95"])[:10]
        self._fill_endpoint_table(self.slow_table, slow, 5, latency_cols=True)

        # errors page: clusters
        self._clusters = error_clusters(rows)
        self.err_table.setRowCount(len(self._clusters))
        now = time.time()
        for i, c in enumerate(self._clusters):
            sample = c["sample"]
            method, target = sample.display
            vals = [c["signature"], str(c["count"]),
                    time.strftime("%H:%M:%S", time.localtime(c["last_ts"])),
                    f"{method} {target}".strip() or sample.action]
            for col, v in enumerate(vals):
                it = QTableWidgetItem(str(v)[:110])
                if col == 1:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.err_table.setItem(i, col, it)

    @staticmethod
    def _fill_endpoint_table(table: QTableWidget, data: list[dict], ncols: int,
                             latency_cols: bool = False) -> None:
        hh = table.horizontalHeader()
        sec, order = hh.sortIndicatorSection(), hh.sortIndicatorOrder()
        table.setSortingEnabled(False)
        table.setRowCount(len(data))
        for i, d in enumerate(data):
            first = QTableWidgetItem(d["key"])
            first.setData(Qt.ItemDataRole.UserRole, d["token"])
            table.setItem(i, 0, first)
            if latency_cols:
                cols = ((1, "count", 0), (2, "p50", 0), (3, "p95", 0), (4, "max", 0))
            else:
                cols = ((1, "count", 0), (2, "err_pct", 1), (3, "p50", 0), (4, "p95", 0), (5, "max", 0))
            for col, key, rnd in cols:
                v = d[key]
                it = QTableWidgetItem()
                if v is not None:
                    it.setData(Qt.ItemDataRole.DisplayRole, round(v, rnd) if rnd else int(round(v)))
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(i, col, it)
        table.setSortingEnabled(True)
        if sec >= 0:
            table.sortByColumn(sec, order)
