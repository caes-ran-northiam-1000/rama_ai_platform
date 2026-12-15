import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from rama_server.llm import backends
from rama_server.llm.backends import resolve_project_path

ROOT = Path(__file__).parents[2]
MODEL_CONFIGS = (
    "config/config.json",
    "config/config_v4.json",
    "config/config_v5.json",
    "config/main_configs/admin/config.json",
    "config/main_configs/admin/v4/config.json",
    "config/main_configs/admin/v5/config.json",
    "rama-platform/deploy/config.example.json",
)


def test_project_relative_gguf_path_resolves_to_existing_model_file(tmp_path):
    model = tmp_path / "default_model" / "default.gguf"
    model.parent.mkdir()
    model.write_bytes(b"test fixture")

    resolved = resolve_project_path("default_model/default.gguf", tmp_path)

    assert resolved == str(model)
    assert Path(resolved).is_file()


def test_runtime_configs_reference_project_relative_gguf_model_paths():
    for config_name in MODEL_CONFIGS:
        config = json.loads((ROOT / config_name).read_text(encoding="utf-8"))
        model = config["model"]
        assert model["backend"] in {"daemon", "llamacpp"}, config_name
        if model["backend"] == "llamacpp":
            assert model["path"] == "default_model/default.gguf", config_name
            assert not Path(model["path"]).is_absolute(), config_name
            assert ".." not in Path(model["path"]).parts, config_name
        embedding = config["embedding"]
        assert embedding["backend"] in {"llamacpp_embedding", "openai"}, config_name
        if embedding["backend"] == "llamacpp_embedding":
            model_path = embedding["config"]["model"]
            assert model_path == "default_embedding_model/default.gguf", config_name
            assert not Path(model_path).is_absolute(), config_name
            assert ".." not in Path(model_path).parts, config_name
            assert config["retrieval"]["embedding_model"] in {
                model_path, config["retrieval"].get("embedding_model_name")
            }, config_name
        else:
            assert embedding["config"]["embedding_model"], config_name
        assert config["retrieval"]["query_prefix"] == "", config_name
        assert config["retrieval"]["document_prefix"] == "", config_name


def test_embedding_backend_resolves_relative_model_path(tmp_path, monkeypatch):
    model = tmp_path / "default_embedding_model" / "default.gguf"
    model.parent.mkdir()
    model.write_bytes(b"test fixture")
    loaded = {}

    class FakeEmbedder:
        def __init__(self, model_path, n_gpu_layers, n_ctx):
            loaded.update(model_path=model_path, n_gpu_layers=n_gpu_layers, n_ctx=n_ctx)

    monkeypatch.setattr(backends, "LlamaCppEmbedder", FakeEmbedder)

    backend = backends.build_backend(
        "llamacpp_embedding",
        {"model": "default_embedding_model/default.gguf", "n_gpu_layers": -1, "n_ctx": 2048},
        [],
        tmp_path,
    )

    assert isinstance(backend, FakeEmbedder)
    assert loaded == {"model_path": str(model), "n_gpu_layers": -1, "n_ctx": 2048}


def test_gguf_embedding_backend_loads_and_returns_normalized_vectors(tmp_path, monkeypatch):
    model = tmp_path / "default_embedding_model" / "default.gguf"
    model.parent.mkdir()
    model.write_bytes(b"GGUF")
    loaded = {}

    class FakeLlama:
        metadata = {
            "general.architecture": "gemma3",
            "gemma3.embedding_length": 3,
            "gemma3.context_length": 32768,
        }

        def __init__(self, **kwargs):
            loaded.update(kwargs)

        def embed(self, text):
            assert text == "synthetic input"
            return [3.0, 4.0, 0.0]

        def close(self):
            pass

    monkeypatch.setitem(
        sys.modules,
        "llama_cpp",
        SimpleNamespace(Llama=FakeLlama, llama_supports_gpu_offload=lambda: True),
    )
    backend = backends.LlamaCppEmbedder(str(model), n_gpu_layers=0, n_ctx=2048)

    vectors = asyncio.run(backend.embed(["synthetic input"]))
    asyncio.run(backend.close())

    assert loaded == {
        "model_path": str(model),
        "embedding": True,
        "n_gpu_layers": 0,
        "n_ctx": 2048,
        "verbose": False,
    }
    assert vectors == [[0.6, 0.8, 0.0]]
    assert backend.info()["dimensions"] == 3


def test_deploy_example_uses_local_generation_and_embedding_models():
    config = json.loads(
        (ROOT / "rama-platform/deploy/config.example.json").read_text(encoding="utf-8")
    )

    assert config["model"]["backend"] == "llamacpp"
    assert config["model"]["path"] == "default_model/default.gguf"
    assert config["retrieval"]["embedding_model"] == "default_embedding_model/default.gguf"
    assert config["embedding"]["config"]["model"] == "default_embedding_model/default.gguf"
