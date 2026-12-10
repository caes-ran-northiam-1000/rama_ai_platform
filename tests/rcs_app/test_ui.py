"""rcs_app UI smoke tests — offscreen widget instantiation."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication

_app = None


def _qapp():
    global _app
    if _app is None:
        _app = QApplication.instance() or QApplication([])
    return _app


class TestWidgets(unittest.TestCase):
    def test_drawer_instantiates(self):
        _qapp()
        from rama_coffee_shop.rcs_app._drawer import ConversationsDrawer
        from rama_coffee_shop.rcs_app._core import Engine
        eng = Engine()
        # drawer needs a chat_page; use a minimal stub
        class _Stub:
            chat = {"id": "x", "title": "t", "messages": []}
            def load_chat(self, c): pass
            def new_chat(self): pass
        d = ConversationsDrawer(_Stub())
        self.assertIsNotNone(d.search)

    def test_store_flags_roundtrip(self):
        import tempfile
        import rama_coffee_shop.rcs_app._core as core
        with tempfile.TemporaryDirectory() as td:
            old = core.CHATS; core.CHATS = Path(td)
            try:
                c = core.Store.new(); core.Store.save(c)
                core.Store.set_flag(c["id"], "pinned", True)
                self.assertTrue(core.Store.load(c["id"])["pinned"])
                self.assertEqual(core.Store.export(c["id"])["id"], c["id"])
                rows = core.Store.list()
                self.assertTrue(rows[0]["pinned"])
            finally:
                core.CHATS = old

    def test_bench_shape(self):
        from rama_coffee_shop.rcs_app._bench import BenchResult
        r = BenchResult("p", 1.0, 2.0, 3, 1.5)
        self.assertEqual(r.tok_s, 1.5)


if __name__ == "__main__":
    unittest.main()
