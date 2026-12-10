"""Composer: the reusable composite input widget.

Layout (top to bottom)::

    +----------------------------------------------------------+
    |  header slot   (ChangesBar by default, add your own)     |
    |  +----------------------------------------------------+  |
    |  | attachment strip                                   |  |
    |  | auto-growing prompt                                |  |
    |  | [+] [/] [mode chip] [model chip]      (spin) (send)|  |
    |  +----------------------------------------------------+  |
    |  footer slot                                             |
    +----------------------------------------------------------+

Everything is a slot: hosts can add widgets to the header, footer and both
sides of the toolbar, and wire behaviour through signals.
"""
from __future__ import annotations

import os
import random
import tempfile
from typing import Optional, Sequence

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QImage, QTextCursor
from PySide6.QtWidgets import (QFileDialog, QFrame, QGraphicsDropShadowEffect,
                               QHBoxLayout, QVBoxLayout, QWidget)

from .attachments import Attachment, AttachmentStrip
from .changes_bar import ChangesBar
from .primitives import Chip, IconButton, SendButton, Spinner
from .prompt_edit import PromptEdit
from .slash import SlashCommand, SlashPopup
from .theme import Theme, current_theme

DEFAULT_MODES = [("ask", "Ask Permissions"), ("auto-edit", "Auto-edit"),
                 ("bypass", "Bypass Permissions")]


class Composer(QFrame):
    # --- signals the host app connects to ---------------------------------
    submitted = Signal(str, list)         # text, list[Attachment]
    stopRequested = Signal()
    textChanged = Signal(str)
    attachmentsChanged = Signal(list)
    commandTriggered = Signal(str, str)   # command name, args text
    modeChanged = Signal(str)
    modelChanged = Signal(str)
    addRequested = Signal()               # the "+" button
    quickReviewRequested = Signal()
    viewChangesRequested = Signal()
    changesDismissed = Signal()

    def __init__(self, parent: Optional[QWidget] = None, *,
                 theme: Optional[Theme] = None,
                 placeholder: str = "Message…",
                 tips: Sequence[str] = (),
                 enter_sends: bool = True,
                 allow_queue: bool = True,
                 clear_on_submit: bool = True,
                 default_controls: bool = True,
                 builtin_attach_dialog: bool = True,
                 elevated: bool = True):
        super().__init__(parent)
        self.setObjectName("ComposerShell")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._theme = theme or current_theme()
        self._placeholder = placeholder
        self._tips = list(tips)
        self._allow_queue = allow_queue
        self._clear_on_submit = clear_on_submit
        self._attach_dialog = builtin_attach_dialog
        self._busy = False
        self._commands: list[SlashCommand] = []
        self._attachments: list[Attachment] = []

        # ---- skeleton ----------------------------------------------------
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 8)
        root.setSpacing(6)

        self._header = QVBoxLayout()
        self._header.setSpacing(0)
        self.changes = ChangesBar()
        self.changes.hide()                    # shown by set_changes(n>0)
        self._header.addWidget(self.changes)
        root.addLayout(self._header)

        self._card = QFrame()
        self._card.setObjectName("ComposerCard")
        self._card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card = QVBoxLayout(self._card)
        card.setContentsMargins(18, 14, 12, 10)
        card.setSpacing(4)

        self.strip = AttachmentStrip()
        self.prompt = PromptEdit()
        self.prompt.set_enter_sends(enter_sends)
        card.addWidget(self.strip)
        card.addWidget(self.prompt)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._left = QHBoxLayout()
        self._left.setSpacing(2)
        self._right = QHBoxLayout()
        self._right.setSpacing(8)
        bar.addLayout(self._left)
        bar.addStretch(1)
        bar.addLayout(self._right)
        card.addLayout(bar)
        root.addWidget(self._card)

        self._footer = QVBoxLayout()
        self._footer.setSpacing(0)
        root.addLayout(self._footer)

        # ---- right cluster: spinner + send --------------------------------
        self.spinner = Spinner()
        self.spinner.hide()
        self.send_button = SendButton()
        self._right.addWidget(self.spinner)
        self._right.addWidget(self.send_button)

        # ---- default left cluster ----------------------------------------
        self.add_button = self.slash_button = None
        self.mode_chip = self.model_chip = None
        if default_controls:
            self.add_button = IconButton("plus", "Attach files")
            self.slash_button = IconButton("slash", "Commands")
            self.mode_chip = Chip(DEFAULT_MODES, "bypass", icon_name="shield_x",
                                  max_text_width=120)
            self.model_chip = Chip((), None, max_text_width=150)
            self.model_chip.hide()             # shown once set_models() is called
            for w in (self.add_button, self.slash_button,
                      self.mode_chip, self.model_chip):
                self._left.addWidget(w)
            self.add_button.clicked.connect(self._on_add)
            self.slash_button.clicked.connect(self._on_slash_button)
            self.mode_chip.valueChanged.connect(self.modeChanged)
            self.model_chip.valueChanged.connect(self.modelChanged)

        # ---- popup + elevation ---------------------------------------------
        self._popup = SlashPopup(self)
        self._popup.chosen.connect(self._accept_command)
        self._shadow: Optional[QGraphicsDropShadowEffect] = None
        if elevated:
            self._shadow = QGraphicsDropShadowEffect(self._card)
            self._shadow.setBlurRadius(18)
            self._shadow.setOffset(0, 2)
            self._card.setGraphicsEffect(self._shadow)

        # ---- wiring ------------------------------------------------------
        self.prompt.textChanged.connect(self._on_text_changed)
        self.prompt.submitRequested.connect(self._on_enter)
        self.prompt.filesPasted.connect(self.add_attachments)
        self.prompt.imagePasted.connect(self._on_image_pasted)
        self.prompt.installEventFilter(self)
        self.strip.removed.connect(self.remove_attachment)
        self.send_button.clicked.connect(self._on_send_clicked)
        self.changes.quickReviewRequested.connect(self.quickReviewRequested)
        self.changes.viewChangesRequested.connect(self.viewChangesRequested)
        self.changes.dismissed.connect(self.changesDismissed)

        self.set_theme(self._theme)
        self._pick_placeholder()
        self._update_state()

    # =====================================================================
    # Slots for building apps
    # =====================================================================
    def add_toolbar_widget(self, widget: QWidget, side: str = "left",
                           index: Optional[int] = None) -> QWidget:
        """Place any widget in the toolbar. side is "left" or "right"."""
        lay = self._left if side == "left" else self._right
        if index is None:
            index = lay.count() if side == "left" else 0
        lay.insertWidget(index, widget)
        if hasattr(widget, "apply_theme"):
            widget.apply_theme(self._theme)
        return widget

    def add_header_widget(self, widget: QWidget) -> QWidget:
        self._header.addWidget(widget)
        if hasattr(widget, "apply_theme"):
            widget.apply_theme(self._theme)
        return widget

    def add_footer_widget(self, widget: QWidget) -> QWidget:
        self._footer.addWidget(widget)
        if hasattr(widget, "apply_theme"):
            widget.apply_theme(self._theme)
        return widget

    # =====================================================================
    # Configuration
    # =====================================================================
    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        t = theme
        self.setStyleSheet(
            f"#ComposerShell{{background:{t.shell};border-radius:{t.radius_shell}px;}}"
            f"#ComposerCard{{background:{t.card};border-radius:{t.radius_card}px;}}")
        if self._shadow:
            self._shadow.setColor(QColor(*t.shadow))
        for w in self.findChildren(QWidget):
            fn = getattr(w, "apply_theme", None)
            if callable(fn):
                fn(theme)

    def theme(self) -> Theme:
        return self._theme

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        self._pick_placeholder()

    def set_tips(self, tips: Sequence[str]) -> None:
        self._tips = list(tips)
        self._pick_placeholder()

    def set_enter_sends(self, enabled: bool) -> None:
        self.prompt.set_enter_sends(enabled)

    def set_modes(self, items: Sequence[tuple[str, str]],
                  current: Optional[str] = None) -> None:
        if self.mode_chip:
            self.mode_chip.set_items(items, current)

    def set_models(self, items: Sequence[tuple[str, str]],
                   current: Optional[str] = None) -> None:
        if self.model_chip:
            self.model_chip.set_items(items, current)
            self.model_chip.setVisible(bool(items))

    def mode(self) -> Optional[str]:
        return self.mode_chip.value() if self.mode_chip else None

    def model(self) -> Optional[str]:
        return self.model_chip.value() if self.model_chip else None

    def set_commands(self, commands: Sequence[SlashCommand]) -> None:
        self._commands = list(commands)

    def add_command(self, command: SlashCommand) -> None:
        self._commands.append(command)

    def set_changes(self, files: int, added: int = 0, removed: int = 0) -> None:
        self.changes.set_changes(files, added, removed)

    # =====================================================================
    # State
    # =====================================================================
    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.spinner.setVisible(busy)
        self.spinner.start() if busy else self.spinner.stop()
        self._update_state()

    def is_busy(self) -> bool:
        return self._busy

    def text(self) -> str:
        return self.prompt.toPlainText()

    def set_text(self, text: str) -> None:
        self.prompt.setPlainText(text)
        self.prompt.moveCursor(QTextCursor.MoveOperation.End)

    def clear(self) -> None:
        self.prompt.clear()
        self.clear_attachments()
        self._pick_placeholder()

    def focus_input(self) -> None:
        self.prompt.setFocus()

    def submit(self) -> None:
        self._submit()

    # =====================================================================
    # Attachments
    # =====================================================================
    def attachments(self) -> list[Attachment]:
        return list(self._attachments)

    def add_attachment(self, path: str) -> None:
        self.add_attachments([path])

    def add_attachments(self, paths: Sequence[str]) -> None:
        known = {a.path for a in self._attachments}
        for p in paths:
            if p and p not in known:
                self._attachments.append(Attachment.from_path(p))
                known.add(p)
        self._attachments_changed()

    def remove_attachment(self, index: int) -> None:
        if 0 <= index < len(self._attachments):
            del self._attachments[index]
            self._attachments_changed()

    def clear_attachments(self) -> None:
        if self._attachments:
            self._attachments.clear()
            self._attachments_changed()

    def _attachments_changed(self) -> None:
        self.strip.set_attachments(self._attachments)
        self.attachmentsChanged.emit(self.attachments())
        self._update_state()

    def _on_image_pasted(self, img: QImage) -> None:
        fd, path = tempfile.mkstemp(prefix="composer_", suffix=".png")
        os.close(fd)
        if img.save(path, "PNG"):
            self.add_attachment(path)

    def _on_add(self) -> None:
        self.addRequested.emit()
        if self._attach_dialog:
            paths, _ = QFileDialog.getOpenFileNames(self, "Attach files")
            if paths:
                self.add_attachments(paths)

    # =====================================================================
    # Submit / stop / slash commands
    # =====================================================================
    def _has_content(self) -> bool:
        return bool(self.prompt.toPlainText().strip() or self._attachments)

    def _update_state(self) -> None:
        has = self._has_content()
        if self._busy and not (has and self._allow_queue):
            self.send_button.set_mode("stop")
            self.send_button.setEnabled(True)
        else:
            self.send_button.set_mode("send")
            self.send_button.setEnabled(has and (not self._busy or self._allow_queue))

    def _on_send_clicked(self) -> None:
        if self.send_button.mode() == "stop":
            self.stopRequested.emit()
        else:
            self._submit()

    def _on_enter(self) -> None:
        if self._popup.isVisible():
            return                                   # handled by the event filter
        if self._busy and not self._allow_queue:
            return
        self._submit()

    def _find_command(self, text: str) -> tuple[Optional[SlashCommand], str]:
        if not text.startswith("/"):
            return None, ""
        parts = text[1:].split(None, 1)
        if not parts:
            return None, ""
        name = parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""
        for c in self._commands:
            if c.name.lower() == name:
                return c, args
        return None, ""

    def _run_command(self, cmd: SlashCommand, args: str) -> None:
        self.commandTriggered.emit(cmd.name, args)
        if cmd.callback:
            cmd.callback(args)

    def _submit(self) -> None:
        text = self.prompt.toPlainText().strip()
        atts = self.attachments()
        if not text and not atts:
            return
        cmd, args = self._find_command(text)
        if cmd and not atts:
            self._popup.hide()
            self.prompt.clear()
            self._run_command(cmd, args)
            return
        self.prompt.remember(text)
        self.submitted.emit(text, atts)
        if self._clear_on_submit:
            self.clear()

    def _on_slash_button(self) -> None:
        if not self.prompt.toPlainText().startswith("/"):
            self.prompt.setPlainText("/")
        self.prompt.moveCursor(QTextCursor.MoveOperation.End)
        self.focus_input()

    def _on_text_changed(self) -> None:
        t = self.prompt.toPlainText()
        self.textChanged.emit(t)
        self._update_state()
        if t.startswith("/") and " " not in t and "\n" not in t and self._commands:
            q = t[1:].lower()
            hits = [c for c in self._commands if q in c.name.lower()]
            hits.sort(key=lambda c: (not c.name.lower().startswith(q), c.name))
            if hits:
                self._popup.set_commands(hits)
                self._popup.show_above(self._card)
                return
        self._popup.hide()

    def _accept_command(self, cmd: Optional[SlashCommand]) -> None:
        if cmd is None:
            return
        self._popup.hide()
        if cmd.takes_args:
            self.set_text(f"/{cmd.name} ")
        else:
            self.prompt.clear()
            self._run_command(cmd, "")
        self.focus_input()

    def _pick_placeholder(self) -> None:
        self.prompt.setPlaceholderText(
            random.choice(self._tips) if self._tips else self._placeholder)

    # =====================================================================
    # Key interception for the popup + Esc-to-stop
    # =====================================================================
    def eventFilter(self, obj, ev) -> bool:
        if obj is self.prompt:
            if ev.type() == QEvent.Type.KeyPress:
                k = ev.key()
                if self._popup.isVisible():
                    if k == Qt.Key.Key_Up:
                        self._popup.move_selection(-1)
                        return True
                    if k == Qt.Key.Key_Down:
                        self._popup.move_selection(1)
                        return True
                    if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                        self._accept_command(self._popup.current_command())
                        return True
                    if k == Qt.Key.Key_Escape:
                        self._popup.hide()
                        return True
                elif k == Qt.Key.Key_Escape and self._busy:
                    self.stopRequested.emit()
                    return True
            elif ev.type() == QEvent.Type.FocusOut:
                self._popup.hide()
        return super().eventFilter(obj, ev)

    def hideEvent(self, ev) -> None:
        self._popup.hide()
        super().hideEvent(ev)
