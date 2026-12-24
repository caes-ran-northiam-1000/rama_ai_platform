"""Tests for the hardening pass: quoting, validation, ordering, identity-checked kills,
log rotation, port checks, preflight and the headless CLI."""
import io
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path

from rama_launchpad_core import cli
from rama_launchpad_core.core.appstore import apply_overlay
from rama_launchpad_core.core.deps import start_order
from rama_launchpad_core.core.logs import rotate_log
from rama_launchpad_core.core.osascript import applescript_string, terminal_do_script
from rama_launchpad_core.core.preflight import spec_problem
from rama_launchpad_core.core.procs import ProcessManager, ProcessTable, process_start_time
from rama_launchpad_core.core.specs import validate_spec


class AppleScriptTests(unittest.TestCase):
    def test_string_literal_cannot_break_out(self):
        expr = applescript_string('say "hi" \\ there\nrm -rf x')
        self.assertEqual(expr, '"say \\"hi\\" \\\\ there" & linefeed & "rm -rf x"')

    def test_list_commands_are_shell_quoted(self):
        script = terminal_do_script(["python3", "my tool.py", 'a"b'])
        self.assertIn("'my tool.py'", script)
        self.assertIn('\\"', script)            # the double quote is escaped for AppleScript
        self.assertTrue(script.startswith('tell application "Terminal" to activate'))


class SpecValidationTests(unittest.TestCase):
    def test_valid_and_invalid_specs(self):
        self.assertEqual(validate_spec({"key": "a", "name": "A", "kind": "app", "cmd": ["x"]}), [])
        self.assertIn("cmd must be a list", validate_spec({"key": "a", "name": "A", "kind": "app"}))
        self.assertIn("unknown kind 'weird'", validate_spec({"key": "a", "name": "A", "kind": "weird"}))
        self.assertTrue(validate_spec({"key": "a", "name": "A", "kind": "link", "port": 70000}))
        self.assertTrue(validate_spec({"key": "a", "name": "A", "kind": "link", "port": True}))
        self.assertTrue(validate_spec({"key": "a", "name": "A", "kind": "link", "depends_on": "b"}))
        self.assertTrue(validate_spec("not a dict"))

    def test_overlay_reports_bad_add_entries_and_unknown_dependencies(self):
        apps = [{"key": "base", "name": "Base", "kind": "link", "section": "Tools"}]
        overlay = {"add": [
            {"key": "x", "name": "X", "kind": "app", "cmd": "not-a-list"},
            {"key": "y", "name": "Y", "kind": "link", "depends_on": ["ghost"]},
            {"key": "ok", "name": "OK", "kind": "link", "port": 9000},
        ]}
        merged, warnings = apply_overlay(apps, overlay, Path("/tmp"))
        keys = [a["key"] for a in merged]
        self.assertIn("ok", keys)
        self.assertNotIn("x", keys)
        self.assertTrue(any("cmd must be a list" in w for w in warnings))
        self.assertTrue(any("dependency problem" in w for w in warnings))


class DependencyOrderTests(unittest.TestCase):
    def test_dependencies_come_first_and_order_is_stable(self):
        specs = [{"key": "frontend", "depends_on": ["platform"]},
                 {"key": "platform", "depends_on": ["loadmodel"]},
                 {"key": "loadmodel"}, {"key": "other"}]
        self.assertEqual(start_order(specs), ["loadmodel", "platform", "frontend", "other"])

    def test_unknown_dependency_and_cycle_are_errors(self):
        with self.assertRaisesRegex(ValueError, "unknown"):
            start_order([{"key": "a", "depends_on": ["zzz"]}])
        with self.assertRaisesRegex(ValueError, "cycle"):
            start_order([{"key": "a", "depends_on": ["b"]}, {"key": "b", "depends_on": ["a"]}])

    def test_registry_dependencies_are_satisfiable(self):
        from rama_launchpad_core.ui.registry import get_apps
        root = Path("/nonexistent-root")
        specs = get_apps(root=root, py="py", engine_py="py", gui_py="py", platform_server="ps", npm="npm",
                         backend_url="http://127.0.0.1:8798", v5_frontend_url="http://127.0.0.1:5173",
                         v4_legacy_url="http://127.0.0.1:8798", runtime_env=dict, frontend_env=dict)
        order = start_order(specs)
        self.assertLess(order.index("loadmodel"), order.index("platform"))
        self.assertLess(order.index("platform"), order.index("frontend"))


class LogRotationTests(unittest.TestCase):
    def test_rotates_only_when_over_limit_and_keeps_limited_history(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "app.log"
            log.write_bytes(b"x" * 10)
            self.assertFalse(rotate_log(log, max_bytes=100, keep=2))
            for i in range(4):
                log.write_bytes(bytes([65 + i]) * 200)
                self.assertTrue(rotate_log(log, max_bytes=100, keep=2))
            self.assertFalse(log.exists())
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["app.log.1", "app.log.2"])
            self.assertEqual((Path(d) / "app.log.1").read_bytes()[:1], b"D")   # newest rotated copy
            self.assertEqual((Path(d) / "app.log.2").read_bytes()[:1], b"C")


class IdentityKillTests(unittest.TestCase):
    def test_process_start_time(self):
        self.assertTrue(process_start_time(os.getpid()))
        self.assertIsNone(process_start_time(999_999_999))

    def test_external_stop_escalates_to_kill_for_term_ignoring_process(self):
        mark = f"LP_HARDEN_{uuid.uuid4().hex}"
        code = ("import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "time.sleep(60)")
        child = subprocess.Popen([sys.executable, "-c", code, mark], start_new_session=True)
        try:
            time.sleep(0.4)
            spec = {"key": "hard", "name": "Hard", "kind": "app", "cmd": ["x"],
                    "process_pattern": __import__("re").escape(mark)}
            pm = ProcessManager(Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()), ProcessTable(ttl=0))
            pids = pm.stop_external(spec, grace=0.5)
            self.assertIn(child.pid, pids)
            deadline = time.time() + 5
            while child.poll() is None and time.time() < deadline:
                time.sleep(0.05)
            self.assertIsNotNone(child.poll(), "SIGTERM-ignoring process was not force-killed")
            if os.name != "nt":
                self.assertEqual(child.returncode, -signal.SIGKILL)
            else:
                self.assertNotEqual(child.returncode, 0, "terminated process unexpectedly reported success")
        finally:
            if child.poll() is None:
                child.kill()


class PortTests(unittest.TestCase):
    def test_busy_port_is_detected_and_reported_by_preflight(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0)); srv.listen(1)
        port = srv.getsockname()[1]
        try:
            spec = {"key": "p", "name": "P", "kind": "service", "cmd": [sys.executable], "port": port}
            problem = spec_problem(spec, lambda s: Path("."))
            self.assertIsNotNone(problem, f"spec_problem should return a problem for port {port}")
            self.assertIn(f"port {port} is already in use", problem)
        finally:
            srv.close()


class CliTests(unittest.TestCase):
    SPECS = [{"key": "a", "name": "Alpha", "kind": "app", "section": "Tools", "cmd": ["x"]},
             {"key": "b", "name": "Beta", "kind": "link", "section": "Old Frontends"}]

    def test_list_prints_every_app(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.cmd_list(self.SPECS, None), 0)
        self.assertIn("Alpha", buf.getvalue()); self.assertIn("Beta", buf.getvalue())

    def test_unknown_key_is_a_clear_error(self):
        with self.assertRaises(SystemExit):
            cli._find(self.SPECS, "nope")

    def test_stop_external_requires_confirmation(self):
        parser = cli.build_parser()
        args = parser.parse_args(["--root", tempfile.mkdtemp(), "stop", "a", "--external"])
        args.root = str(Path(tempfile.mkdtemp()))
        with unittest.mock.patch.object(cli, "ProcessManager") as PM:
            PM.return_value.external_pids.return_value = [4242]
            import contextlib
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.cmd_stop(self.SPECS, args), 1)
            PM.return_value.stop_external.assert_not_called()

    def test_status_json_shape(self):
        parser = cli.build_parser()
        args = parser.parse_args(["--root", str(Path(tempfile.mkdtemp())), "status", "a", "--json"])
        buf = io.StringIO()
        with unittest.mock.patch.object(cli, "_manager") as mgr, redirect_stdout(buf):
            mgr.return_value.pid.return_value = None
            mgr.return_value.external_pids.return_value = []
            self.assertEqual(cli.cmd_status(self.SPECS, args), 0)
        import json
        rows = json.loads(buf.getvalue())
        self.assertEqual(rows[0]["key"], "a")
        self.assertIsNone(rows[0]["probe_ms"])


import unittest.mock  # noqa: E402  (used by CliTests)

if __name__ == "__main__":
    unittest.main()
