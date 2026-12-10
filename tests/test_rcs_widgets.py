"""RCS widget-construction smoke tests (real PySide6, offscreen).

Regression for connect-before-create style crashes (e.g. sys_prompt bug).
"""
import os
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app
    # tear down widgets before the app to avoid Qt pure-virtual crash
    for w in app.topLevelWidgets():
        w.deleteLater()
    app.processEvents()


def test_full_models_page_constructs(qapp):
    from rama_coffee_shop.rcs_app import _pages
    cfg = types.SimpleNamespace(temperature=0.7, top_p=0.9, top_k=40, max_new_tokens=0,
                                repetition_penalty=1.08, system_prompt='', num_beams=1)
    be = types.SimpleNamespace(config=cfg, mm=None, loaded=False,
                               status=lambda: types.SimpleNamespace(loaded=False, source='', engine=''))
    cp = types.SimpleNamespace(refresh_status=lambda: None)
    w = _pages.FullModelsPage(be, cp)
    w.deleteLater()


def test_knowledge_page_constructs(qapp):
    from rama_coffee_shop.rcs_app import _pages, _core
    w = _pages.KnowledgePage(_core.Knowledge(), {})
    w.deleteLater()


def test_chat_page_and_drawer_construct(qapp):
    from rama_coffee_shop.rcs_app import _chat, _drawer, _core
    cp = _chat.ChatPage(_core.Engine(), _core.Knowledge(), {})
    dr = _drawer.ConversationsDrawer(cp)
    cp.deleteLater(); dr.deleteLater()
