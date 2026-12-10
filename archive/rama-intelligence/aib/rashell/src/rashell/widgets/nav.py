"""SectionedNav: drawer navigation built from per-section QListWidgets.

    nav = SectionedNav()
    nav.add_section("Overview", [("dashboard", "Dashboard", "◈"), ...])
    nav.navigated.connect(lambda key: shell.show_page(key))
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QLabel, QListWidget,
                               QListWidgetItem, QVBoxLayout, QWidget)


class SectionedNav(QWidget):
    navigated = Signal(str)
    reordered = Signal(list)  # [(section_title, [keys...]), ...] after a drag

    def __init__(self, parent: QWidget | None = None, *, ui=None) -> None:
        super().__init__(parent)
        self.ui = ui
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(8, 10, 8, 10)
        self._layout.setSpacing(4)
        self._lists: list[tuple[str, QListWidget]] = []
        self._current_key: str | None = None
        self._finished = False
        if ui is not None:
            ui.watch(self, self._rescale)

    def _rescale(self) -> None:
        if self.ui is None:
            return
        s = self.ui.s
        self._layout.setContentsMargins(s(8), s(10), s(8), s(10))
        self._layout.setSpacing(s(4))
        for _title, lst in self._lists:
            lst.setSpacing(s(2))

    def add_section(self, title: str, items: list[tuple[str, str, str]]) -> None:
        """items: (key, label, icon_glyph) triples."""
        lab = QLabel(title.upper())
        lab.setObjectName("NavSection")
        self._layout.addWidget(lab)
        lst = QListWidget()
        lst.setFrameShape(QFrame.Shape.NoFrame)
        lst.setAccessibleName(f"{title} navigation")
        lst.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        lst.itemActivated.connect(self._on_click)
        lst.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        lst.setDefaultDropAction(Qt.DropAction.MoveAction)
        lst.model().rowsMoved.connect(lambda *_: self._emit_order())
        for key, label, icon in items:
            it = QListWidgetItem(f"{icon}  {label}")
            it.setData(Qt.ItemDataRole.UserRole, key)
            lst.addItem(it)
        lst.itemClicked.connect(self._on_click)
        self._lists.append((title, lst))
        self._layout.addWidget(lst)

    def finish(self) -> None:
        if not self._finished:
            self._layout.addStretch(1)
            self._finished = True

    def set_current(self, key: str | None) -> None:
        self._current_key = key
        for _title, lst in self._lists:
            lst.clearSelection()
            matched = None
            for i in range(lst.count()):
                it = lst.item(i)
                if it.data(Qt.ItemDataRole.UserRole) == key:
                    matched = it
                    break
            if matched is not None:
                lst.setCurrentItem(matched)

    def _emit_order(self) -> None:
        order = [(title, [lst.item(i).data(Qt.ItemDataRole.UserRole)
                          for i in range(lst.count())])
                 for title, lst in self._lists]
        self.reordered.emit(order)

    def _on_click(self, item: QListWidgetItem) -> None:
        key = item.data(Qt.ItemDataRole.UserRole)
        if key:
            self.set_current(key)
            self.navigated.emit(key)
