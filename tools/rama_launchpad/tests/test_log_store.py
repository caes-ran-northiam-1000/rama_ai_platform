import tempfile
import unittest
from pathlib import Path

from tests import _helpers  # noqa: F401
from rama_launchpad_core.terminal.file_tailer import LogFileTailer
from rama_launchpad_core.terminal.models import LogEvent
from rama_launchpad_core.terminal.store import LogStore


class LogStoreTests(unittest.TestCase):
    def test_round_trip_and_filter(self):
        with tempfile.TemporaryDirectory() as folder:
            store = LogStore(Path(folder) / "events.sqlite3")
            store.add(LogEvent.create("service ready", level="SUCCESS", source="backend"))
            store.add(LogEvent.create("connection refused", level="ERROR", source="frontend"))
            self.assertEqual(len(store.query()), 2)
            self.assertEqual(store.query(level="ERROR")[0]["source"], "frontend")
            self.assertEqual(store.query(text="ready")[0]["level"], "SUCCESS")
            self.assertEqual(store.sources(), ["backend", "frontend"])

    def test_clear(self):
        with tempfile.TemporaryDirectory() as folder:
            store = LogStore(Path(folder) / "events.sqlite3")
            store.add(LogEvent.create("hello")); store.clear()
            self.assertEqual(store.query(), [])

    def test_roundtrip_filters_and_prune(self):
        with tempfile.TemporaryDirectory() as d:
            store = LogStore(Path(d) / "e.sqlite3")
            store.add(LogEvent.create("alpha", level="INFO", source="one"))
            store.add(LogEvent.create("beta 100% done", level="ERROR", source="two"))
            self.assertEqual([e["message"] for e in store.query(level="ERROR")], ["beta 100% done"])
            self.assertEqual(store.sources(), ["one", "two"])
            self.assertEqual(len(store.query(text="alp")), 1)
            store.prune(1000); self.assertEqual(store.count(), 2)

    def test_like_wildcards_are_literal(self):
        with tempfile.TemporaryDirectory() as d:
            store = LogStore(Path(d) / "e.sqlite3")
            store.add(LogEvent.create("plain text")); store.add(LogEvent.create("100% sure"))
            self.assertEqual(len(store.query(text="%")), 1)        # not "match everything"
            self.assertEqual(len(store.query(text="_")), 0)


class TailerTests(unittest.TestCase):
    def test_partial_lines_and_new_files(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); (d / "old.log").write_text("ignored history\n")
            t = LogFileTailer(d); got = []
            t.line_received.connect(lambda s, lvl, line: got.append((s, lvl, line)))
            t.poll()                                              # primes: old content skipped
            with open(d / "old.log", "a") as f:
                f.write("half a li")
            t.poll(); self.assertEqual(got, [])                   # no newline yet
            with open(d / "old.log", "a") as f:
                f.write("ne\nERROR bad\n")
            (d / "new.log").write_text("first line of new file\n")
            t.poll()
            self.assertIn(("old", "INFO", "half a line"), got)
            self.assertIn(("old", "ERROR", "ERROR bad"), got)
            self.assertIn(("new", "INFO", "first line of new file"), got)


if __name__ == "__main__":
    unittest.main()
