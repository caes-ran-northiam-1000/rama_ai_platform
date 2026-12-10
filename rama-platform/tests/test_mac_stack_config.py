"""The Apple Silicon profile must agree with the launcher and the backend code it relies on."""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # rama-platform/
CONFIG = os.path.join(ROOT, "deploy", "config.mac.json")
SCRIPT = os.path.join(ROOT, "deploy", "mac", "start_llama_servers.sh")
CHECKER = os.path.join(ROOT, "deploy", "mac", "check_stack.py")
BACKEND = os.path.join(ROOT, "backend")
def _config():
    with open(CONFIG, encoding="utf-8") as fh:
        return json.load(fh)


def _script() -> str:
    with open(SCRIPT, encoding="utf-8") as fh:
        return fh.read()


def test_chat_model_uses_local_runtime_daemon():
    model = _config()["model"]
    assert model["backend"] == "daemon"
    assert model.get("socket", "runtime/rama-runtime.sock") == "runtime/rama-runtime.sock"
    assert model["model"] == "rama-chat"


def test_embedding_is_a_separate_local_endpoint():
    emb = _config()["embedding"]
    assert emb["backend"] == "openai"
    assert emb["config"]["base_url"].startswith("http://127.0.0.1:8081")
    assert emb["config"]["embedding_model"] == "rama-embed"


def test_lookup_tag_matches_existing_embedding_index():
    cfg = _config()
    assert cfg["retrieval"]["embedding_model_name"] == "rama-embed"
    assert cfg["embedding"]["config"]["embedding_model"] == "rama-embed"


def test_script_aliases_match_config_model_names():
    script = _script()
    cfg = _config()
    assert '--alias "$CHAT_ALIAS"' in script and 'CHAT_ALIAS="rama-chat"' in script
    assert cfg["model"]["model"] == "rama-chat"
    assert 'EMBED_ALIAS="rama-embed"' in script
    assert cfg["embedding"]["config"]["embedding_model"] == "rama-embed"


def test_launcher_defaults_to_repo_model_files():
    script = _script()
    assert 'REPO_ROOT/default_model/default.gguf' in script
    assert 'REPO_ROOT/default_embedding_model/default.gguf' in script


def test_per_slot_context_covers_configured_context_length():
    script = _script()
    total = int(re.search(r"CHAT_CTX=(\d+)", script).group(1))
    slots = int(re.search(r"CHAT_SLOTS=(\d+)", script).group(1))
    assert total // slots >= _config()["generation"]["context_length"]


def test_generation_concurrency_matches_chat_slots():
    script = _script()
    slots = int(re.search(r"CHAT_SLOTS=(\d+)", script).group(1))
    assert slots == 2  # documented in deploy/mac/README.md as RAMA_GENERATION_CONCURRENCY=2
    assert _config()["server"]["generation_concurrency"] == slots


def test_launcher_is_valid_bash():
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash not available")
    result = subprocess.run([bash, "-n", SCRIPT], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_checker_compiles():
    import py_compile
    py_compile.compile(CHECKER, doraise=True)
    with open(CHECKER, encoding="utf-8") as fh:
        checker = fh.read()
    assert 'RAMA_EXPECT_EMBED_DIM", "640"' in checker
    assert "dims == expected_dims" in checker


def test_backend_builds_from_the_mac_profile():
    httpx = pytest.importorskip("httpx")  # noqa: F841 - backend needs the real client
    from pathlib import Path
    if BACKEND not in sys.path:
        sys.path.insert(0, BACKEND)
    from rama_server.llm.backends import build_backend
    from rama_server.settings import load_settings

    cfg = _config()
    settings = load_settings(CONFIG, Path(ROOT))
    chat = build_backend(cfg["model"]["backend"], cfg["model"], settings.allowed_model_hosts, Path(ROOT))
    emb = build_backend(cfg["embedding"]["backend"], cfg["embedding"]["config"],
                        settings.allowed_model_hosts, Path(ROOT))
    assert chat.name == "daemon"
    assert chat.sock_path == cfg["model"].get("socket", "runtime/rama-runtime.sock")
    assert emb.supports_embeddings


def test_explicit_openai_profile_is_not_overridden_by_a_running_daemon(monkeypatch):
    import asyncio
    if BACKEND not in sys.path:
        sys.path.insert(0, BACKEND)
    from rama_server.llm import manager as manager_module
    from rama_server.llm.manager import ModelManager
    from pathlib import Path

    class ReadyDaemon:
        def __init__(self, *_args, **_kwargs):
            pass

        async def health(self):
            return {"ok": True}

    activated = []

    async def activate(backend, config):
        activated.append((backend, config))

    manager = ModelManager(Path(ROOT), ["127.0.0.1", "localhost"])
    monkeypatch.setattr(manager_module, "DaemonBackend", ReadyDaemon)
    monkeypatch.setattr(manager, "activate", activate)
    config = {**_config()["model"], "backend": "openai",
              "base_url": "http://127.0.0.1:8080/v1"}

    asyncio.run(manager.activate_from_config(config))

    assert activated == [("openai", config)]
