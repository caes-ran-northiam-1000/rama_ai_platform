"""hover_tips.py - theme-aware squircle hover descriptions for PySide6.

Setup (once):             install_hover_tips()
Use on anything:          button.setToolTip("Save\nWrite the note to disk.\n[Ctrl+S]")
Or with the helper:       tip(button, "Save", "Write the note to disk.", "Ctrl+S")
Theme:                    set_tip_mode("auto" | "light" | "dark")   # auto follows the OS live
Tip text format: first line = title, following lines = description,
an optional last line like [Ctrl+S] becomes a shortcut chip.
Works for widgets, list/tree/table items (Qt.ToolTipRole) and tab bars (tabToolTip).
"""
import math, re, weakref
from PySide6.QtCore import QEvent, QObject, QPoint, QPropertyAnimation, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen, QTextDocument
from PySide6.QtWidgets import QAbstractItemView, QApplication, QTabBar, QWidget
from rashell.diagnostics import debug_exception

_MODE = "auto"
def set_tip_mode(mode: str):
    global _MODE; _MODE = mode

def _dark() -> bool:
    if _MODE != "auto":
        return _MODE == "dark"
    try:
        s = QGuiApplication.styleHints().colorScheme()
        if s != Qt.ColorScheme.Unknown:
            return s == Qt.ColorScheme.Dark
    except (AttributeError, RuntimeError) as exc:
        debug_exception("reading the system color scheme in tooltips", exc)
    return QGuiApplication.palette().window().color().lightness() < 128

def _colors() -> dict:                       # read on every paint, so theme changes apply live
    if _dark():
        return dict(bg="#CC2b2b31", border="#9944444d", title="#f2f2f7", body="#a8a8b4",
                    chip_bg="#B33b3b44", chip_fg="#d6d6e0", shadow=44)
    return dict(bg="#E6ffffff", border="#99d9d9e0", title="#1c1c21", body="#6a6a75",
                chip_bg="#DDEEF0F6", chip_fg="#4a4a55", shadow=16)

def _squircle(r: QRectF, radius: float, n: float = 4.5, steps: int = 14) -> QPainterPath:
    rad = max(0.0, min(radius, r.width() / 2, r.height() / 2)); e = 2 / n; h = math.pi / 2
    def arc(cx, cy, sx, sy, a, b):
        return [(cx + sx * rad * max(0, math.cos(a + (b - a) * i / steps)) ** e,
                 cy + sy * rad * max(0, math.sin(a + (b - a) * i / steps)) ** e) for i in range(steps + 1)]
    x, y, w, ht = r.x(), r.y(), r.width(), r.height()
    pts = (arc(x + rad, y + rad, -1, -1, 0, h) + arc(x + w - rad, y + rad, 1, -1, h, 0)
           + arc(x + w - rad, y + ht - rad, 1, 1, 0, h) + arc(x + rad, y + ht - rad, -1, 1, h, 0))
    p = QPainterPath(); p.moveTo(*pts[0])
    for a, b in pts[1:]:
        p.lineTo(a, b)
    p.closeSubpath()
    return p


class HoverTip(QWidget):
    M, MAXW, PADX, PADY = 14, 280, 13, 10

    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.title = self.body = self.chip = ""
        self.anchor = QPoint()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self, duration=130)
        self._watch = QTimer(self, interval=120)           # hide when the pointer drifts away
        self._watch.timeout.connect(self._check_drift)

    # ---- fonts (derived from the app font so the tip matches your UI)
    def _fonts(self):
        t = QFont(QApplication.font()); t.setWeight(QFont.DemiBold)
        b = QFont(QApplication.font()); b.setPointSizeF(max(7.5, b.pointSizeF() - 1))
        c = QFont(b); c.setWeight(QFont.DemiBold); c.setPointSizeF(max(7.0, b.pointSizeF() - 0.5))
        return t, b, c

    def show_tip(self, text: str, global_pos: QPoint):
        if re.search(r'<[a-zA-Z/][^>]*>', text):
            d = QTextDocument(); d.setHtml(text); text = d.toPlainText()
        lines = [l.rstrip() for l in text.strip().split("\n")]
        self.chip = ""
        if len(lines) > 1 and (m := re.fullmatch(r"\[(.+)\]", lines[-1].strip())):
            self.chip = m.group(1); lines = lines[:-1]
        self.title, self.body = lines[0], "\n".join(lines[1:]).strip()

        tf, bf, cf = self._fonts()
        tw = QFontMetrics(tf).horizontalAdvance(self.title)
        cw = QFontMetrics(cf).horizontalAdvance(self.chip) + 14 if self.chip else 0
        self._body_rect = QFontMetrics(bf).boundingRect(QRect(0, 0, self.MAXW, 10000), Qt.TextWordWrap, self.body) if self.body else QRect()
        inner = max(60, min(self.MAXW, tw + (cw + 14 if cw else 0)), self._body_rect.width())
        th = QFontMetrics(tf).height() + 2
        ih = th + ((self._body_rect.height() + 4) if self.body else 0)
        self._inner_w, self._th = inner, th
        self.resize(int(inner + self.PADX * 2 + self.M * 2), int(ih + self.PADY * 2 + self.M * 2))

        scr = (QApplication.screenAt(global_pos) or QApplication.primaryScreen()).availableGeometry()
        x, y = global_pos.x() + 14 - self.M, global_pos.y() + 20 - self.M
        if x + self.width() - self.M > scr.right(): x = global_pos.x() - self.width() + self.M - 6
        if y + self.height() - self.M > scr.bottom(): y = global_pos.y() - self.height() + self.M - 10
        self.move(max(scr.left() - self.M, x), max(scr.top() - self.M, y))
        self.anchor = QCursor.pos()
        self.setWindowOpacity(0.0); self.show()
        self._fade.stop(); self._fade.setStartValue(0.0); self._fade.setEndValue(1.0); self._fade.start()
        self._watch.start()

    def hide_tip(self):
        self._watch.stop(); self.hide()

    def _check_drift(self):
        if (QCursor.pos() - self.anchor).manhattanLength() > 36:
            self.hide_tip()

    def paintEvent(self, _):
        c = _colors()
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        body = QRectF(self.M, self.M, self.width() - 2 * self.M, self.height() - 2 * self.M)
        for i in range(10, 0, -1):
            alpha = int(c["shadow"] * (1 - i / 10) ** 2) + 1
            shadow = body.adjusted(-i * .7, -i * .7 + 3, i * .7, i * .7 + 3)
            p.fillPath(_squircle(shadow, 14 + i * .7), QColor(0, 0, 0, alpha))
        p.fillPath(_squircle(body, 14), QColor(c["bg"]))
        p.setPen(QPen(QColor(c["border"]), 1)); p.drawPath(_squircle(body.adjusted(.5, .5, -.5, -.5), 14))

        tf, bf, cf = self._fonts()
        x, y, w = body.left() + self.PADX, body.top() + self.PADY, self._inner_w
        p.setFont(tf); p.setPen(QColor(c["title"]))
        p.drawText(QRectF(x, y, w, self._th), Qt.AlignVCenter | Qt.AlignLeft, self.title)
        if self.chip:                                                        # shortcut chip
            cw = QFontMetrics(cf).horizontalAdvance(self.chip) + 14
            r = QRectF(x + w - cw, y + 1, cw, self._th - 2)
            p.setPen(Qt.NoPen); p.setBrush(QColor(c["chip_bg"])); p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            p.setFont(cf); p.setPen(QColor(c["chip_fg"])); p.drawText(r, Qt.AlignCenter, self.chip)
        if self.body:
            p.setFont(bf); p.setPen(QColor(c["body"]))
            p.drawText(QRectF(x, y + self._th + 4, w, self._body_rect.height() + 2), Qt.TextWordWrap, self.body)


class _TipFilter(QObject):
    HIDE = (QEvent.Leave, QEvent.MouseButtonPress, QEvent.MouseButtonDblClick,
            QEvent.KeyPress, QEvent.Wheel, QEvent.WindowDeactivate, QEvent.FocusOut)

    def __init__(self, tip: HoverTip):
        super().__init__(); self.tip = tip

    @staticmethod
    def _text(obj, ev) -> str:
        if not isinstance(obj, QWidget):
            return ""
        par = obj.parent()
        if isinstance(par, QAbstractItemView) and obj is par.viewport():     # list / tree / table items
            idx = par.indexAt(ev.pos())
            return str(idx.data(Qt.ToolTipRole) or "") if idx.isValid() else ""
        if isinstance(obj, QTabBar):
            i = obj.tabAt(ev.pos()); return obj.tabToolTip(i) if i >= 0 else ""
        return obj.toolTip()

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.ChildAdded:                     # cascade into new children
            child = ev.child()
            if isinstance(child, QWidget):
                _watch_widget(child)
        elif t == QEvent.ToolTip:
            text = self._text(obj, ev)
            if text.strip():
                self.tip.show_tip(text, ev.globalPos()); return True        # swallow the native tooltip
            self.tip.hide_tip()
        elif t in self.HIDE:
            self.tip.hide_tip()
        return False


_installed = None
_seen = weakref.WeakSet()

def _watch_widget(w: QWidget) -> None:
    """Install the tip filter on a widget and everything already inside it.

    Per-widget filters only — an application-wide filter makes Shiboken wrap
    every internal QObject (QtWebEngine's C++ objects included) and segfaults.
    """
    if w in _seen:
        return
    _seen.add(w)
    w.installEventFilter(_installed)
    for c in w.findChildren(QWidget):
        if c not in _seen:
            _watch_widget(c)


def install_hover_tips(app: QApplication | None = None):
    """Call once after creating QApplication."""
    global _installed
    app = app or QApplication.instance()
    tip = HoverTip(); _installed = _TipFilter(tip)
    for w in app.topLevelWidgets():
        _watch_widget(w)
    # New top-level windows (viewer, dialogs) appear over time — rescan lazily.
    scan = QTimer(app)
    scan.setInterval(700)
    scan.timeout.connect(lambda: [_watch_widget(w) for w in app.topLevelWidgets()])
    scan.start()
    return tip

def tip(widget: QWidget, title: str, description: str = "", shortcut: str = ""):
    """Convenience: set a structured tip on any widget."""
    widget.setToolTip("\n".join(x for x in (title, description, f"[{shortcut}]" if shortcut else "") if x))
