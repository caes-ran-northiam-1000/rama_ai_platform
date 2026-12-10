import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import torch

from rama_slm.model.inference_engine import (
    GenerationSettings,
    InferenceEngine,
    InferenceError,
    LoadedBase,
    ModelLoadError,
    load_transformers_base,
)
from rama_slm.model.inference_engine import messages_for_prompt


class FakeTokenizer:
    pad_token_id = 0
    eos_token_id = 2
    model_max_length = 8192

    def __init__(self):
        self.template_kwargs = []
        self.decoded_tokens = []

    def apply_chat_template(self, messages, **kwargs):
        del messages
        self.template_kwargs.append(dict(kwargs))
        return {
            "input_ids": torch.tensor([[1, 2, 3, 4, 5, 6]]),
            "attention_mask": torch.ones((1, 6), dtype=torch.long),
        }

    def decode(self, tokens, skip_special_tokens=True):
        del skip_special_tokens
        self.decoded_tokens.append(tokens.tolist())
        return "response from fake model"


class FakeModel:
    class Config:
        max_position_embeddings = 128

    def __init__(self):
        self.config = self.Config()
        self.calls = []

    def generate(self, input_ids, **kwargs):
        self.calls.append((input_ids.clone(), kwargs))
        continuation = torch.tensor([[7, 8]])
        return torch.cat((input_ids, continuation), dim=-1)

    def eval(self):
        return self

    def to(self, _device):
        return self


class FakeAdapterModel:
    def __init__(self, base):
        self.base = base
        self.adapter_active = True
        self.calls = []
        self.config = base.config

    def generate(self, **kwargs):
        self.calls.append(self.adapter_active)
        return self.base.generate(**kwargs)

    @contextmanager
    def disable_adapter(self):
        was_active = self.adapter_active
        self.adapter_active = False
        try:
            yield
        finally:
            self.adapter_active = was_active

    def unload(self):
        return self.base


class ModelTesterEngineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.base_path = self.root / "base"
        self.base_path.mkdir()
        (self.base_path / "config.json").write_text("{}", encoding="utf-8")
        (self.base_path / "model.safetensors").touch()
        self.base_model = FakeModel()
        self.tokenizer = FakeTokenizer()
        self.adapter_wrapper = None

        def base_loader(reference, device, precision):
            del reference, device, precision
            return LoadedBase(self.base_model, self.tokenizer, "cpu", "FP32")

        def adapter_loader(base, _adapter_path):
            self.adapter_wrapper = FakeAdapterModel(base)
            return self.adapter_wrapper

        self.engine = InferenceEngine(base_loader, adapter_loader)
        self.engine.load_base(str(self.base_path), "CPU", "FP32")
        self.messages = [{"role": "user", "content": "Question?"}]
        self.settings = GenerationSettings(
            temperature=0.4,
            top_p=0.75,
            top_k=32,
            max_new_tokens=8,
            repetition_penalty=1.1,
            do_sample=False,
            num_beams=3,
            context_length=12,
        )

    def tearDown(self):
        self.engine.unload()
        self.temporary.cleanup()

    def _make_adapter(self):
        adapter = self.root / "adapter"
        adapter.mkdir()
        (adapter / "adapter_config.json").write_text(
            json.dumps({
                "peft_type": "LORA",
                "base_model_name_or_path": str(self.base_path),
            }),
            encoding="utf-8",
        )
        (adapter / "adapter_model.safetensors").touch()
        return adapter

    def test_base_only_generation_uses_loaded_base_and_passes_settings(self):
        result = self.engine.generate(self.messages, self.settings)

        self.assertEqual(result.configuration, "BASE MODEL")
        self.assertEqual(result.text, "response from fake model")
        self.assertEqual(len(self.base_model.calls), 1)
        input_ids, options = self.base_model.calls[0]
        self.assertLessEqual(input_ids.shape[-1], 4)
        self.assertEqual(options["max_new_tokens"], 8)
        self.assertEqual(options["do_sample"], False)
        self.assertNotIn("temperature", options)
        self.assertNotIn("top_p", options)
        self.assertNotIn("top_k", options)
        self.assertEqual(options["repetition_penalty"], 1.1)
        self.assertEqual(options["num_beams"], 3)

    def test_encoder_decoder_decodes_full_decoder_output(self):
        self.base_model.config.is_encoder_decoder = True

        self.engine.generate(self.messages, self.settings)

        self.assertEqual(self.tokenizer.decoded_tokens[-1], [3, 4, 5, 6, 7, 8])

    def test_qwen3_template_receives_thinking_mode_and_min_p(self):
        self.base_model.config.model_type = "qwen3"
        settings = GenerationSettings(
            max_new_tokens=8,
            context_length=12,
            min_p=0.1,
            thinking_mode="on",
        )

        self.engine.generate(self.messages, settings)

        self.assertTrue(self.tokenizer.template_kwargs[-1]["enable_thinking"])
        self.assertEqual(self.base_model.calls[-1][1]["min_p"], 0.1)

    def test_adapter_enabled_and_disabled_routes_explicitly_without_reload(self):
        adapter = self._make_adapter()
        self.engine.load_adapter(str(adapter))
        self.engine.set_adapter_enabled(True)

        adapted = self.engine.generate(self.messages, self.settings)
        self.assertEqual(adapted.configuration, "BASE MODEL + ADAPTER")
        self.assertEqual(self.adapter_wrapper.calls, [True])

        self.engine.set_adapter_enabled(False)
        base_only = self.engine.generate(self.messages, self.settings)
        self.assertEqual(base_only.configuration, "BASE MODEL")
        self.assertEqual(self.adapter_wrapper.calls, [True, False])
        self.assertEqual(self.engine.base_reference, str(self.base_path.resolve()))

    def test_loading_a_replacement_adapter_keeps_the_same_base_model(self):
        first = self._make_adapter()
        self.engine.load_adapter(str(first))
        second = self.root / "replacement-adapter"
        second.mkdir()
        (second / "adapter_config.json").write_text(
            json.dumps({"peft_type": "LORA"}), encoding="utf-8",
        )
        (second / "adapter_model.safetensors").touch()

        self.engine.load_adapter(str(second))

        self.assertEqual(self.engine.adapter_path, second.resolve())
        self.assertIs(self.adapter_wrapper.base, self.base_model)
        self.assertEqual(self.engine.base_reference, str(self.base_path.resolve()))

    def test_failed_adapter_load_clears_model_and_never_falls_back(self):
        adapter = self._make_adapter()
        (adapter / "adapter_model.safetensors").unlink()
        with self.assertRaisesRegex(ModelLoadError, "model was unloaded"):
            self.engine.load_adapter(str(adapter))

        self.assertFalse(self.engine.is_loaded)
        with self.assertRaisesRegex(InferenceError, "Load a base model"):
            self.engine.generate(self.messages, self.settings)

    def test_full_model_checkpoint_is_rejected_as_an_adapter(self):
        checkpoint = self.root / "full-checkpoint"
        checkpoint.mkdir()
        (checkpoint / "model.safetensors").touch()
        with self.assertRaisesRegex(ModelLoadError, "adapter_config.json"):
            self.engine.load_adapter(str(checkpoint))
        self.assertFalse(self.engine.is_loaded)

    def test_adapter_cannot_be_enabled_until_it_is_loaded(self):
        with self.assertRaisesRegex(InferenceError, "Load a compatible adapter"):
            self.engine.set_adapter_enabled(True)

    def test_failed_prompt_is_not_committed_and_retry_history_alternates(self):
        history = [
            {"role": "user", "content": "First question"},
            {"role": "assistant", "content": "First answer"},
        ]
        failed_attempt = messages_for_prompt(history, "Prompt that fails")
        self.assertEqual(
            [message["role"] for message in failed_attempt],
            ["user", "assistant", "user"],
        )
        self.assertEqual(len(history), 2)

        retry = messages_for_prompt(history, "Retry after failure")
        self.assertEqual(
            [message["role"] for message in retry],
            ["user", "assistant", "user"],
        )
        result = self.engine.generate(retry, self.settings)
        self.assertEqual(result.configuration, "BASE MODEL")

    def test_engine_reports_invalid_role_order_before_tokenization(self):
        with self.assertRaisesRegex(InferenceError, "roles must alternate"):
            self.engine.generate(
                [
                    {"role": "user", "content": "First"},
                    {"role": "user", "content": "Second"},
                ],
                self.settings,
            )


class TransformersLoaderTests(unittest.TestCase):
    def test_loader_selects_encoder_decoder_and_propagates_custom_code_choice(self):
        calls = []

        class FakeConfigLoader:
            @staticmethod
            def from_pretrained(reference, **options):
                calls.append(("config", reference, options))
                return SimpleNamespace(is_encoder_decoder=True)

        class FakeTokenizerLoader:
            @staticmethod
            def from_pretrained(reference, **options):
                calls.append(("tokenizer", reference, options))
                return FakeTokenizer()

        class FakeModelLoader:
            @staticmethod
            def from_pretrained(reference, **options):
                calls.append(("model", reference, options))
                return FakeModel()

        def unexpected_causal_load(*_args, **_kwargs):
            raise AssertionError("Causal model loader used for an encoder-decoder model.")

        transformers = ModuleType("transformers")
        transformers.AutoConfig = FakeConfigLoader
        transformers.AutoTokenizer = FakeTokenizerLoader
        transformers.AutoModelForSeq2SeqLM = FakeModelLoader
        transformers.AutoModelForCausalLM = type(
            "CausalModelLoader",
            (),
            {"from_pretrained": staticmethod(unexpected_causal_load)},
        )
        with patch.dict(sys.modules, {"transformers": transformers}):
            loaded = load_transformers_base(
                "org/text-to-text",
                "cpu",
                "fp32",
                trust_remote_code=True,
            )

        self.assertEqual(loaded.device, "cpu")
        self.assertEqual([call[0] for call in calls], ["config", "tokenizer", "model"])
        self.assertTrue(all(call[2]["trust_remote_code"] for call in calls))


if __name__ == "__main__":
    unittest.main()
