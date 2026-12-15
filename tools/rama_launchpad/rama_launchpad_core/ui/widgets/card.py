"""App card widget for Rama Launchpad."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from rama_launchpad_core.ui.window import Launchpad
from urllib.parse import urlparse

try:
    from PySide6.QtCore import QPointF, QRectF, Qt, QEasingCurve, QVariantAnimation, QUrl
    from PySide6.QtGui import QColor, QCursor, QDesktopServices, QGuiApplication, QPainter, QPainterPath, QPen, QRadialGradient
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget

    from rama_launchpad_core.ui.constants import ACCENT, C, KIND_LABEL, STATE_COLORS
    from rama_launchpad_core.ui.styles import _menu_qss
    from rama_launchpad_core.ui.utils import _alpha, _mix, _restyle
    from rama_launchpad_core.ui.widgets.common import _Dot

    class _AppCard(QWidget):
        """One launchable app. Custom-painted: hover glow, accent rail, live state."""

        def __init__(self, spec: dict, shell: "Launchpad", index: int) -> None:
            super().__init__()
            self.spec, self.shell, self.state, self._hover = spec, shell, "off", 0.0
            self.accent = QColor(ACCENT.get(spec.get("section", ""), "#6cc7ff"))
            self.setObjectName("lpCard"); self.setFixedHeight(74)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            tip = f"{spec['name']}" + (f" — press {index + 1}" if index < 9 else "")
            self.setToolTip(tip + "\nClick for details · double-click to launch · right-click for more")
            self._anim = QVariantAnimation(self); self._anim.setDuration(170)
            self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._anim.valueChanged.connect(self._set_hover)

            v = QVBoxLayout(self); v.setContentsMargins(9, 5, 9, 5); v.setSpacing(2)
            top = QHBoxLayout(); top.setSpacing(6)
            glyph = QLabel(spec["glyph"]); glyph.setObjectName("lpGlyph")
            glyph.setFixedSize(24, 24); glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
            a = self.accent
            glyph.setStyleSheet(f"background: rgba({a.red()},{a.green()},{a.blue()},38); color: {a.name()};")
            top.addWidget(glyph)
            mid = QVBoxLayout(); mid.setSpacing(3)
            name = QLabel(spec["name"]); name.setObjectName("lpName"); mid.addWidget(name)
            sr = QHBoxLayout(); sr.setSpacing(6)
            self.dot = _Dot(); self.status = QLabel("checking…"); self.status.setObjectName("lpStatus")
            self.status.setWordWrap(True)
            sr.addWidget(self.dot); sr.addWidget(self.status, 1)
            mid.addLayout(sr)
            top.addLayout(mid, 1)
            self.pin_btn = QPushButton("☆"); self.pin_btn.setObjectName("lpPin")
            self.pin_btn.setCheckable(True); self.pin_btn.setFixedSize(20, 20)
            self.pin_btn.setToolTip("Pin to top"); self.pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.pin_btn.toggled.connect(lambda on: shell.set_pinned(spec["key"], on))
            top.addWidget(self.pin_btn, 0, Qt.AlignmentFlag.AlignTop)
            v.addLayout(top)

            chips = QHBoxLayout(); chips.setSpacing(6)
            self.chips: dict[str, QLabel] = {}
            port = urlparse(spec.get("url") or spec.get("probe") or "").port
            for key, text in (("kind", KIND_LABEL.get(spec["kind"], "")),
                              ("port", f":{port}" if port else ""), ("ms", ""), ("up", "")):
                c = QLabel(text); c.setObjectName("lpChip"); c.setVisible(bool(text))
                chips.addWidget(c); self.chips[key] = c
            row = QHBoxLayout(); row.setSpacing(4)
            row.addLayout(chips)
            row.addStretch(1)
            self.launch_btn = QPushButton("Open" if spec["kind"] == "link" else "Launch")
            self.launch_btn.setObjectName("lpLaunch"); self.launch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.launch_btn.setFixedHeight(22)
            self.launch_btn.clicked.connect(self.primary)
            self.stop_btn = QPushButton("Stop"); self.stop_btn.setObjectName("lpGhost")
            self.stop_btn.setFixedHeight(22)
            self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.stop_btn.clicked.connect(lambda: shell.stop(spec["key"]))
            # stoppable = card-level opt-out; visibility still follows live can_stop
            # so daemonload (model unload) can show Stop when a model is loaded.
            self.stoppable = (spec.get("stop", True) and
                              spec["kind"] not in ("link", "terminal"))
            self.stop_btn.setVisible(False)
            more = QPushButton("⋯"); more.setObjectName("lpMore"); more.setCursor(Qt.CursorShape.PointingHandCursor)
            more.setFixedSize(24, 22)
            more.setToolTip("More actions"); more.clicked.connect(lambda: self._menu(QCursor.pos()))
            row.addWidget(self.launch_btn); row.addWidget(self.stop_btn)
            if index < 9:
                k = QLabel(str(index + 1)); k.setObjectName("lpIndex"); k.setToolTip(f"Press {index + 1} to launch")
                row.addWidget(k)
            row.addWidget(more); v.addLayout(row)

        # -- painting & hover -----------------------------------------------------
        def _set_hover(self, t) -> None:
            self._hover = float(t); self.update()

        def _go(self, t: float) -> None:
            from rama_launchpad_core.ui import signals
            if not signals.ANIMATIONS:
                self._set_hover(t); return
            self._anim.stop(); self._anim.setStartValue(self._hover); self._anim.setEndValue(t); self._anim.start()

        def enterEvent(self, e) -> None:
            self._go(1.0); super().enterEvent(e)

        def leaveEvent(self, e) -> None:
            self._go(0.0); super().leaveEvent(e)

        def paintEvent(self, _e) -> None:
            p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
            h = self._hover; r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            path = QPainterPath(); path.addRoundedRect(r, 15, 15)
            p.fillPath(path, _mix(C["card"], C["card_hi"], h))
            wash = QRadialGradient(r.topLeft() + QPointF(40, 14), r.width() * .85)
            wash.setColorAt(0, _alpha(self.accent, int(14 + 30 * h))); wash.setColorAt(1, _alpha(self.accent, 0))
            p.fillPath(path, wash)
            b = QColor(C["line"])
            tone = STATE_COLORS.get(self.state)
            if tone: b = _mix(b, tone, .55)
            b = _mix(b, self.accent, .65 * h)
            p.setPen(QPen(b, 1.0 + .5 * h)); p.drawPath(path)
            p.save(); p.setClipPath(path)
            p.fillRect(QRectF(r.left(), r.top(), 3.5, r.height()), _alpha(self.accent, int(70 + 150 * h)))
            p.restore()

        # -- actions ---------------------------------------------------------------
        def primary(self) -> None:
            k = self.spec["kind"]
            if k == "daemonload":
                self.shell.unload_model() if getattr(self, "_unload", False) else self.shell.load_model()
            elif k == "web" and self.state == "up":
                QDesktopServices.openUrl(QUrl(self.spec["url"]))
            else:
                self.shell.launch(self.spec)

        def mouseReleaseEvent(self, e) -> None:
            # Clicks on the card body (buttons consume their own) open the details drawer.
            if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
                self.shell.show_details(self.spec["key"])
            super().mouseReleaseEvent(e)

        def mouseDoubleClickEvent(self, e) -> None:
            if self.launch_btn.isEnabled(): self.primary()

        def contextMenuEvent(self, e) -> None:
            self._menu(e.globalPos())

        def _menu(self, pos) -> None:
            s, m = self.spec, QMenu(self)
            m.setStyleSheet(_menu_qss())
            go = m.addAction("Open" if s["kind"] == "link" or (s["kind"] == "web" and self.state == "up") else "Launch")
            go.setEnabled(self.launch_btn.isEnabled()); go.triggered.connect(self.primary)
            if self.stoppable or self._snap_can_stop():
                st = m.addAction("Stop"); st.setEnabled(self.stop_btn.isEnabled())
                st.triggered.connect(lambda: self.shell.stop(s["key"]))
                rs = m.addAction("Restart"); rs.setEnabled(self.stop_btn.isEnabled())
                rs.triggered.connect(lambda: self.shell.restart(s))
            if s["kind"] == "daemonload":
                m.addAction("Select Models…").triggered.connect(self.shell.select_models)
            m.addAction("Details…").triggered.connect(lambda: self.shell.show_details(s["key"]))
            m.addSeparator()
            if isinstance(s.get("cmd"), list):
                import shlex
                m.addAction("Copy command").triggered.connect(
                    lambda: (QGuiApplication.clipboard().setText(shlex.join(map(str, s["cmd"]))),
                             self.shell.lp_say("Command copied", "ok")))
            if s.get("url"):
                m.addAction("Open in browser").triggered.connect(lambda: QDesktopServices.openUrl(QUrl(s["url"])))
                m.addAction("Copy URL").triggered.connect(
                    lambda: (QGuiApplication.clipboard().setText(s["url"]), self.shell.lp_say("URL copied", "ok")))
            log = self.shell.log_dir / f"{s['key']}.log"
            if log.exists():
                m.addAction("Show log").triggered.connect(lambda: self.shell.show_details(s["key"]))
            m.addAction("Unpin" if self.pin_btn.isChecked() else "Pin to top").triggered.connect(
                lambda: self.pin_btn.setChecked(not self.pin_btn.isChecked()))
            m.exec(pos)

        def _snap_can_stop(self) -> bool:
            return bool(self.shell._snap.get(self.spec["key"], {}).get("can_stop"))

        def set_pinned(self, on: bool) -> None:
            self.pin_btn.blockSignals(True); self.pin_btn.setChecked(on); self.pin_btn.blockSignals(False)
            self.pin_btn.setText("★" if on else "☆"); self.pin_btn.setProperty("on", on); _restyle(self.pin_btn)

        def apply(self, s: dict, uptime: str) -> None:
            self._unload = bool(s.get("unload")); self.state = s["state"]; self.dot.set_state(self.state)
            self.status.setText(s["text"]); self.status.setProperty("tone", self.state); _restyle(self.status)
            self.launch_btn.setText(s["btn"].replace("&", "&&")); self.launch_btn.setEnabled(s["can_launch"])
            self.launch_btn.setToolTip(s["problem"] or "")
            self.stop_btn.setEnabled(s["can_stop"])
            self.stop_btn.setVisible(bool(s["can_stop"]))
            self.chips["ms"].setText(f"{s['ms']} ms" if s["ms"] is not None else "")
            self.chips["ms"].setVisible(s["ms"] is not None)
            self.chips["up"].setText(f"up {uptime}" if uptime else ""); self.chips["up"].setVisible(bool(uptime))
            self.update()
except ImportError:
    class _AppCard:
        pass
