import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from rama_slm.model.qwen3 import Qwen3Generator, Qwen3ModelBackend
from rama_slm.model_interface import ModelBackend
from rama_slm.model.inference_engine import InferenceEngine, LoadedBase, ModelLoadError


class FakeEngine:
    def __init__(self):
        self.model = SimpleNamespace(config=SimpleNamespace(model_type="qwen3", max_position_embeddings=32768))
        self.tokenizer = object()
        self.device = "cpu"
        self.calls = []
        self.loaded_adapter = None
        self.adapter_enabled = False

    def load_base(self, model_reference, device, precision):
        self.loaded_base = (model_reference, device, precision)

    def load_adapter(self, adapter_path):
        self.loaded_adapter = adapter_path

    def set_adapter_enabled(self, enabled):
        self.adapter_enabled = enabled

    def generate(self, messages, settings):
        self.calls.append((messages, settings))
        return SimpleNamespace(
            text="Qwen answer",
            generated_tokens=7,
            elapsed_seconds=0.5,
            tokens_per_second=14.0,
        )

    def unload(self):
        self.model = None
        self.tokenizer = None


class Qwen3BackendTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.model_path = Path(self.temporary.name) / "qwen"
        self.model_path.mkdir()
        (self.model_path / "config.json").write_text(json.dumps({"model_type": "qwen3"}), encoding="utf-8")
        (self.model_path / "model.safetensors").touch()

    def tearDown(self):
        self.temporary.cleanup()

    def test_readiness_checks_qwen_architecture_and_weights(self):
        self.assertTrue(Qwen3Generator.is_ready(self.model_path))
        (self.model_path / "model.safetensors").unlink()
        self.assertFalse(Qwen3Generator.is_ready(self.model_path))

    def test_generator_uses_shared_engine_and_passes_thinking_profile(self):
        engine = FakeEngine()
        generator = Qwen3Generator(
            self.model_path,
            generation_config={"thinking_mode": "adaptive"},
            engine=engine,
        )

        answer = generator.generate(
            [{"role": "user", "content": "Compare compatibilism and libertarianism critically."}],
            max_new_tokens=128,
            enable_thinking=True,
            min_p=0.1,
        )

        self.assertEqual(answer, "Qwen answer")
        self.assertEqual(engine.loaded_base[1:], ("auto", "auto"))
        self.assertEqual(engine.calls[0][1].thinking_mode, "on")
        self.assertEqual(engine.calls[0][1].min_p, 0.1)
        self.assertEqual(generator.last_generation_info["generated_tokens"], 7)

    def test_configured_thinking_mode_controls_default(self):
        engine = FakeEngine()
        generator = Qwen3Generator(
            self.model_path,
            generation_config={"thinking_mode": "off"},
            engine=engine,
        )

        generator.generate([{"role": "user", "content": "Compare two views."}])

        self.assertEqual(engine.calls[0][1].thinking_mode, "off")

    def test_qwen3_model_backend_implements_shared_contract(self):
        model = SimpleNamespace(config=SimpleNamespace(model_type="qwen3"))
        backend = Qwen3ModelBackend(
            base_loader=lambda reference, device, precision: LoadedBase(
                model, object(), device, precision,
            ),
        )

        self.assertIsInstance(backend, ModelBackend)
        backend.load_base(str(self.model_path), "cpu", "fp32")
        self.assertTrue(backend.is_loaded)
        self.assertEqual(backend.get_model_info()["architecture"], "qwen3")
        backend.unload()

    def test_qwen3_model_backend_rejects_other_architectures(self):
        model = SimpleNamespace(config=SimpleNamespace(model_type="gemma3"))
        backend = Qwen3ModelBackend(
            base_loader=lambda reference, device, precision: LoadedBase(
                model, object(), device, precision,
            ),
        )

        with self.assertRaisesRegex(ModelLoadError, "Expected a Qwen3 model"):
            backend.load_base(str(self.model_path), "cpu", "fp32")
        self.assertFalse(backend.is_loaded)


if __name__ == "__main__":
    unittest.main()
