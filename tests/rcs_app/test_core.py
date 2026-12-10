"""rcs_app core regression tests — report_900 findings."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from rama_coffee_shop.rcs_app._core import (CoffeeBackend, Store, build_prompt,
                                            LoadRequest, ChatConfig, Engine)


class _FakeEngine:
    def __init__(self):
        self.prompts = []
    def generate_stream(self, prompt, cfg, slot="generation"):
        self.prompts.append(prompt)
        yield MagicMock(kind="token", text="Hello ")
        yield MagicMock(kind="token", text="world")
        yield MagicMock(kind="done", data=None)


class _FakeMM:
    """Mock ModelManager."""
    def __init__(self):
        self.engine = _FakeEngine()
        self._generation = (MagicMock(source="fake.gguf", engine="llama_cpp",
                                      context_length=4096), self.engine)
    def generate_stream(self, prompt, cfg, slot="generation"):
        return self.engine.generate_stream(prompt, cfg, slot=slot)
    def unload(self, slot="generation"):
        pass


class TestStreamRaw(unittest.TestCase):
    """A1: stream_raw must NOT re-wrap or re-retrieve the prompt."""

    def _backend(self):
        b = CoffeeBackend.__new__(CoffeeBackend)
        b.mm = _FakeMM()
        b.config = ChatConfig()
        b.history = []
        b._worker_cancel = False
        b._last_records = []
        b.retrieval_enabled = True
        return b

    def test_prompt_verbatim_no_rewrap(self):
        b = self._backend()
        prompt = "System: X\n\nRama knowledge records...\n\nUser: Q?\nRama:"
        events = list(b.stream_raw(prompt))
        # the engine received EXACTLY our prompt — no re-wrap
        self.assertEqual(b.mm.engine.prompts, [prompt])
        self.assertTrue(any(getattr(e, "text", "") for e in events))

    def test_sources_parity_in_chaturn(self):
        b = self._backend()
        srcs = [{"record_id": "know_1", "question": "Q?", "answer": "A."}]
        events = list(b.stream_raw("User: hi\nRama:", srcs))
        turn = events[-1]
        self.assertEqual(turn.record_count, 1)
        self.assertEqual(turn.records[0]["id"], "know_1")
        self.assertEqual(turn.retrieval_mode, "rag")


class TestStoreValidation(unittest.TestCase):
    """A7: path traversal blocked."""
    def test_traversal_rejected(self):
        for bad in ["../etc", "a/b", "", "x" * 100, "..\\win"]:
            with self.assertRaises(ValueError):
                Store.load(bad)
            with self.assertRaises(ValueError):
                Store.delete(bad)

    def test_valid_id_ok(self):
        # valid-format id that doesn't exist -> None, not error
        self.assertIsNone(Store.load("conv_abc123"))


class TestBuildPrompt(unittest.TestCase):
    """A1: single canonical prompt builder."""
    def test_no_sources_plain(self):
        self.assertEqual(build_prompt("Hi", []), "Hi")

    def test_sources_context_format(self):
        p = build_prompt("Q?", [{"source": "doc1", "text": "some text"}])
        self.assertIn("### Context", p)
        self.assertIn("### Question", p)
        self.assertIn("[1] (doc1)", p)


class TestEngineStream(unittest.TestCase):
    """A2: Engine.stream passes sources to backend.stream_raw."""
    def test_stream_delegates_with_sources(self):
        eng = Engine.__new__(Engine)
        eng.demo = False
        eng.backend = MagicMock()
        eng.backend.stream_raw.return_value = iter([])
        eng._stop = False
        list(eng.stream("prompt", [{"record_id": "x"}]))
        # stream_raw received the sources arg
        eng.backend.stream_raw.assert_called_once()
        args = eng.backend.stream_raw.call_args
        self.assertEqual(args[0][1], [{"record_id": "x"}])


if __name__ == "__main__":
    unittest.main()


class TestStoreSearch(unittest.TestCase):
    def test_content_search_finds_messages(self):
        import rama_coffee_shop.rcs_app._core as core
        with tempfile.TemporaryDirectory() as td:
            old = core.CHATS
            core.CHATS = Path(td)
            try:
                chat = Store.new()
                chat["messages"] = [{"role": "user", "text": "tell me about entanglement"}]
                Store.save(chat)
                hits = Store.search("entanglement")
                self.assertEqual(hits[0]["id"], chat["id"])
                self.assertGreater(hits[0]["matches"], 0)
            finally:
                core.CHATS = old
