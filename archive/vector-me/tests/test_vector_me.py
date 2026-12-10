import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox

from vector_me import api as api_module
from vector_me.api import ApiClient, ApiError
from vector_me.window import VectorStoreWindow
from vector_me.workers import ProcessRunner


def test_api_retries_expired_dev_session_once(monkeypatch):
    client = ApiClient()
    client.configure("http://localhost:8798", True, "")
    calls = []

    def fake_send(path, body, method):
        calls.append((path, body, method))
        if path == "/api/auth/dev-login":
            return {"csrf_token": "fresh"}
        if sum(call[0] == path for call in calls) == 1:
            raise ApiError("unauthorized", 401)
        return {"ok": True}

    monkeypatch.setattr(client, "_send", fake_send)

    assert client.request("/api/knowledge/search", {"query": "q"}) == {"ok": True}
    assert [call[0] for call in calls] == [
        "/api/auth/dev-login", "/api/knowledge/search",
        "/api/auth/dev-login", "/api/knowledge/search",
    ]
    assert client._csrf == "fresh"


def test_token_storage_never_falls_back_to_plaintext_settings(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    monkeypatch.setattr(api_module, "keyring", None)
    settings = QSettings("Rama", "VectorStoreGUI")

    with pytest.raises(RuntimeError, match="system keyring"):
        api_module.store_token("sensitive-token")
    assert not settings.contains("api_token")

    settings.setValue("api_token", "legacy-token")
    with pytest.raises(RuntimeError, match="plaintext API token"):
        api_module.load_token()
    assert not settings.contains("api_token")


@pytest.mark.skipif(sys.platform == "win32", reason="SIGSTOP/SIGCONT are POSIX-only")
def test_process_runner_pauses_and_resumes_without_restarting(qtbot):
    runner = ProcessRunner()
    output = []
    runner.output.connect(output.append)

    with qtbot.waitSignal(runner.finished, timeout=5000) as finished:
        runner.start(sys.executable, [
            "-u", "-c",
            "import os,time; print('ready:'+str(os.getpid()), flush=True); "
            "time.sleep(0.5); print('done:'+str(os.getpid()), flush=True)",
        ])
        qtbot.waitUntil(lambda: any(line.startswith("ready:") for line in output), timeout=3000)
        process_id = runner.proc.processId()
        runner.pause()
        assert runner.is_paused()
        qtbot.wait(50)
        runner.resume()
        assert not runner.is_paused()

    assert process_id > 0
    assert finished.args == [0, False]
    assert output[0].split(":")[1] == output[-1].split(":")[1]


def test_headless_cli_activates_a_valid_local_store(tmp_path):
    data = tmp_path / "data"
    knowledge = data / "knowledge_store"
    knowledge.mkdir(parents=True)
    (knowledge / "chunks.jsonl").write_text(
        '{"chunk_id":"chunk-1"}\n', encoding="utf-8")
    store = data / "vector_store" / "test-model"
    store.mkdir(parents=True)
    (store / "manifest.json").write_text(json.dumps({
        "status": "complete", "dimensions": 2, "count": 1,
    }), encoding="utf-8")
    (store / "ids.json").write_text('["chunk-1"]', encoding="utf-8")
    (store / "vectors.npy").write_bytes(b"test")
    entrypoint = Path(__file__).resolve().parents[1] / "__main__.py"

    completed = subprocess.run(
        [sys.executable, str(entrypoint), "--activate", "test-model",
         "--data-root", str(data)],
        capture_output=True, text=True, check=False)

    assert completed.returncode == 0, completed.stderr
    active = json.loads((data / "vector_store" / "active.json").read_text())
    assert active["model"] == "test-model"


def test_window_builds_tabs_and_activation_uses_fake_api(
        qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    settings = QSettings("Rama", "VectorStoreGUI")
    settings.setValue("data_root", str(tmp_path / "data"))
    settings.setValue("first_run_done", True)

    data_root = tmp_path / "data"
    knowledge = data_root / "knowledge_store"
    knowledge.mkdir(parents=True)
    (knowledge / "chunks.jsonl").write_text(
        '{"chunk_id":"chunk-1","record_id":"record-1"}\n', encoding="utf-8")
    store = data_root / "vector_store" / "test-model"
    store.mkdir(parents=True)
    (store / "manifest.json").write_text(json.dumps({
        "status": "complete", "dimensions": 2, "count": 1,
    }), encoding="utf-8")
    (store / "ids.json").write_text('["chunk-1"]', encoding="utf-8")

    class FakeApi:
        def __init__(self):
            self.calls = []
            self.base_url = "http://localhost:8798"

        def configure(self, *_args):
            return None

        def request(self, path, body):
            self.calls.append((path, body))
            return {"active_model": body["model"]}

    monkeypatch.setattr(
        QMessageBox, "information", lambda *_args, **_kwargs: QMessageBox.Ok)
    window = VectorStoreWindow()
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: not window._jobs, timeout=5000)
    api = FakeApi()
    window.api = api

    assert [window.tabs.tabText(i) for i in range(window.tabs.count())] == [
        "Dashboard", "Build", "Stores", "Search", "Log",
    ]
    window.activate_model("test-model")
    qtbot.waitUntil(lambda: bool(api.calls), timeout=5000)
    qtbot.waitUntil(lambda: not window._jobs, timeout=5000)
    qtbot.wait(50)
    assert api.calls[0] == (
        "/api/knowledge/vector-store/activate", {"model": "test-model"})
