from pathlib import Path
from types import SimpleNamespace

from rama_slm.cli import _make_orchestrator
from rama_slm.model.transformers_generator import TransformersGenerator


class FakeEngine:
    def __init__(self):
        self.model = object()
        self.tokenizer = object()
        self.device = "cpu"
        self.precision = "FP32"
        self.adapter_path = None
        self.calls = []

    def load_base(self, reference, device, precision):
        self.calls.append(("base", reference, device, precision))

    def load_adapter(self, adapter_path):
        self.adapter_path = Path(adapter_path)
        self.calls.append(("adapter", adapter_path))

    def set_adapter_enabled(self, enabled):
        self.calls.append(("adapter_enabled", enabled))

    def generate(self, messages, settings):
        self.calls.append(("generate", messages, settings))
        return SimpleNamespace(
            text="model response",
            generated_tokens=3,
            elapsed_seconds=0.5,
            tokens_per_second=6.0,
            settings=settings,
        )

    def unload(self):
        self.calls.append(("unload",))


def test_generator_accepts_hub_reference_and_forwards_generation_profile(tmp_path):
    adapter = tmp_path / "adapter"
    engine = FakeEngine()
    generator = TransformersGenerator(
        "org/text-model",
        device="cpu",
        adapter_path=adapter,
        generation_config={"context_length": 2048},
        precision="fp32",
        trust_remote_code=True,
        engine=engine,
    )
    messages = [{"role": "user", "content": "Question"}]

    response = generator.generate(
        messages,
        max_new_tokens=128,
        do_sample=True,
        temperature=0.5,
        top_k=12,
        top_p=0.8,
        repetition_penalty=1.2,
    )

    assert response == "model response"
    assert engine.calls[:3] == [
        ("base", "org/text-model", "cpu", "fp32"),
        ("adapter", str(adapter)),
        ("adapter_enabled", True),
    ]
    settings = engine.calls[-1][2]
    assert settings.context_length == 2048
    assert settings.max_new_tokens == 128
    assert settings.temperature == 0.5
    assert generator.last_generation_info["model"] == "org/text-model"
    assert generator.last_generation_info["precision"] == "FP32"


def test_generator_unloads_shared_engine():
    engine = FakeEngine()
    generator = TransformersGenerator("org/text-model", engine=engine)

    generator.unload()

    assert engine.calls[-1] == ("unload",)


def test_cli_preserves_hugging_face_ids_for_transformers_backend(monkeypatch, tmp_path):
    received = {}

    class FakeOrchestrator:
        def __init__(self, *args, **kwargs):
            received["args"] = args
            received["kwargs"] = kwargs

    monkeypatch.setattr("rama_slm.core.orchestrator.RamaOrchestrator", FakeOrchestrator)

    _make_orchestrator(
        {
            "model": {
                "backend": "transformers",
                "path": "org/text-model",
                "precision": "bf16",
                "trust_remote_code": True,
            },
            "paths": {},
        },
        store=tmp_path / "knowledge.jsonl",
        feedback_path=tmp_path / "feedback.tsv",
    )

    assert received["kwargs"]["model_path"] == "org/text-model"
    assert received["kwargs"]["model_precision"] == "bf16"
    assert received["kwargs"]["trust_remote_code"] is True


def test_orchestrator_routes_transformers_model_and_generation_options(monkeypatch, tmp_path):
    from rama_slm.core.orchestrator import RamaOrchestrator

    received = {}

    class FakeGenerator:
        def __init__(self, model_reference, **options):
            received["model_reference"] = model_reference
            received["options"] = options
            self.model = object()
            self.tokenizer = object()
            self.device = "cpu"
            self.adapter_path = None

        def generate(self, messages, **options):
            received["generation"] = (messages, options)
            return "text response"

    monkeypatch.setattr(
        "rama_slm.model.transformers_generator.TransformersGenerator",
        FakeGenerator,
    )
    knowledge = tmp_path / "knowledge.jsonl"
    knowledge.write_text("", encoding="utf-8")
    runtime = RamaOrchestrator(
        knowledge,
        device="cpu",
        generator_backend="transformers",
        model_path="org/text-model",
        generation_config={"context_length": 2048},
        model_precision="bf16",
        trust_remote_code=True,
    )

    response, mode = runtime._generate_messages(
        [{"role": "user", "content": "Question"}],
        64,
        True,
        0.6,
        25,
        0.85,
        1.1,
    )

    assert response == "text response"
    assert mode == "transformers_independent"
    assert received["model_reference"] == "org/text-model"
    assert received["options"]["precision"] == "bf16"
    assert received["options"]["trust_remote_code"] is True
    assert received["generation"][1]["repetition_penalty"] == 1.1
