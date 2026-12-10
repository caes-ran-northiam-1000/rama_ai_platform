"""Regression tests for fine-tuner Batch-1 defect fixes (audit report P0/P1)."""
import json
import tempfile
import unittest
from pathlib import Path

from rama_finetuner.core import build_training_metadata, inspect_model, new_run_id
from rama_finetuner.ground import capability_for_model, CAPABILITY_REGISTRY


def _model_dir(root: Path, *, weights=True, index=None, missing_shard=False) -> Path:
    m = root / "model"
    m.mkdir(parents=True, exist_ok=True)
    (m / "config.json").write_text(json.dumps({
        "model_type": "qwen3", "architectures": ["Qwen3ForCausalLM"],
        "max_position_embeddings": 4096,
    }), encoding="utf-8")
    (m / "tokenizer_config.json").write_text(json.dumps({"chat_template": "x"}), encoding="utf-8")
    if weights:
        (m / "model.safetensors").write_bytes(b"w")
    if index is not None:
        (m / "model.safetensors.index.json").write_text(json.dumps({
            "weight_map": {"a": "model-00001-of-00002.safetensors",
                           "b": "model-00002-of-00002.safetensors"},
        }), encoding="utf-8")
        if not missing_shard:
            (m / "model-00001-of-00002.safetensors").write_bytes(b"w")
            (m / "model-00002-of-00002.safetensors").write_bytes(b"w")
    return m


class InspectModelTests(unittest.TestCase):
    def test_index_without_shards_not_ready(self):
        with tempfile.TemporaryDirectory() as td:
            m = _model_dir(Path(td), weights=False,
                           index={"weight_map": {"a": "missing-00001.safetensors"}},
                           missing_shard=True)
            info = inspect_model(m)
            self.assertFalse(info["weights_ready"])
            self.assertFalse(info["available"])
            self.assertTrue(info["missing_shards"])

    def test_index_with_all_shards_ready(self):
        with tempfile.TemporaryDirectory() as td:
            m = _model_dir(Path(td), weights=False, index={})
            info = inspect_model(m)
            self.assertTrue(info["weights_ready"])
            self.assertTrue(info["available"])

    def test_plain_weights_ready(self):
        with tempfile.TemporaryDirectory() as td:
            info = inspect_model(_model_dir(Path(td)))
            self.assertTrue(info["available"])
            self.assertEqual(info["model_type"], "qwen3")


class CapabilityTests(unittest.TestCase):
    def test_known_causal_matches(self):
        cap = capability_for_model({"model_type": "qwen3",
                                    "architecture": "Qwen3ForCausalLM"})
        self.assertIsNotNone(cap)
        self.assertEqual(cap.capability_id, "transformers_lora_causal")

    def test_unknown_arch_rejected(self):
        self.assertIsNone(capability_for_model(
            {"model_type": "unknown_xyz", "architecture": "WeirdModel"}))

    def test_encoder_rejected(self):
        self.assertIsNone(capability_for_model(
            {"model_type": "bert", "architecture": "BertModel"}))

    def test_forcausallm_suffix_matches(self):
        self.assertIsNotNone(capability_for_model(
            {"model_type": "custom_thing", "architecture": "MyCustomForCausalLM"}))


class MetadataTests(unittest.TestCase):
    def test_build_training_metadata_has_app_version(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            m = _model_dir(root)
            ds = root / "ds"; ds.mkdir()
            (ds / "train.jsonl").write_text('{"input":"q","output":"a"}\n')
            (ds / "validation.jsonl").write_text('{"input":"q","output":"a"}\n')
            meta = build_training_metadata(
                base_model=m, base_model_id="x", train_data=ds / "train.jsonl",
                validation_data=ds / "validation.jsonl", test_data=None,
                data_schema="schema0", settings={"epochs": 1})
            self.assertIn("app_version", meta)
            self.assertTrue(meta["app_version"])


if __name__ == "__main__":
    unittest.main()
