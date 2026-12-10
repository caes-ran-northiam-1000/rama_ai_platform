import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QListWidget, QLineEdit  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402

from rashell import CodeBlock, PillScrollBar, RoundedListView, make_shell  # noqa: E402
from rashell.widgets.squircle_select import SquircleSelect  # noqa: E402
from scripts.gallery import GalleryShell, MotionPreviewButton  # noqa: E402


def test_gallery_components_page_builds_all_interactive_samples():
    app = QApplication.instance() or QApplication([])
    window = make_shell(GalleryShell, memory=True)
    try:
        window.show_page("components")
        window.show()
        app.processEvents()

        assert window.current_page == "components"
        assert window.findChild(SquircleSelect) is not None
        assert window.findChild(MotionPreviewButton) is not None
        assert window.findChild(CodeBlock) is not None
        assert len(window.findChildren(PillScrollBar)) >= 5
        rounded = window.findChild(RoundedListView, "galleryRoundedList")
        cards = window.findChild(QListWidget, "galleryCardList")
        assert rounded is not None
        assert cards is not None
        assert isinstance(rounded.verticalScrollBar(), PillScrollBar)
        assert isinstance(cards.verticalScrollBar(), PillScrollBar)
        assert window.findChild(QLineEdit, "galleryCustomContext") is not None
        native_menu = window.findChild(QLineEdit, "galleryNativeContext")
        assert native_menu is not None
        assert native_menu.contextMenuPolicy() == Qt.ContextMenuPolicy.DefaultContextMenu
    finally:
        window.close()
        app.processEvents()
