"""Workspace rail widget for Rama Launchpad."""
from __future__ import annotations

try:
    from PySide6.QtCore import QEasingCurve, QRectF, Signal, Qt, QVariantAnimation
    from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
    from PySide6.QtWidgets import QSizePolicy, QWidget

    from rama_launchpad_core.ui.constants import C

    class _Rail(QWidget):
        """v5 workspace-switcher track: one rounded rail, labels inside, a pill
        that slides to the active item (same chrome as Rashell's top rail
        Railing). Colours come from the launchpad palette `C`, so it follows
        every theme restyle."""
        activated = Signal(str)
        H = 30
        PAD = 3
        HPAD = 16

        def __init__(self, items: list[tuple[str, str]], parent=None) -> None:
            super().__init__(parent)
            self.items = items
            self.labels = [label for _key, label in items]
            self.current = 0
            self.hover = -1
            self.pos_f = 0.0
            self.setMouseTracking(True)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFixedHeight(self.H)
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self._font = self.font()
            self._font.setPointSizeF(10.0)
            self._font.setWeight(QFont.Weight.Medium)
            self._anim = QVariantAnimation(self)
            self._anim.setDuration(300)
            self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._anim.valueChanged.connect(lambda v: self._on_anim(float(v)))
            w = self._item_rects()[-1].right() + self.PAD
            self.setFixedWidth(int(w) + 2)

        # -- geometry ---------------------------------------------------------
        def _item_rects(self):
            fm = QFontMetrics(self._font)
            x, rects = float(self.PAD), []
            for t in self.labels:
                w = fm.horizontalAdvance(t) + self.HPAD * 2
                rects.append(QRectF(x, self.PAD, w, self.H - self.PAD * 2))
                x += w
            return rects

        def _pill_rect(self):
            rects = self._item_rects()
            i = max(0, min(len(rects) - 1, int(self.pos_f)))
            j = min(len(rects) - 1, i + 1)
            t = self.pos_f - i
            left = rects[i].left() + (rects[j].left() - rects[i].left()) * t
            right = rects[i].right() + (rects[j].right() - rects[i].right()) * t
            return QRectF(left, rects[0].top(), right - left, rects[0].height())

        # -- interaction ------------------------------------------------------
        def _index_at(self, pt) -> int:
            for i, r in enumerate(self._item_rects()):
                if r.contains(pt):
                    return i
            return -1

        def mouseMoveEvent(self, e) -> None:
            h = self._index_at(e.position())
            if h != self.hover:
                self.hover = h
                self.update()

        def leaveEvent(self, _e) -> None:
            self.hover = -1
            self.update()

        def mousePressEvent(self, e) -> None:
            i = self._index_at(e.position())
            if i >= 0 and e.button() == Qt.MouseButton.LeftButton:
                self.set_current(i)

        def set_current(self, i: int) -> None:
            if i == self.current:
                return
            self.current = i
            self._anim.stop()
            self._anim.setStartValue(float(self.pos_f))
            self._anim.setEndValue(float(i))
            self._anim.start()
            self.activated.emit(self.items[i][0])

        def _on_anim(self, v: float) -> None:
            self.pos_f = v
            self.update()

        # -- painting ---------------------------------------------------------
        def paintEvent(self, _e) -> None:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            full = QRectF(self.rect())
            p.setBrush(QColor(C["bg1"]))
            p.drawRoundedRect(full, full.height() / 2, full.height() / 2)

            pill = self._pill_rect()
            p.setBrush(QColor(C["card_hi"]))
            p.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)

            p.setFont(self._font)
            text = QColor(C["text"]); muted = QColor(C["muted"]); hover = QColor(C["text"])
            for i, r in enumerate(self._item_rects()):
                closeness = max(0.0, 1.0 - abs(self.pos_f - i))
                base = hover if i == self.hover else muted
                col = QColor(
                    int(base.red() + (text.red() - base.red()) * closeness),
                    int(base.green() + (text.green() - base.green()) * closeness),
                    int(base.blue() + (text.blue() - base.blue()) * closeness),
                )
                p.setPen(col)
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.labels[i])
except ImportError:
    class _Rail:
        pass
