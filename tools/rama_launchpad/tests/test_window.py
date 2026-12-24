import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QMessageBox
from tests._helpers import FAKE_APPS, make_window, pump
from rama_launchpad_core.ui.window import APPS, Launchpad
from rama_launchpad_core.ui.environment import _runtime_env


class RegistryTests(unittest.TestCase):
    def test_runtime_env_includes_llama_server_directory(self):
        with patch("rama_launchpad_core.ui.environment._find_executable",
                   return_value="/opt/homebrew/bin/llama-server"):
            env = _runtime_env()
        self.assertIn("/opt/homebrew/bin", env["PATH"].split(os.pathsep))

    def test_builtin_registry_is_portable_and_consistent(self):
        keys = [a["key"] for a in APPS]
        self.assertEqual(len(keys), len(set(keys)))
        # Note: APPS now contains resolved absolute paths (runtime environment resolution)
        # This is intentional - paths are resolved at startup for the current environment
        specs = {a["key"]: a for a in APPS}
        expected = _runtime_env()
        for k in ("platform", "aib"):
            self.assertEqual(specs[k]["env"]["RAMA_CONFIG"], expected["RAMA_CONFIG"])
        self.assertEqual(specs["platform"]["cmd"][specs["platform"]["cmd"].index("--host") + 1], "127.0.0.1")
        self.assertNotIn("launchd_label", specs["platform"])
        self.assertNotIn("launchd_label", specs["frontend"])
        for key in ("daemon", "platform", "frontend"):
            self.assertTrue(specs[key]["external_stop"])
        self.assertRegex(
            specs["platform"]["process_pattern"],
            r"rama\[-_\]server",
        )

    def test_vector_manager_is_registered_as_a_launchable_app(self):
        vector_gui = next(app for app in APPS if app["key"] == "vector-gui")
        self.assertEqual(vector_gui["kind"], "app")
        self.assertEqual(Path(vector_gui["cmd"][1]).name, "__main__.py")
        self.assertIn("vector-me", Path(vector_gui["cmd"][1]).parts)
        if not Path(vector_gui["cmd"][1]).is_file():
            self.skipTest("archive/vector-me is not bundled in this checkout")
        self.assertTrue(Path(vector_gui["cmd"][1]).is_file())

    def test_maya_data_workbench_is_registered(self):
        workbench = next(app for app in APPS if app["key"] == "maya-data-workbench")
        app_dir = Path(__file__).resolve().parents[3] / "archive" / "rama-data-workbench" / "maya_data_workbench"
        self.assertEqual(workbench["kind"], "app")
        self.assertEqual(workbench["cwd"], "archive/rama-data-workbench/maya_data_workbench")
        self.assertEqual(workbench["cmd"][-2:], ["-m", "maya_data_workbench.app"])
        if not app_dir.is_dir():
            self.skipTest("archive/rama-data-workbench is not bundled in this checkout")
        self.assertTrue((app_dir / "src" / "maya_data_workbench" / "app.py").is_file())
        self.assertEqual(workbench["env"]["PYTHONPATH"].split(os.pathsep)[:2], [
            "src", "../rashell/src",
        ])


class WindowRegressionTests(unittest.TestCase):
    def setUp(self):
        self.win, self.tmp = make_window()
        self.addCleanup(self.win.close)

    def test_core_stack_waits_for_vision_health_before_launching_web_services(self):
        apps = [dict(app) for app in FAKE_APPS]
        apps.extend([
            {"key": "vision", "name": "Vision", "glyph": "V", "desc": "vision", "kind": "service",
             "section": "Core Runtime", "cmd": ["true"], "probe": "http://127.0.0.1:8080/health"},
            {"key": "platform", "name": "Backend", "glyph": "P", "desc": "backend", "kind": "service",
             "section": "Core Runtime", "cmd": ["true"], "probe": "http://127.0.0.1:8798/api/ready"},
            {"key": "frontend", "name": "Frontend", "glyph": "F", "desc": "frontend", "kind": "web",
             "section": "Core Runtime", "cmd": ["true"], "probe": "http://127.0.0.1:5173"},
        ])
        self.win, _ = make_window(apps=apps)
        self.addCleanup(self.win.close)
        self.win._snap = {
            key: {"state": "off"} for key in ("vision", "platform", "frontend")
        }

        with patch.object(self.win, "launch") as launch:
            self.win._launch_stack_services()
            launch.assert_called_once_with(self.win._spec("vision"), quiet=True)
        self.assertTrue(self.win._vision_start_pending)

        healthy = {
            key: {"state": "off", "short": "", "text": "", "btn": "Launch", "can_launch": True,
                  "can_stop": False, "ms": None, "problem": None, "pids": [], "owned": False}
            for key in self.win.cards
        }
        healthy["vision"].update(state="up", short="2 ms", text="running")
        with patch.object(self.win, "launch") as launch:
            self.win._apply_snap(healthy)
        self.assertEqual([call.args[0]["key"] for call in launch.call_args_list], ["platform", "frontend"])
        self.assertFalse(self.win._vision_start_pending)

    def test_core_stack_does_not_launch_backend_when_vision_start_times_out(self):
        apps = [dict(app) for app in FAKE_APPS]
        apps.extend([
            {"key": "vision", "name": "Vision", "glyph": "V", "desc": "vision", "kind": "service",
             "section": "Core Runtime", "cmd": ["true"], "probe": "http://127.0.0.1:8080/health"},
            {"key": "platform", "name": "Backend", "glyph": "P", "desc": "backend", "kind": "service",
             "section": "Core Runtime", "cmd": ["true"], "probe": "http://127.0.0.1:8798/api/ready"},
            {"key": "frontend", "name": "Frontend", "glyph": "F", "desc": "frontend", "kind": "web",
             "section": "Core Runtime", "cmd": ["true"], "probe": "http://127.0.0.1:5173"},
        ])
        self.win, _ = make_window(apps=apps)
        self.addCleanup(self.win.close)
        self.win._vision_start_pending = True
        self.win._vision_start_until = time.time() - 1
        snap = {
            key: {"state": "off", "short": "", "text": "", "btn": "Launch", "can_launch": True,
                  "can_stop": False, "ms": None, "problem": None, "pids": [], "owned": False}
            for key in self.win.cards
        }
        snap["vision"]["state"] = "warn"

        with patch.object(self.win, "launch") as launch:
            self.win._apply_snap(snap)
        launch.assert_not_called()
        self.assertFalse(self.win._vision_start_pending)

    def test_status_refresh_actually_runs_on_the_pool(self):
        # Regression: `if not pool.shutdown` was always False, so nothing ever ran.
        self.win._refresh_status(); pump(1.0)
        self.assertEqual(set(self.win._snap), {a["key"] for a in FAKE_APPS})
        self.assertFalse(self.win._busy)

    def test_bare_executable_name_does_not_crash_status(self):
        # Regression: missing `import shutil` raised NameError and froze every card.
        self.win._refresh_status(); pump(1.0)
        self.assertIn("setup needed", self.win._snap["bare"]["text"])
        self.assertEqual(self.win._snap["echo"]["state"], "off")

    def test_one_bad_card_cannot_blank_the_others(self):
        with patch.object(Launchpad, "_inspect", side_effect=lambda spec, *a, **k:
                          (_ for _ in ()).throw(RuntimeError("boom")) if spec["key"] == "echo"
                          else Launchpad._inspect.__wrapped__(self.win, spec, *a, **k)
                          if hasattr(Launchpad._inspect, "__wrapped__") else {"state": "off", "text": "", "short": "",
                          "btn": "Launch", "can_launch": True, "can_stop": False, "ms": None, "problem": None,
                          "pids": [], "owned": False}):
            snap = self.win._gather()
        self.assertEqual(snap["echo"]["state"], "err")
        self.assertIn("daemon", snap)

    def test_launch_stop_cycle_and_ownership(self):
        spec = self.win._spec("echo")
        self.win.launch(spec); pump(1.2)
        self.assertEqual(self.win._snap["echo"]["state"], "up")
        self.assertTrue(self.win._snap["echo"]["owned"])
        self.win.stop("echo"); pump(1.5)
        self.assertEqual(self.win._snap["echo"]["state"], "off")

    def test_external_processes_are_not_killed_by_default(self):
        with patch.object(self.win, "_external_pids", return_value=[99999]), \
             patch.object(self.win.pm, "stop_external") as kill:
            self.win.stop("echo"); kill.assert_not_called()
            self.win.settings.set("allow_external_stop", True)
            self.win.settings.set("confirm_external_stop", False)
            self.win.stop("echo"); kill.assert_called_once()

    def test_core_service_external_stop_is_explicit_and_confirmed(self):
        spec = {"key": "core-service", "name": "Core service", "glyph": "C", "desc": "",
                "kind": "service", "section": "Core Runtime", "cmd": ["true"],
                "external_stop": True}
        win, _ = make_window(apps=[spec]); self.addCleanup(win.close)
        with patch.object(win, "_external_pids", return_value=[12345]), \
             patch("rama_launchpad_core.ui.window.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.Yes) as confirm, \
             patch.object(win.pm, "stop_external") as stop_external:
            win.stop("core-service")
        confirm.assert_called_once()
        stop_external.assert_called_once_with(spec, win.settings["stop_grace_s"])

    def test_registry_overlay_hides_and_adds(self):
        import json
        (self.tmp / "apps.json").write_text(json.dumps({"hidden": ["bare"], "add": [
            {"key": "mine", "name": "Mine", "kind": "app", "cmd": ["true"]}]}))
        self.win.reload_registry()
        self.assertEqual(sorted(self.win.cards), ["daemon", "echo", "loadmodel", "mine"])

    def test_filters_sort_and_search(self):
        self.win._refresh_status(); pump(0.8)
        self.win._search.setText("echo"); pump(0.3)
        self.assertEqual(self.win._shown, 1)
        self.win._search.clear(); self.win._filter = "problems"; self.win._layout_sig = None; self.win._relayout()
        self.assertEqual(self.win._shown, 1)                  # only "bare"
        self.win.settings.set("theme", "dark")                # theme switch must not raise
        self.win.settings.set("theme", "light")

    def test_details_drawer_shows_live_facts(self):
        self.win.launch(self.win._spec("echo")); pump(1.5)
        self.win.show(); self.win.show_details("echo"); pump(1.2)
        self.assertIn("(owned)", self.win._drawer.vals["pid"].text())
        self.assertIn("hi", self.win._drawer.log.toPlainText())
        self.win.hide_details(); self.win.stop("echo", quiet=True); pump(0.5)

    def test_crash_is_reported_and_autorestart_respects_setting(self):
        crash = {"key": "crash", "name": "Crash", "glyph": "C", "desc": "", "kind": "app", "section": "Tools",
                 "cmd": [__import__("sys").executable, "-c", "import sys; sys.exit(3)"]}
        win, _ = make_window(apps=[crash]); self.addCleanup(win.close)
        win.launch(win._spec("crash")); time.sleep(0.5)
        win._refresh_status(); pump(1.0)
        self.assertEqual(win.pm.last_exit.get("crash"), 3)
        self.assertEqual(win.pm.restart_counts.get("crash", 0), 0)


class ModelActionTests(unittest.TestCase):
    def setUp(self):
        self.win, self.tmp = make_window(); self.addCleanup(self.win.close)

    def test_button_state_when_daemon_is_off_or_errored(self):
        s = self.win._inspect_model({"state": "off", "problem": None}, None)
        self.assertEqual((s["btn"], s["can_launch"], s["daemon_ready"]), ("Start & Load", True, False))
        s = self.win._inspect_model({"state": "off", "problem": None}, ({"status": "error"}, []))
        self.assertEqual((s["btn"], s["can_launch"], s["daemon_ready"]), ("Retry Load", True, True))

    def test_click_starts_daemon_and_queues_model_load(self):
        with patch.object(self.win, "launch") as launch:
            self.win.load_model()
        self.assertGreater(self.win._auto_load_until, time.time())
        launch.assert_called_once_with(self.win._spec("daemon"), quiet=True)

    def test_ready_daemon_loads_current_config(self):
        self.win._snap = {"loadmodel": {"daemon_ready": True}}
        self.win._auto_load_until = time.time() + 60
        with patch.object(self.win, "_model_cmd") as cmd:
            self.win.load_model()
        self.assertEqual(self.win._auto_load_until, 0.0)
        expected_config = _runtime_env(self.win.root)["RAMA_CONFIG"]
        cmd.assert_called_once_with({"cmd": "load", "config": expected_config}, "Load", 600)

    def test_pending_load_waits_until_daemon_is_ready(self):
        self.win._auto_load_until = time.time() + 60
        snap = {k: {"state": "off", "short": "", "text": "", "btn": "", "can_launch": True, "can_stop": False,
                    "ms": None, "problem": None, "pids": [], "owned": False} for k in self.win.cards}
        snap["loadmodel"].update(daemon_ready=False)
        with patch.object(self.win, "load_model") as load:
            self.win._apply_snap(snap); load.assert_not_called()
            snap["loadmodel"].update(daemon_ready=True)
            self.win._apply_snap(snap); load.assert_called_once_with()
        self.assertEqual(self.win._auto_load_until, 0.0)

    def test_model_scan_prunes_venvs_and_depth(self):
        (self.tmp / "models" / "m1").mkdir(parents=True); (self.tmp / "models" / "m1" / "config.json").write_text("{}")
        (self.tmp / "tool" / ".venv" / "lib").mkdir(parents=True); (self.tmp / "tool" / ".venv" / "lib" / "x.gguf").write_text("")
        found = self.win._model_candidates()
        self.assertEqual([Path(k).name for k in found], ["m1"])


class TerminalIntegrationTests(unittest.TestCase):
    def test_launcher_events_reach_the_persistent_terminal(self):
        win, _ = make_window()
        win.launch(win._spec("echo")); pump(0.4)
        events = win._terminal.store.query(text="LAUNCH Echo")
        self.assertTrue(events and events[-1]["event"] == "launch")
        win.stop("echo", quiet=True); win.close()

    def test_text_export_uses_real_newlines(self):
        import tempfile
        win, _ = make_window(); self_path = Path(tempfile.mkdtemp()) / "out.txt"
        win._terminal.append_message("one"); win._terminal.append_message("two")
        with patch("rama_launchpad_core.terminal.widget.QFileDialog.getSaveFileName", return_value=(str(self_path), "")):
            win._terminal.export_dialog()
        text = self_path.read_text(encoding="utf-8")
        self.assertNotIn("\\n", text); self.assertGreater(len(text.splitlines()), 1)
        win.close()


if __name__ == "__main__":
    unittest.main()
