"""Code block widget for PySide6: smooth scrolling, edge fades, copy, streaming,
and a "jump to latest" button.

    block = CodeBlock(code, language="python")
    block.append_code(chunk)   # streaming
    block.finish_stream()

Requires PySide6. Pygments is optional (syntax colours).
Run this file directly for a demo.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import (
    QElapsedTimer, QObject, QPointF, QPropertyAnimation, Qt, QTimer,
)
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication,
    QLinearGradient, QPainter, QTextCharFormat, QTextCursor, QTextOption,
)
from PySide6.QtWidgets import (
    QApplication, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

try:
    from pygments.lexers import get_lexer_by_name
    from pygments.token import Token
    from pygments.util import ClassNotFound
except ImportError:  # plain text fallback
    get_lexer_by_name = None


# ── Theme ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class CodeTheme:
    bg: str = "#14161c"
    header: str = "#1a1d25"
    border: str = "#282c37"
    text: str = "#d7dae0"
    muted: str = "#858b99"
    selection: str = "#324a6d"
    thumb: str = "#3a4050"
    keyword: str = "#c792ea"
    string: str = "#a5d6a7"
    number: str = "#f7a072"
    comment: str = "#6b7280"
    function: str = "#82aaff"
    type: str = "#ffcb6b"
    operator: str = "#89ddff"


DARK = CodeTheme()
LIGHT = CodeTheme(
    bg="#fafbfc", header="#f1f3f6", border="#dde1e7", text="#24292f",
    muted="#656d76", selection="#cfe3ff", thumb="#c5cad3", keyword="#8250df",
    string="#0a6e31", number="#b35900", comment="#6e7781",
    function="#0550ae", type="#953800", operator="#0a627a",
)


# ── Smooth scrolling ─────────────────────────────────────────────────────

class SmoothScroller(QObject):
    """Eases one scrollbar toward a target, independent of frame rate."""

    def __init__(self, bar, parent: QObject, speed: float = 16.0):
        super().__init__(parent)
        self._bar = bar
        self._speed = speed  # higher = snappier
        self._pos = self._target = 0.0
        self._last = 0
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(8)
        self._timer.timeout.connect(self._tick)

    def stop(self) -> None:
        self._timer.stop()

    def scroll_by(self, delta: float, animate: bool = True) -> bool:
        """Returns False if already at the edge, so the parent can scroll."""
        bar = self._bar
        low, high = bar.minimum(), bar.maximum()
        if not self._timer.isActive() or bar.value() != self._last:
            self._pos = self._target = float(bar.value())
            self._last = bar.value()
        # Reversing direction should respond at once, not unwind the queue.
        if (self._target - self._pos) * delta < 0:
            self._target = self._pos
        target = min(max(self._target + delta, low), high)
        if target == self._target:
            # Still gliding into the edge: keep the event. Settled: release it.
            return self._timer.isActive() and self._target != self._pos
        self._target = target

        if not animate:
            self.stop()
            bar.setValue(round(target))
            self._pos, self._last = target, bar.value()
        elif not self._timer.isActive():
            self._clock.start()
            self._timer.start()
        return True

    def to_end(self) -> None:
        """Glide to the bottom/right. Safe to call again as content grows."""
        bar = self._bar
        if not self._timer.isActive() or bar.value() != self._last:
            self._pos = float(bar.value())
            self._last = bar.value()
        self._target = float(bar.maximum())
        if self._target != self._pos and not self._timer.isActive():
            self._clock.start()
            self._timer.start()

    def _tick(self) -> None:
        bar = self._bar
        if bar.value() != self._last:  # user dragged the bar or used keys
            self.stop()
            return
        dt = min(self._clock.restart() / 1000.0, 0.05)
        self._target = min(max(self._target, bar.minimum()), bar.maximum())
        self._pos += (self._target - self._pos) * (1.0 - math.exp(-dt * self._speed))
        done = abs(self._target - self._pos) < 0.5
        if done:
            self._pos = self._target
        bar.setValue(round(self._pos))
        self._last = bar.value()
        if done:
            self.stop()


def handle_wheel(event, vertical: SmoothScroller, horizontal: SmoothScroller,
                 notch_px: float = 72.0) -> None:
    """Shared wheel/trackpad routing. Ignores the event when nothing can move."""
    if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
        event.ignore()
        return

    pixels, angle = event.pixelDelta(), event.angleDelta()
    # Trackpads report pixels and are already smooth. X11 values are unreliable.
    precise = not pixels.isNull() and QGuiApplication.platformName() != "xcb"
    if precise:
        dx, dy = float(pixels.x()), float(pixels.y())
    else:
        dx, dy = angle.x() / 120 * notch_px, angle.y() / 120 * notch_px

    if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and not dx:
        dx, dy = dy, 0.0

    # Lock to the dominant axis so a slightly diagonal swipe isn't swallowed.
    if abs(dx) > abs(dy):
        moved = horizontal.scroll_by(-dx, animate=not precise)
    elif dy:
        moved = vertical.scroll_by(-dy, animate=not precise)
    else:
        moved = False
    event.setAccepted(moved)


class SmoothScrollArea(QScrollArea):
    """Drop-in QScrollArea for the page or chat list that holds code blocks."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v = SmoothScroller(self.verticalScrollBar(), self)
        self._h = SmoothScroller(self.horizontalScrollBar(), self)

    def wheelEvent(self, event):
        handle_wheel(event, self._v, self._h, notch_px=100)


# ── Edge fades ───────────────────────────────────────────────────────────

class _FadeOverlay(QWidget):
    """Gradients over the viewport edges that hint at hidden content."""

    def __init__(self, view: QTextEdit, color: str, size: int = 28):
        super().__init__(view)
        self._view = view
        self._color = QColor(color)
        self._size = size
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event):
        h = self._view.horizontalScrollBar()
        v = self._view.verticalScrollBar()
        w, ht, s = self.width(), self.height(), self._size
        painter = QPainter(self)

        def fade(hidden, x, y, width, height, start, end):
            # Strength grows with hidden distance, so fades never pop in.
            strength = min(max(hidden / s, 0.0), 1.0)
            if strength <= 0:
                return
            gradient = QLinearGradient(QPointF(*start), QPointF(*end))
            for stop, alpha in ((0.0, 1.0), (0.35, 0.72), (0.7, 0.25), (1.0, 0.0)):
                color = QColor(self._color)
                color.setAlphaF(alpha * strength)
                gradient.setColorAt(stop, color)
            painter.fillRect(x, y, width, height, gradient)

        fade(v.value() - v.minimum(), 0, 0, w, s, (0, 0), (0, s))
        fade(v.maximum() - v.value(), 0, ht - s, w, s, (0, ht), (0, ht - s))
        fade(h.value() - h.minimum(), 0, 0, s, ht, (0, 0), (s, 0))
        fade(h.maximum() - h.value(), w - s, 0, s, ht, (w, 0), (w - s, 0))


# ── Jump to latest ───────────────────────────────────────────────────────

class _JumpButton(QPushButton):
    """Floating pill that fades in and out."""

    def __init__(self, parent: QWidget):
        super().__init__("↓  Latest", parent)
        self.setObjectName("Jump")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(26)
        self._wanted = False
        self._effect = QGraphicsOpacityEffect(self, opacity=0.0)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(160)
        self._fade.finished.connect(self._faded)
        self.hide()

    def set_wanted(self, wanted: bool) -> None:
        if wanted == self._wanted:
            return
        self._wanted = wanted
        self._fade.stop()
        self._effect.setEnabled(True)
        # Let clicks through while fading out.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not wanted)
        if wanted:
            self.show()
            self.raise_()
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(1.0 if wanted else 0.0)
        self._fade.start()

    def _faded(self) -> None:
        if self._wanted:
            self._effect.setEnabled(False)  # crisp text once fully visible
        else:
            self.hide()


# ── Code view ────────────────────────────────────────────────────────────

class _CodeView(QTextEdit):
    # QTextEdit, not QPlainTextEdit: the latter scrolls vertically by whole
    # lines, which makes pixel-smooth scrolling impossible.

    def __init__(self, theme: CodeTheme, max_height: int, parent=None):
        super().__init__(parent)
        self._max_height = max_height
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.setWordWrapMode(QTextOption.WrapMode.NoWrap)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard)

        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setFamilies(["JetBrains Mono", "Cascadia Code", "SF Mono",
                          "Menlo", "Consolas", font.family()])
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSizeF(10.5)
        self.setFont(font)
        self.document().setDefaultFont(font)
        self.document().setDocumentMargin(14)
        self.setTabStopDistance(4 * QFontMetricsF(font).horizontalAdvance(" "))

        self._v = SmoothScroller(self.verticalScrollBar(), self)
        self._h = SmoothScroller(self.horizontalScrollBar(), self)
        self.fades = _FadeOverlay(self, theme.bg)

        # Follow state. "live" means the block has received streamed code.
        self.live = False
        self.following = False
        self.rendering = False
        self._lines = self._seen_lines = self._last_value = 0
        self.jump = _JumpButton(self)
        self.jump.clicked.connect(self.jump_to_latest)

        v, h = self.verticalScrollBar(), self.horizontalScrollBar()
        v.valueChanged.connect(self._on_scrolled)
        h.valueChanged.connect(lambda *_: self.fades.update())
        v.rangeChanged.connect(lambda *_: self._on_geometry_changed())
        h.rangeChanged.connect(lambda *_: self._on_geometry_changed())
        self.document().documentLayout().documentSizeChanged.connect(
            lambda *_: self._on_geometry_changed())

    # Follow / pause
    def start_live(self) -> None:
        bar = self.verticalScrollBar()
        self.live = True
        self.following = bar.maximum() - bar.value() <= 24
        self._seen_lines = self._lines

    def stop_live(self) -> None:
        self.live = self.following = False
        self._v.stop()

    def jump_to_latest(self) -> None:
        self.following = True
        self._v.to_end()
        self._sync_jump()

    def end_render(self, lines: int) -> None:
        self.rendering = False
        self._lines = lines
        self._last_value = self.verticalScrollBar().value()
        self._follow_tail()
        self._sync_jump()
        self.fades.update()

    def _follow_tail(self) -> None:
        if self.live and self.following and not self.verticalScrollBar().isSliderDown():
            self._v.to_end()

    def _on_scrolled(self, value: int) -> None:
        if self.rendering:
            return
        bottom = self.verticalScrollBar().maximum()
        if value < self._last_value:  # moving up pauses following
            self.following = value >= bottom - 1
        elif value >= bottom - 24:    # about a line from the end resumes it
            self.following = True
        self._last_value = value
        self._sync_jump()
        self.fades.update()

    def _on_geometry_changed(self) -> None:
        if self.rendering:
            return
        self.fit_height()
        self._follow_tail()
        self._sync_jump()

    def _sync_jump(self) -> None:
        bar = self.verticalScrollBar()
        if self.following:
            self._seen_lines = self._lines
        wanted = self.live and not self.following and bar.maximum() - bar.value() > 4
        if wanted:
            new = self._lines - self._seen_lines
            label = f"↓  {new} new line{'s' if new != 1 else ''}" if new > 0 else "↓  Latest"
            if label != self.jump.text():
                self.jump.setText(label)
            self._place_jump()
        self.jump.set_wanted(wanted)

    def _place_jump(self) -> None:
        area = self.viewport().geometry()
        width = self.jump.sizeHint().width()
        self.jump.setGeometry(area.x() + (area.width() - width) // 2,
                              area.y() + area.height() - 34, width, 26)

    # Layout and input
    def fit_height(self) -> None:
        height = math.ceil(self.document().size().height())
        if self.horizontalScrollBar().maximum() > 0:
            height += self.horizontalScrollBar().sizeHint().height()
        height = min(height, self._max_height)
        if height != self.minimumHeight() or height != self.maximumHeight():
            self.setFixedHeight(height)
        self.fades.update()

    def wheelEvent(self, event):
        handle_wheel(event, self._v, self._h)
        delta = event.pixelDelta() if not event.pixelDelta().isNull() else event.angleDelta()
        shift = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        # Pause at once, before the next streamed chunk can pull the view down.
        if event.isAccepted() and not shift and delta.y() > 0 and delta.y() >= abs(delta.x()):
            self.following = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fades.setGeometry(self.viewport().geometry())
        self.fades.raise_()
        self.jump.raise_()
        self._place_jump()
        self.fit_height()


# ── Public widget ────────────────────────────────────────────────────────

class CodeBlock(QFrame):
    def __init__(self, code: str = "", language: str = "text",
                 theme: CodeTheme = DARK, max_height: int = 360, parent=None):
        super().__init__(parent)
        self.setObjectName("CodeBlock")
        self._code = ""
        self._language = language
        self._theme = theme
        self._streaming = False

        self._title = QLabel(language, objectName="Language")
        self._copy = QToolButton(objectName="Copy", text="Copy")
        self._copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy.clicked.connect(self.copy)

        header = QFrame(objectName="Header")
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 6, 8, 6)
        row.addWidget(self._title)
        row.addStretch()
        row.addWidget(self._copy)

        self._view = _CodeView(theme, max_height)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 7)
        layout.setSpacing(0)
        layout.addWidget(header)
        layout.addWidget(self._view)

        # Coalesces streamed chunks into one repaint every 40 ms.
        self._render_timer = QTimer(self, singleShot=True, interval=40)
        self._render_timer.timeout.connect(self._render)
        self._copied_timer = QTimer(self, singleShot=True, interval=1400)
        self._copied_timer.timeout.connect(lambda: self._copy.setText("Copy"))

        self.set_theme(theme)
        self.set_code(code)

    # API
    def code(self) -> str:
        return self._code

    # QPlainTextEdit-compatible helpers for drop-in use
    def toPlainText(self) -> str:
        return self._code

    def clear(self) -> None:
        self.set_code("")

    def appendPlainText(self, text: str) -> None:
        self.append_code(text + "\n")

    def set_code(self, code: str) -> None:
        self._streaming = False
        self._view.stop_live()
        self._code = code.replace("\r\n", "\n").replace("\r", "\n")
        self._render()

    def append_code(self, chunk: str) -> None:
        if not self._streaming:
            self._streaming = True
            self._view.start_live()
        self._code = (self._code + chunk).replace("\r\n", "\n")
        if not self._render_timer.isActive():
            self._render_timer.start()

    def finish_stream(self) -> None:
        self._render_timer.stop()
        self._render()
        self._streaming = False

    def jump_to_latest(self) -> None:
        self._view.jump_to_latest()

    def copy(self) -> None:
        QApplication.clipboard().setText(self._code)
        self._copy.setText("Copied ✓")
        self._copied_timer.start()

    def set_theme(self, theme: CodeTheme) -> None:
        t = self._theme = theme
        self.setStyleSheet(f"""
            #CodeBlock {{ background: {t.bg}; border: 1px solid {t.border};
                          border-radius: 10px; }}
            #Header {{ background: {t.header}; border: none;
                       border-bottom: 1px solid {t.border};
                       border-top-left-radius: 9px; border-top-right-radius: 9px; }}
            #Language {{ color: {t.muted}; background: transparent; }}
            #Copy {{ color: {t.muted}; background: transparent; border: none;
                     border-radius: 5px; padding: 3px 9px; }}
            #Copy:hover {{ color: {t.text}; background: {t.border}; }}
            #Jump {{ color: {t.text}; background: {t.header};
                     border: 1px solid {t.thumb}; border-radius: 13px;
                     padding: 0 12px; }}
            #Jump:hover {{ background: {t.border}; }}
            QTextEdit {{ background: {t.bg}; color: {t.text}; border: none;
                         selection-background-color: {t.selection};
                         selection-color: {t.text}; }}
            QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
            QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; }}
            QScrollBar::handle {{ background: {t.thumb}; border-radius: 3px;
                                  margin: 1px; }}
            QScrollBar::handle:vertical {{ min-height: 28px; }}
            QScrollBar::handle:horizontal {{ min-width: 28px; }}
            QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
            QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
        """)
        self._view.fades.set_color(t.bg)
        if self._code:
            self._render()

    # Rendering
    def _tokens(self):
        """Yields (text, colour) pairs."""
        t = self._theme
        if get_lexer_by_name is None:
            yield self._code, t.text
            return
        try:
            lexer = get_lexer_by_name(self._language, stripnl=False, ensurenl=False)
        except ClassNotFound:
            yield self._code, t.text
            return
        # Most specific first.
        colours = (
            (Token.Comment, t.comment), (Token.Keyword.Type, t.type),
            (Token.Keyword, t.keyword), (Token.Literal.String, t.string),
            (Token.Literal.Number, t.number), (Token.Name.Function, t.function),
            (Token.Name.Class, t.type), (Token.Name.Decorator, t.function),
            (Token.Name.Builtin, t.type), (Token.Name.Tag, t.keyword),
            (Token.Operator, t.operator),
        )
        for kind, text in lexer.get_tokens(self._code):
            yield text, next((c for k, c in colours if kind in k), t.text)

    def _render(self) -> None:
        view = self._view
        v, h = view.verticalScrollBar(), view.horizontalScrollBar()
        old_v, old_h = v.value(), h.value()
        selection = view.textCursor()
        anchor, position = selection.anchor(), selection.position()

        # Scroll animations stay alive: the position is restored below.
        view.rendering = True
        view.setUpdatesEnabled(False)
        view.document().clear()
        cursor = QTextCursor(view.document())
        cursor.beginEditBlock()
        formats: dict[str, QTextCharFormat] = {}
        for text, colour in self._tokens():
            fmt = formats.get(colour)
            if fmt is None:
                fmt = formats[colour] = QTextCharFormat()
                fmt.setForeground(QColor(colour))
            cursor.insertText(text, fmt)
        cursor.endEditBlock()

        if anchor != position:  # keep the reader's selection
            end = view.document().characterCount() - 1
            restored = view.textCursor()
            restored.setPosition(min(anchor, end))
            restored.setPosition(min(position, end), QTextCursor.MoveMode.KeepAnchor)
            view.setTextCursor(restored)

        view.document().size()  # force layout so scroll ranges are current
        view.fit_height()
        v.setValue(old_v)
        h.setValue(old_h)
        view.setUpdatesEnabled(True)
        lines = self._code.count("\n") + (not self._code.endswith("\n")) if self._code else 0
        view.end_render(lines)


# ── Demo ─────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    app = QApplication(sys.argv)

    sample = "\n".join(
        f"def handler_{i}(payload: dict, retries: int = {i}) -> str:\n"
        f'    """A deliberately long line so that horizontal scrolling and the right edge fade are visible."""\n'
        f"    return f\"handled {{payload.get('id')}} after {{retries}} retries\"  # ok\n"
        for i in range(12))

    page = QWidget()
    column = QVBoxLayout(page)
    column.setContentsMargins(24, 24, 24, 24)
    column.setSpacing(16)

    column.addWidget(CodeBlock(sample, "python"))
    column.addWidget(CodeBlock("pip install PySide6 pygments", "bash"))
    live = CodeBlock("", "python", max_height=220)
    column.addWidget(live)
    column.addWidget(CodeBlock(sample, "python", theme=LIGHT, max_height=260))
    column.addStretch()

    area = SmoothScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(page)
    area.setStyleSheet("QScrollArea { background: #0e1015; border: none; }")
    page.setObjectName("Page")
    page.setStyleSheet("#Page { background: #0e1015; }")
    area.resize(720, 640)
    area.setWindowTitle("CodeBlock demo")
    area.show()

    chunks = iter([sample[i:i + 12] for i in range(0, len(sample), 12)])
    feed = QTimer(interval=80)  # slow enough to try scrolling up

    def push():
        chunk = next(chunks, None)
        if chunk is None:
            feed.stop()
            live.finish_stream()
        else:
            live.append_code(chunk)

    feed.timeout.connect(push)
    feed.start()
    sys.exit(app.exec())
