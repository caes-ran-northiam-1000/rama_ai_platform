"""TFCC Studio look as a ready-to-run shell.

Built on :class:`rashell.shell.main_window.AppShell`, so the frame, drawers and
settings behave exactly as in Rashell. This class supplies the TFCC content:

* pill workspace tabs in the title bar (Home ... Automation);
* a left drawer of card rows: Workspaces, then Folders;
* a Recents side panel that appears on the Viewer workspace.

Run the demo with ``python -m rashell.shell.tfcc_shell``.
"""

from __future__ import annotations

from typing import Iterable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from rashell.core.constants import HOME, SETTINGS
from rashell.shell.main_window import AppShell
from rashell.widgets.tfcc_cards import (
    CardList,
    RecentBar,
    RecentsPanel,
    card_row,
    section_header,
)

# Pill tabs in the title bar: (route key, label).
PILL_TABS: tuple[tuple[str, str], ...] = (
    (HOME, "Home"),
    ("library", "Library"),
    ("viewer", "Viewer"),
    ("ai", "AI"),
    ("ai_settings", "AI Settings"),
    ("channel", "All Channels"),
    ("transcript", "Transcript Studio"),
    ("citations", "Citation Manager"),
    ("corpus", "Corpus Lab"),
    ("automation", "Automation"),
)

# Extra workspaces that appear only in the drawer.
DRAWER_EXTRA: tuple[tuple[str, str], ...] = (
    ("fonts", "Fonts"),
    (SETTINGS, "Settings"),
)

SUBTITLES: dict[str, str] = {
    HOME: "Fetch, clean & cite",
    "library": "Search & browse",
    "viewer": "Rich reading & editing",
    "ai": "AI conversations",
    "ai_settings": "AI providers & models",
    "channel": "Channel transcripts",
    "transcript": "Speakers & chapters",
    "citations": "Bibliography & styles",
    "corpus": "Themes & gaps",
    "automation": "Watchers & hooks",
    SETTINGS: "Preferences",
}

_PAGE_HINTS: dict[str, str] = {
    HOME: "Paste a transcript or fetch one to start.",
    "viewer": "Open a document from Recents, or pick one above.",
}


def _placeholder(title: str, hint: str) -> QWidget:
    page = QWidget()
    lay = QVBoxLayout(page)
    lay.setContentsMargins(24, 24, 24, 24)
    lay.addStretch(1)
    head = QLabel(title)
    head.setObjectName("emptyTitle")
    head.setAlignment(Qt.AlignmentFlag.AlignCenter)
    body = QLabel(hint)
    body.setObjectName("emptyHint")
    body.setAlignment(Qt.AlignmentFlag.AlignCenter)
    body.setWordWrap(True)
    lay.addWidget(head)
    lay.addWidget(body)
    lay.addStretch(1)
    return page


class TFCCShell(AppShell):
    """AppShell preset with the TFCC Studio layout."""

    app_name = "TFCC Studio"
    org = "TFCC"

    # Emitted when the user opens a document from Recents or the Viewer picker.
    recentOpened = Signal(object)
    # Emitted when the user picks a folder in the drawer (name, "" = all).
    folderSelected = Signal(str)

    def setup(self) -> None:
        self._folders: list[tuple[str, int]] = []
        self._total_documents = 0
        self._recent_docs: list[tuple[str, object, str]] = []
        self.recents: RecentsPanel | None = None
        self.recent_bar: RecentBar | None = None

    # -- page hooks ------------------------------------------------------------
    def build_main_page(self) -> QWidget:
        return _placeholder("Home", _PAGE_HINTS[HOME])

    def build_drawer_body(self) -> QWidget:
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.drawer_list = CardList()
        self.drawer_list.setObjectName("drawerList")
        self.drawer_list.setSpacing(self.ui.s(4))
        self.drawer_list.currentItemChanged.connect(self._on_drawer_row)
        lay.addWidget(self.drawer_list, 1)
        self._fill_drawer()
        return body

    def on_ready(self) -> None:
        for key, label in PILL_TABS + DRAWER_EXTRA:
            if key in (HOME, SETTINGS):
                continue
            self.add_page(key, self._workspace_page(key, label), label)
        self.add_workspace_tabs(PILL_TABS, self.open_workspace, selected=HOME)

        self.recents = RecentsPanel(empty_text="Nothing opened in the last 14 days")
        self.recents.activated.connect(self.recentOpened.emit)

        self.pageChanged.connect(self._on_page)
        self._on_page(self.current_page)
        self._fill_drawer()

    # -- workspaces ------------------------------------------------------------
    def _workspace_page(self, key: str, label: str) -> QWidget:
        if key != "viewer":
            return _placeholder(label, _PAGE_HINTS.get(key, f"{label} workspace."))
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.recent_bar = RecentBar()
        self.recent_bar.changed.connect(
            lambda doc_id: doc_id is not None and self.recentOpened.emit(doc_id))
        lay.addWidget(self.recent_bar)
        lay.addWidget(_placeholder(label, _PAGE_HINTS["viewer"]), 1)
        return page

    def open_workspace(self, key: str) -> None:
        """Route to a workspace (pill tab, drawer row or settings)."""
        self.show_page(key)

    def _on_page(self, key: str) -> None:
        pill_keys = {k for k, _ in PILL_TABS}
        self.set_workspace_tab(key if key in pill_keys else None)
        if self.recents is not None:
            self.set_side_panel_body(self.recents if key == "viewer" else None)

    # -- drawer ----------------------------------------------------------------
    def _fill_drawer(self) -> None:
        lst = getattr(self, "drawer_list", None)
        if lst is None:
            return
        lst.blockSignals(True)
        lst.clear()
        lst.addItem(section_header("Workspaces"))
        for key, label in PILL_TABS + DRAWER_EXTRA:
            lst.addItem(card_row(label, ("ws", key), subtitle=SUBTITLES.get(key, "")))
        lst.addItem(section_header("Folders"))
        n = self._total_documents
        lst.addItem(card_row(
            "All documents", ("folder", ""),
            subtitle=f"{n} document{'s' if n != 1 else ''}"))
        for name, count in self._folders:
            lst.addItem(card_row(
                f"\u25c8 {name}", ("folder", name),
                subtitle=f"{count} document{'s' if count != 1 else ''}"))
        lst.blockSignals(False)

    def _on_drawer_row(self, current, _previous) -> None:
        if current is None:
            return
        role = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(role, tuple) or not role:
            return
        if role[0] == "ws":
            self.open_workspace(role[1])
        elif role[0] == "folder":
            self.folderSelected.emit(role[1])

    # -- public API ------------------------------------------------------------
    def set_folders(self, folders: Iterable[tuple[str, int]], total_documents: int = 0) -> None:
        """Set the drawer's Folders section: ``(name, document count)`` pairs."""
        self._folders = list(folders)
        self._total_documents = int(total_documents)
        self._fill_drawer()

    def set_recent_items(self, docs: Iterable[tuple[str, object, str]]) -> None:
        """Set Recents and the Viewer picker: ``(title, doc_id, subtitle)`` tuples, newest first."""
        self._recent_docs = list(docs)
        if self.recents is not None:
            self.recents.set_items(self._recent_docs)
        if self.recent_bar is not None:
            self.recent_bar.set_documents([(t, i) for t, i, _s in self._recent_docs])


# Demo: python -m rashell.shell.tfcc_shell
_DEMO_RECENTS = [
    ("Focus Only On Yourself", "doc-1", "Opened 2026-12-07"),
    ("Letting Go", "doc-2", "Opened 2026-12-05"),
    ("Why Everything Is Gonna Work Out", "doc-3", "Opened 2026-12-04"),
]

if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication

    from rashell.app.application import make_shell

    window = make_shell(TFCCShell, memory=True)
    window.set_folders([("Podcasts", 42), ("Papers", 17)], total_documents=139)
    window.set_recent_items(_DEMO_RECENTS)
    window.show()
    raise SystemExit(QApplication.instance().exec())
