"""Named application actions and a small shortcut registry."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QWidget


@dataclass(frozen=True)
class ActionInfo:
    id: str
    title: str
    category: str
    description: str
    shortcut: str
    action: QAction


class ActionRegistry:
    """Owns named QActions so menus, toolbars and the command palette share them."""

    def __init__(self, parent: QWidget | None = None) -> None:
        self.parent = parent
        self._items: dict[str, ActionInfo] = {}

    def register(
        self, action_id: str, title: str, callback: Callable[[], None], *,
        category: str = "General", description: str = "", shortcut: str = "",
        parent: QWidget | None = None, enabled: bool = True,
    ) -> QAction:
        if not action_id or action_id in self._items:
            raise ValueError(f"Action id must be unique and non-empty: {action_id!r}")
        owner = parent or self.parent
        action = QAction(title, owner)
        if isinstance(owner, QWidget):
            owner.addAction(action)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        action.setEnabled(enabled)
        action.triggered.connect(lambda _checked=False: callback())
        self._items[action_id] = ActionInfo(
            action_id, title, category, description, shortcut, action
        )
        return action

    def add(self, action_id: str, action: QAction, *, category: str = "General",
            description: str = "") -> QAction:
        if not action_id or action_id in self._items:
            raise ValueError(f"Action id must be unique and non-empty: {action_id!r}")
        shortcut = action.shortcut().toString()
        self._items[action_id] = ActionInfo(
            action_id, action.text().replace("&", ""), category, description, shortcut, action
        )
        return action

    def get(self, action_id: str) -> QAction:
        return self._items[action_id].action

    def info(self, action_id: str) -> ActionInfo:
        return self._items[action_id]

    def remove(self, action_id: str) -> bool:
        info = self._items.pop(action_id, None)
        if info is None:
            return False
        owner = info.action.parent()
        if isinstance(owner, QWidget):
            owner.removeAction(info.action)
        info.action.deleteLater()
        return True

    def all(self) -> tuple[ActionInfo, ...]:
        return tuple(self._items.values())

    def enabled(self) -> tuple[ActionInfo, ...]:
        return tuple(item for item in self._items.values() if item.action.isEnabled())


class ShortcutManager:
    """Registers window-scoped shortcuts and supports deterministic teardown."""

    def __init__(self, owner: QWidget) -> None:
        self.owner = owner
        self._actions: dict[str, QAction] = {}

    def register(self, shortcut_id: str, sequence: str, callback: Callable[[], None]) -> QAction:
        if not shortcut_id or shortcut_id in self._actions:
            raise ValueError(f"Shortcut id must be unique and non-empty: {shortcut_id!r}")
        action = QAction(self.owner)
        action.setShortcut(QKeySequence(sequence))
        action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        action.triggered.connect(lambda _checked=False: callback())
        self.owner.addAction(action)
        self._actions[shortcut_id] = action
        return action

    def unregister(self, shortcut_id: str) -> bool:
        action = self._actions.pop(shortcut_id, None)
        if action is None:
            return False
        self.owner.removeAction(action)
        action.deleteLater()
        return True

    def clear(self) -> None:
        for key in tuple(self._actions):
            self.unregister(key)
