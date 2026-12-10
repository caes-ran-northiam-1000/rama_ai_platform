"""Custom row painting: level stripe, category pills, status pills, latency bars."""

from __future__ import annotations

import math

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from .model import (C_CAT, C_LAT, C_METHOD, C_REQ, C_SRC, C_STATUS, C_STRIPE, C_TIME,
                    C_USER, C_VIA, ROW_ROLE)
from .stats import fmt_ms
from .theme import MONO_FAMILIES, Theme, cat_color, level_color, method_color, qc, status_color

AL = Qt.AlignmentFlag


class LogDelegate(QStyledItemDelegate):
    def __init__(self, theme: Theme, pins: set, row_h: int = 28, parent=None):
        super().__init__(parent)
        self.t = theme
        self.pins = pins
        self.row_h = row_h
        self._hl: list[str] = []
        self._build_fonts()

    def _build_fonts(self) -> None:
        self.mono = QFont()
        self.mono.setFamilies(MONO_FAMILIES)
        self.mono.setStyleHint(QFont.StyleHint.Monospace)
        self.mono.setPointSizeF(10.0)
        self.mono_b = QFont(self.mono)
        self.mono_b.setBold(True)
        self.sans = QFont()
        self.sans.setPointSizeF(10.0)
        self.small = QFont()
        self.small.setPointSizeF(8.5)
        self.small.setBold(True)

    def set_theme(self, t: Theme) -> None:
        self.t = t

    def set_highlight(self, terms: list[str]) -> None:
        self._hl = [t.lower() for t in terms if t]

    def _hl_spans(self, text: str) -> list[tuple[int, int]]:
        """Merged [start, end) ranges of highlight-term hits in `text`."""
        if not self._hl:
            return []
        low, spans = text.lower(), []
        for term in self._hl:
            i = low.find(term)
            while i >= 0:
                spans.append((i, i + len(term)))
                i = low.find(term, i + 1)
        spans.sort()
        merged: list[tuple[int, int]] = []
        for s, e in spans:
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        return merged

    def _draw_hl_text(self, p: QPainter, rect: QRectF, text: str, color, font: QFont) -> float:
        """Draw `text` with matched terms highlighted; returns drawn width."""
        elided = self._elide(font, text, rect.width())
        p.setFont(font)
        fm = QFontMetrics(font)
        x = rect.left()
        spans = self._hl_spans(elided)
        pos = 0
        for s, e in spans + [(len(elided), len(elided))]:
            seg = elided[pos:s]
            if seg:
                w = fm.horizontalAdvance(seg)
                p.setPen(qc(color))
                p.drawText(QRectF(x, rect.top(), w + 1, rect.height()),
                           AL.AlignLeft | AL.AlignVCenter, seg)
                x += w
            if s < e:
                seg = elided[s:e]
                w = fm.horizontalAdvance(seg)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(self.t.accent, 60))
                p.drawRoundedRect(QRectF(x - 1, rect.top() + 2, w + 2, rect.height() - 4), 3, 3)
                p.setPen(qc(color))
                p.drawText(QRectF(x, rect.top(), w + 1, rect.height()),
                           AL.AlignLeft | AL.AlignVCenter, seg)
                x += w
            pos = e
        return x - rect.left()

    def sizeHint(self, option, index) -> QSize:
        return QSize(option.rect.width(), self.row_h)

    # -- helpers -----------------------------------------------------------------
    @staticmethod
    def _elide(font: QFont, text: str, width: float) -> str:
        return QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, max(int(width), 1))

    def _text(self, p: QPainter, rect: QRectF, text: str, color, font: QFont, align=AL.AlignLeft) -> None:
        p.setFont(font)
        p.setPen(qc(color))
        p.drawText(rect, align | AL.AlignVCenter, self._elide(font, text, rect.width()))

    def _pill(self, p: QPainter, rect: QRectF, text: str, color: str, font: QFont, *, pad: int = 7) -> None:
        fm = QFontMetrics(font)
        h = 18.0
        w = min(fm.horizontalAdvance(text) + pad * 2, rect.width() - 6)
        pr = QRectF(rect.left() + 4, rect.center().y() - h / 2, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(color, 34))
        p.drawRoundedRect(pr, 9, 9)
        p.setFont(font)
        p.setPen(qc(color))
        p.drawText(pr, AL.AlignCenter, fm.elidedText(text, Qt.TextElideMode.ElideRight, int(w - pad)))

    # -- paint -------------------------------------------------------------------
    def paint(self, p: QPainter, opt, idx) -> None:
        row = idx.data(ROW_ROLE)
        if row is None:
            return
        t = self.t
        col = idx.column()
        r = QRectF(opt.rect)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        hover = bool(opt.state & QStyle.StateFlag.State_MouseOver)
        if selected:
            p.fillRect(r, qc(t.accent, 42))
        elif row.level == "error":
            p.fillRect(r, qc(t.err, 18))
        elif row.level == "warning":
            p.fillRect(r, qc(t.warn, 14))
        elif hover:
            p.fillRect(r, qc(t.text, 11))

        pad = r.adjusted(8, 0, -8, 0)
        if col == C_STRIPE:
            if row.level != "info":
                p.fillRect(QRectF(r.left(), r.top() + 3, 3, r.height() - 6), qc(level_color(row.level, t)))
            if row.key in self.pins:
                self._text(p, r.adjusted(5, 0, 0, 0), "★", t.warn, self.sans)
        elif col == C_TIME:
            p.setFont(self.mono)
            fm = QFontMetrics(self.mono)
            p.setPen(qc(t.muted))
            p.drawText(pad, AL.AlignLeft | AL.AlignVCenter, row.hms)
            p.setPen(qc(t.faint))
            p.drawText(pad.adjusted(fm.horizontalAdvance(row.hms), 0, 0, 0), AL.AlignLeft | AL.AlignVCenter, row.millis)
        elif col == C_SRC:
            self._pill(p, r, row.origin, t.accent if row.origin == "FE" else t.muted, self.small, pad=6)
        elif col == C_CAT:
            self._pill(p, r, row.category or "—", cat_color(row.category, t), self.small)
        elif col == C_METHOD:
            method = row.display[0]
            self._text(p, pad, method or "·", method_color(method, t) if method else t.faint, self.mono_b)
        elif col == C_REQ:
            _, target = row.display
            drawn = self._draw_hl_text(p, pad, target, t.text, self.mono)
            if row.detail:
                x = drawn + 14
                if x < pad.width() - 20:
                    self._text(p, pad.adjusted(x, 0, 0, 0), row.detail, t.faint, self.sans)
        elif col == C_STATUS:
            if row.status is None:
                self._text(p, pad, "—", t.faint, self.mono)
            else:
                self._pill(p, r, str(row.status), status_color(row.status, t), self.small)
        elif col == C_LAT:
            ms = row.latency_ms
            if ms is None:
                self._text(p, pad, "—", t.faint, self.mono, AL.AlignRight)
            else:
                color = t.ok if ms < 200 else (t.warn if ms < 800 else t.err)
                self._text(p, pad, fmt_ms(ms), color if ms >= 200 else t.muted, self.mono, AL.AlignRight)
                frac = min(1.0, math.log10(1 + ms) / math.log10(1 + 5000))
                bw = max(2.0, (pad.width()) * frac)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(color, 150))
                p.drawRoundedRect(QRectF(pad.right() - bw, r.bottom() - 4, bw, 2), 1, 1)
        elif col == C_USER:
            self._text(p, pad, row.who or "—", t.muted if row.who else t.faint, self.sans)
        elif col == C_VIA:
            via = row.via or ""
            self._text(p, pad, via or "—", t.accent if via.lower() == "browser" else t.faint, self.sans)
        p.restore()
