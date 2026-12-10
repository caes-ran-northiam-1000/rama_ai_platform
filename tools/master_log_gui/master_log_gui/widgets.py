"""Small custom widgets: status LED, sparkline, segmented control, category bar, toast."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .theme import Theme, cat_color, qc


def scroll_page(page: QWidget, minimum_height: int = 560) -> QScrollArea:
    """Put a complete page in a vertical scroller without horizontal overflow."""
    page.setMinimumHeight(minimum_height)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setWidget(page)
    return scroll


_STATE_COLORS = {"live": "ok", "polling": "warn", "connecting": "info", "paused": "warn",
                 "offline": "err", "error": "err", "idle": "faint"}


class Led(QWidget):
    """Status dot that gently pulses while live."""

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.t = theme
        self.state = "idle"
        self._phase = 0.0
        self.setFixedSize(16, 16)
        self._timer = QTimer(self)
        self._timer.setInterval(70)
        self._timer.timeout.connect(self._tick)

    def set_theme(self, t: Theme) -> None:
        self.t = t
        self.update()

    def set_state(self, state: str) -> None:
        self.state = state
        if state in ("live", "connecting", "polling"):
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.045) % 1.0
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = getattr(self.t, _STATE_COLORS.get(self.state, "faint"))
        c = QPointF(self.width() / 2, self.height() / 2)
        if self._timer.isActive():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(col, int(110 * (1 - self._phase))))
            r = 4 + 4 * self._phase
            p.drawEllipse(c, r, r)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(col))
        p.drawEllipse(c, 4, 4)


class Sparkline(QWidget):
    """Throughput area chart with an error overlay. Click to scrub the window."""

    scrubRequested = Signal(float)   # fraction 0..1 across the 60 s window

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.t = theme
        self.values: list[int] = []
        self.errors: list[int] = []
        self.setFixedSize(132, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Rows per second — last 60 s (red = errors/warnings)\nClick to limit the view to that point")

    def set_theme(self, t: Theme) -> None:
        self.t = t
        self.update()

    def set_values(self, values: list[int], errors: list[int] | None = None) -> None:
        self.values = values
        self.errors = errors or []
        self.update()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.width() > 1:
            self.scrubRequested.emit(max(0.0, min(1.0, e.position().x() / self.width())))

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        base = h - 3.0
        p.setPen(QPen(qc(self.t.border), 1))
        p.drawLine(QPointF(0, base + 1), QPointF(w, base + 1))
        vals = self.values
        if len(vals) < 2:
            return
        peak = max(max(vals), 3)
        step = (w - 2) / (len(vals) - 1)
        pts = [QPointF(1 + i * step, base - (v / peak) * (h - 8)) for i, v in enumerate(vals)]
        area = QPainterPath(QPointF(1, base))
        for pt in pts:
            area.lineTo(pt)
        area.lineTo(QPointF(1 + (len(vals) - 1) * step, base))
        area.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(self.t.accent, 52))
        p.drawPath(area)
        line = QPainterPath(pts[0])
        for pt in pts[1:]:
            line.lineTo(pt)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qc(self.t.accent), 1.6))
        p.drawPath(line)
        if self.errors and any(self.errors):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(self.t.err, 210))
            for i, e in enumerate(self.errors[: len(vals)]):
                if e:
                    bh = max(2.0, (e / peak) * (h - 8))
                    p.drawRoundedRect(QRectF(1 + i * step - 1, base - bh, 2.2, bh), 1, 1)


class Segmented(QWidget):
    """Exclusive pill buttons. emits changed(key)."""

    changed = Signal(str)

    def __init__(self, items: list[tuple[str, str]], parent=None, compact: bool = False):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._btns: dict[str, QPushButton] = {}
        for key, label in items:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if compact:
                b.setStyleSheet("padding: 3px 9px;")
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
            self._group.addButton(b)
            self._btns[key] = b
            lay.addWidget(b)

    def set_current(self, key: str) -> None:
        b = self._btns.get(key)
        if b:
            b.setChecked(True)


class CategoryBar(QWidget):
    """Stacked share-of-traffic bar by category."""

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.t = theme
        self.items: list[tuple[str, int]] = []
        self.setMinimumHeight(34)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(200, 34)

    def set_theme(self, t: Theme) -> None:
        self.t = t
        self.update()

    def set_items(self, items: list[tuple[str, int]]) -> None:
        self.items = items
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        total = sum(n for _, n in self.items)
        bar = QRectF(0, 2, self.width(), 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(self.t.border))
        p.drawRoundedRect(bar, 4, 4)
        if not total:
            return
        x = 0.0
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(bar, 4, 4)
        p.setClipPath(clip)
        for cat, n in self.items:
            w = self.width() * n / total
            p.setBrush(qc(cat_color(cat, self.t)))
            p.drawRect(QRectF(x, bar.top(), max(w - 1, 0.5), bar.height()))
            x += w
        p.restore()
        # legend
        fm = p.fontMetrics()
        lx = 0.0
        for cat, n in self.items[:6]:
            text = f"{cat or '—'} {100 * n / total:.0f}%"
            p.setBrush(qc(cat_color(cat, self.t)))
            p.drawEllipse(QPointF(lx + 4, 22), 3.5, 3.5)
            p.setPen(qc(self.t.muted))
            p.drawText(QPointF(lx + 12, 26), text)
            lx += 12 + fm.horizontalAdvance(text) + 14
            p.setPen(Qt.PenStyle.NoPen)


class Histogram(QWidget):
    """Latency distribution: labelled buckets as horizontal bars."""

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.t = theme
        self.items: list[tuple[str, int]] = []
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_theme(self, t: Theme) -> None:
        self.t = t
        self.update()

    def set_items(self, items: list[tuple[str, int]]) -> None:
        self.items = items
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self.t
        fm = p.fontMetrics()
        label_w = max((fm.horizontalAdvance(k) for k, _ in self.items), default=60) + 14
        peak = max(n for _, n in self.items) if self.items else 0
        row_h = 20
        top = 8
        bar_h = 10
        for i, (label, n) in enumerate(self.items):
            y = top + i * row_h
            p.setPen(qc(t.faint))
            p.drawText(QRectF(0, y, label_w - 8, row_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       label)
            bw = (self.width() - label_w - 52) * (n / peak if peak else 0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(t.accent, 90))
            p.drawRoundedRect(QRectF(label_w, y + (row_h - bar_h) / 2, max(bw, 2 if n else 0), bar_h), 3, 3)
            p.setPen(qc(t.muted))
            p.drawText(QRectF(label_w + max(bw, 2 if n else 0) + 8, y, 44, row_h),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{n:,}")
        if not self.items:
            p.setPen(qc(t.faint))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No latency data")


class Waterfall(QWidget):
    """Per-stage latency bars extracted from a row's meta timings."""

    ROW_H = 18

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.t = theme
        self.items: list[tuple[str, float]] = []  # (stage, ms)
        self.total = 0.0
        self.setVisible(False)

    def set_theme(self, t: Theme) -> None:
        self.t = t
        self.update()

    def set_items(self, items: list[tuple[str, float]]) -> None:
        self.items = items
        self.total = sum(ms for _, ms in items) or 1.0
        self.setVisible(bool(items))
        self.setFixedHeight(self.ROW_H * len(items) + 26 if items else 0)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self.t
        fm = p.fontMetrics()
        label_w = max((fm.horizontalAdvance(n) for n, _ in self.items), default=40) + 12
        top = 20
        for i, (name, ms) in enumerate(self.items):
            y = top + i * self.ROW_H
            frac = ms / self.total
            p.setPen(qc(t.muted))
            p.drawText(QRectF(0, y, label_w - 6, self.ROW_H),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, name)
            bw = max(2.0, (self.width() - label_w - 60) * min(1.0, frac))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(t.accent, 60 + int(140 * frac)))
            p.drawRoundedRect(QRectF(label_w, y + 3, bw, self.ROW_H - 6), 3, 3)
            p.setPen(qc(t.text))
            p.drawText(QRectF(label_w + bw + 8, y, 52, self.ROW_H),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{ms:.0f} ms")
        p.setPen(qc(t.faint))
        p.drawText(QRectF(0, 2, self.width(), 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"STAGE TIMINGS · total {self.total:.0f} ms")


class Toast(QLabel):
    """Transient bottom-centre message over a parent widget."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text: str, ms: int = 2800) -> None:
        self.setText(text)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(ms)

    def reposition(self) -> None:
        p = self.parentWidget()
        if p:
            self.move((p.width() - self.width()) // 2, p.height() - self.height() - 28)


def pill_icon(color: str, size: int = 14):
    from PySide6.QtGui import QIcon, QPixmap
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)
