import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from tests import _helpers  # noqa: F401  (sets up headless Qt + sys.path)
from rama_launchpad_core.core.appstore import apply_overlay, load_overlay
from rama_launchpad_core.core.probes import probe_http, probe_many
from rama_launchpad_core.core.procs import ProcessManager, ProcessTable, match_external, tail_file
from rama_launchpad_core.core.settings import Settings


class SettingsTests(unittest.TestCase):
    def test_defaults_clamping_and_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.json"
            s = Settings(path)
            self.assertEqual(s["theme"], "light")
            s.set("probe_interval_s", 0.01)            # below minimum
            s.set("theme", "neon")                      # not a valid choice
            s.set("allow_external_stop", "yes")
            s.set("autorestart", {"b", "a"})
            self.assertEqual(s["probe_interval_s"], 0.5)
            self.assertEqual(s["theme"], "light")
            self.assertIs(s["allow_external_stop"], True)
            again = Settings(path)
            self.assertEqual(again["autorestart"], ["a", "b"])
            self.assertTrue(again["allow_external_stop"])

    def test_corrupt_file_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.json"; path.write_text("{not json")
            self.assertEqual(Settings(path)["columns"], 0)

    def test_listener_fires_only_on_change(self):
        with tempfile.TemporaryDirectory() as d:
            s = Settings(Path(d) / "s.json"); seen = []
            s.on_change(lambda k, v: seen.append((k, v)))
            s.set("theme", "dark"); s.set("theme", "dark")
            self.assertEqual(seen, [("theme", "dark")])


class AppStoreTests(unittest.TestCase):
    BASE = [{"key": "a", "name": "A", "kind": "app", "cmd": ["x"], "section": "S"},
            {"key": "b", "name": "B", "kind": "app", "cmd": ["y"], "section": "S"}]

    def test_hide_override_add_and_warnings(self):
        overlay = {"hidden": ["b"],
                   "overrides": {"a": {"name": "Renamed", "kind": "web", "cwd": "${ROOT}/sub"}, "zzz": {}},
                   "add": [{"key": "c", "name": "C", "kind": "app", "cmd": ["z"]},
                           {"key": "a", "name": "dup", "kind": "app", "cmd": ["q"]},
                           {"key": "d", "name": "bad", "kind": "app", "cmd": "not-a-list"}]}
        merged, warns = apply_overlay(self.BASE, overlay, Path("/r"))
        by = {m["key"]: m for m in merged}
        self.assertEqual(set(by), {"a", "c"})
        self.assertEqual(by["a"]["name"], "Renamed")
        self.assertEqual(by["a"]["kind"], "app")            # locked field untouched
        self.assertEqual(by["a"]["cwd"], str(Path("/r") / "sub"))
        self.assertEqual(len(warns), 4)
        self.assertEqual(self.BASE[0]["name"], "A")           # input not mutated

    def test_bad_json_is_reported_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "apps.json"; p.write_text("[1,2")
            data, warns = load_overlay(p)
            self.assertEqual(data, {}); self.assertTrue(warns)


class ProcessTests(unittest.TestCase):
    def _table(self, rows):
        t = ProcessTable(ttl=999); t._rows = rows; t._at = time.monotonic(); return t

    def test_external_match_is_exact_not_substring(self):
        rows = [(10, ["python3", "/x/studio.py"], "python3 /x/studio.py"),
                (11, ["vim", "studio.py"], "vim studio.py"),
                (12, ["python3", "/x/not_studio.py.bak"], "python3 /x/not_studio.py.bak"),
                (13, ["python3", "other.py", "--note", "studio.py is great"], "python3 other.py --note studio.py is great")]
        spec = {"key": "t", "kind": "app", "cmd": ["python3", "studio.py"]}
        self.assertEqual(match_external(spec, self._table(rows)), [10])

    def test_curated_regex_pattern_and_exclusions(self):
        rows = [(20, ["rama-server", "serve", "--port", "8798"], "rama-server serve --port 8798")]
        spec = {"key": "p", "kind": "service", "cmd": ["x"], "process_pattern": "rama-server.*--port 8798"}
        self.assertEqual(match_external(spec, self._table(rows)), [20])
        self.assertEqual(match_external(spec, self._table(rows), exclude={20}), [])

    def test_backend_module_process_matches_registry_pattern(self):
        from rama_launchpad_core.ui.registry import get_apps
        pattern = next(s["process_pattern"] for s in get_apps(
            Path("/repo"), "python", "python", "python", "rama-server", "npm",
            "http://127.0.0.1:8798", "http://127.0.0.1:5173", "", lambda: {}, lambda: {}
        ) if s["key"] == "platform")
        command = "python -m rama_server --root ../.. serve --port 8798"
        spec = {"key": "platform", "kind": "service", "cmd": ["python"], "process_pattern": pattern}
        rows = [(30, ["python", "-m", "rama_server", "--root", "../..", "serve", "--port", "8798"], command)]
        self.assertEqual(match_external(spec, self._table(rows)), [30])

    def test_vision_model_is_registered_before_backend_when_configured(self):
        from rama_launchpad_core.ui.registry import get_apps
        apps = get_apps(
            Path("/repo"), "python", "python", "python", "rama-server", "npm",
            "http://127.0.0.1:8798", "http://127.0.0.1:5173", "", lambda: {}, lambda: {},
            vision_config={"url": "http://127.0.0.1:8080", "port": 8080, "setup_problem": None},
        )
        keys = [app["key"] for app in apps]
        self.assertLess(keys.index("vision"), keys.index("platform"))
        vision = next(app for app in apps if app["key"] == "vision")
        self.assertEqual(vision["cmd"], ["rama-server", "--root", str(Path("/repo")), "vision-serve"])
        self.assertEqual(vision["probe"], "http://127.0.0.1:8080/health")
        self.assertFalse(vision.get("external_stop", False))


class LaunchdTests(unittest.TestCase):
    def test_failed_kickstart_falls_back_to_managed_launch(self):
        from rama_launchpad_core.core import launchd
        results = [Mock(returncode=0), Mock(returncode=1)]
        with patch.object(launchd.sys, "platform", "darwin"), \
             patch.object(launchd, "loaded", return_value=True), \
             patch.object(launchd, "_run", side_effect=results):
            self.assertFalse(launchd.start("com.rama.daemon"))

    def test_launch_stop_and_crash_bookkeeping(self):
        with tempfile.TemporaryDirectory() as d:
            pm = ProcessManager(Path(d), Path(d) / "logs")
            sleeper = {"key": "s", "cmd": [sys.executable, "-c", "import time;time.sleep(30)"]}
            m = pm.launch(sleeper)
            self.assertTrue(pm.alive("s")); self.assertEqual(pm.pid("s"), m.proc.pid)
            self.assertTrue(pm.stop_owned("s", grace=1))
            m.proc.wait(timeout=5)
            self.assertFalse(pm.alive("s"))
            self.assertEqual(pm.reap_crashes(), [])         # SIGTERM is a clean stop, not a crash

            pm.launch({"key": "c", "cmd": [sys.executable, "-c", "import sys;sys.exit(7)"]})
            pm.managed["c"].proc.wait(timeout=5)
            self.assertEqual(pm.reap_crashes(), [("c", 7)])
            self.assertEqual(pm.last_exit["c"], 7)
            self.assertTrue((Path(d) / "logs" / "c.log").exists())

    def test_autorestart_is_rate_limited(self):
        with tempfile.TemporaryDirectory() as d:
            pm = ProcessManager(Path(d), Path(d))
            managed = pm.launch({"key": "c", "cmd": [sys.executable, "-c", "pass"]})
            managed.proc.wait(timeout=5)  # release the inherited log handle before TemporaryDirectory cleanup on Windows
            results = [pm.may_autorestart("c", limit=2) for _ in range(4)]
            self.assertEqual(results, [True, True, False, False])

    def test_tail_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.log"; p.write_text("\n".join(map(str, range(1000))))
            self.assertEqual(tail_file(p, 3), "997\n998\n999")
            self.assertEqual(tail_file(Path(d) / "none.log"), "")


class ProbeTests(unittest.TestCase):
    def test_probe_http_and_parallel(self):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
            def log_message(self, *a): pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_port}/"
            self.assertIsNotNone(probe_http(url))
            self.assertIsNone(probe_http("http://127.0.0.1:1/", timeout=0.2))
            t0 = time.time()
            res = probe_many({"up": url, **{f"d{i}": "http://127.0.0.1:1/" for i in range(6)}}, timeout=0.3)
            self.assertIsNotNone(res["up"]); self.assertIsNone(res["d0"])
            self.assertLess(time.time() - t0, 2.0)
        finally:
            srv.shutdown(); srv.server_close()


class WindowsProcessSnapshotTests(unittest.TestCase):
    def test_powershell_process_rows_are_normalized_and_self_excluded(self):
        from rama_launchpad_core.core.procs import parse_windows_process_rows, build_process_command
        payload = json.dumps([
            {"ProcessId": 10, "Name": "python.exe",
             "CommandLine": '"C:\\Python\\python.exe" -m rama_server serve'},
            {"ProcessId": 11, "Name": "powershell.exe",
             "CommandLine": "powershell -NoProfile"},
            {"ProcessId": 12, "Name": "idle.exe", "CommandLine": None},
            {"ProcessId": "invalid", "Name": "bad.exe", "CommandLine": None},
        ])
        rows = parse_windows_process_rows(payload, current_pid=11)
        self.assertEqual([row[0] for row in rows], [10, 12])
        self.assertEqual(rows[0][1][0], r"C:\Python\python.exe")
        self.assertIn("rama_server", rows[0][2])
        self.assertEqual(rows[1][1], ["idle.exe"])

    def test_windows_batch_command_uses_cmd_wrapper(self):
        from rama_launchpad_core.core.procs import build_process_command
        result = build_process_command(
            [r"C:\Program Files\nodejs\npm.cmd", "run", "dev", "--", "--host", "127.0.0.1"],
            windows=True,
        )
        self.assertIsInstance(result, str)
        self.assertIn("/d /s /c", result)
        self.assertIn('""C:\\Program Files\\nodejs\\npm.cmd"', result)
        self.assertIn("run dev", result)

    def test_windows_batch_command_rejects_shell_metacharacters(self):
        from rama_launchpad_core.core.procs import build_process_command
        with self.assertRaises(ValueError):
            build_process_command(["npm.cmd", "run", "dev", "&", "whoami"], windows=True)
        with self.assertRaises(ValueError):
            build_process_command(["npm.cmd", "run", "%PATH%"], windows=True)

    def test_malformed_powershell_output_is_safe(self):
        from rama_launchpad_core.core.procs import parse_windows_process_rows
        self.assertEqual(parse_windows_process_rows("not-json"), [])
        self.assertEqual(parse_windows_process_rows("[]"), [])


if __name__ == "__main__":
    unittest.main()
