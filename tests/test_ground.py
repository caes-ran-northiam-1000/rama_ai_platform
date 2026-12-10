import ast
import inspect
import json
import tempfile
import unittest
from pathlib import Path

from rama_finetuner.qt_app import RamaFineTunerApp
from rama_finetuner.core import ExperimentRegistry
from rama_finetuner.ground import (
    CAPABILITY_REGISTRY,
    PLANNED_MODEL_FAMILIES,
    GroundOrchestrator,
)
from rama_slm.data.schema0 import write_jsonl
from rama_slm.data.schema0_training import export_sft_jsonl


def _training_config(**updates):
    config = {
        "method": "lora",
        "precision": "fp32",
        "quantization": "none",
        "device": "cpu",
        "epochs": 1.0,
        "batch_size": 1,
        "gradient_accumulation_steps": 1,
        "learning_rate": 0.0001,
        "max_seq_length": 256,
        "lora_rank": 8,
        "lora_alpha": 16,
        "lora_dropout": 0.05,
        "seed": 17,
        "max_train_samples": None,
    }
    config.update(updates)
    return config


class GroundOrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.model = self.root / "gemma3"
        self.model.mkdir()
        (self.model / "config.json").write_text(json.dumps({
            "model_type": "gemma3",
            "architectures": ["Gemma3ForCausalLM"],
            "max_position_embeddings": 4096,
        }), encoding="utf-8")
        (self.model / "tokenizer_config.json").write_text(json.dumps({
            "chat_template": "{{ messages }}",
        }), encoding="utf-8")
        (self.model / "tokenizer.json").write_text("{}", encoding="utf-8")
        (self.model / "model.safetensors").write_bytes(b"synthetic model weights")
        self.registry = ExperimentRegistry(self.root / "registry.sqlite3")
        self.service = GroundOrchestrator(
            self.registry,
            hardware_provider=lambda: {"mps_available": False},
            dependency_provider=lambda _name: True,
        )
        self.v2_dataset = self.root / "v2"
        self.v2_dataset.mkdir()
        for split, filename in (
            ("train", "train.jsonl"),
            ("validation", "valid.jsonl"),
            ("test", "test.jsonl"),
        ):
            record = {
                "schema_version": "rama.sft.v2",
                "record_id": f"v2-{split}",
                "split": split,
                "input": "Question?",
                "output": "Answer.",
            }
            (self.v2_dataset / filename).write_text(
                json.dumps(record) + "\n", encoding="utf-8",
            )
        (self.v2_dataset / "manifest.json").write_text(
            json.dumps({"dataset": "synthetic-v2", "source": "synthetic"}),
            encoding="utf-8",
        )
        self.ground_root = self.root / "experiments" / "ground"

    def tearDown(self):
        self.temporary.cleanup()

    def _create_schema0_dataset(self):
        export_dir = self.root / "schema0"
        export_dir.mkdir()
        for split in ("train", "validation", "test"):
            canonical = self.root / f"{split}-canonical.jsonl"
            write_jsonl(canonical, [{
                "record_type": "knowledge.qa",
                "question": f"Question for {split}?",
                "answer": f"Answer for {split}.",
            }])
            export_sft_jsonl(canonical, export_dir / f"{split}.jsonl")
        return export_dir

    def _create_experiment(self, dataset_dir=None, schema="v2"):
        return self.service.create_experiment(
            experiment_root=self.ground_root,
            model_path=self.model,
            model_id="local/gemma3-test",
            model_revision="synthetic-revision",
            dataset_dir=dataset_dir or self.v2_dataset,
            data_schema=schema,
            training_config=_training_config(),
        )

    def test_capability_registry_enables_universal_lora_backend(self):
        self.assertEqual(list(CAPABILITY_REGISTRY), ["transformers_lora_causal"])
        self.assertEqual(CAPABILITY_REGISTRY["transformers_lora_causal"].training_methods, ("lora",))
        self.assertEqual(PLANNED_MODEL_FAMILIES, ())

    def test_ground_workspaces_are_removed_from_finetuner(self):
        source = inspect.getsource(RamaFineTunerApp)
        tree = ast.parse(source)
        methods = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
        }
        self.assertNotIn("_build_ground_setup_page", methods)
        self.assertNotIn("_build_ground_training_page", methods)
        self.assertNotIn("Ground 0.1", source)
        self.assertNotIn("Ground 0.2", source)

    def test_project_creation_is_unique_and_has_immutable_layout(self):
        first = self._create_experiment()
        second = self._create_experiment()
        self.assertNotEqual(first["experiment_id"], second["experiment_id"])
        project_dir = Path(first["project_dir"])
        self.assertTrue((project_dir / "project.json").is_file())
        self.assertTrue((project_dir / "config" / "training.json").is_file())
        for name in (
            "model", "dataset", "splits", "checkpoints", "logs", "metrics",
            "evaluation", "reports",
        ):
            self.assertTrue((project_dir / name).is_dir())
        self.assertEqual(first["status"], "prepared")
        registered = self.registry.get_ground_experiment(first["experiment_id"])
        self.assertEqual(registered["project_dir"], str(project_dir))
        self.assertEqual(json.loads((project_dir / "project.json").read_text())["experiment_id"],
                         first["experiment_id"])

    def test_v2_project_records_split_hashes_and_loads(self):
        project = self._create_experiment()
        loaded = self.service.load_experiment(project["project_dir"])
        self.assertEqual(loaded["dataset"]["schema"], "v2")
        self.assertEqual(set(loaded["dataset"]["splits"]), {"train", "validation", "test"})
        self.assertEqual(loaded["dataset"]["splits"]["validation"]["records"], 1)
        self.assertEqual(
            loaded["dataset"]["preparation_manifest"],
            str((self.v2_dataset / "manifest.json").resolve()),
        )
        self.assertEqual(loaded["model"]["family"], "gemma")
        self.assertEqual(loaded["training"]["random_seed"], 17)

    def test_schema0_splits_are_hashed_and_trainer_command_is_schema_aware(self):
        dataset = self._create_schema0_dataset()
        project = self._create_experiment(dataset, schema="schema0")
        loaded = self.service.load_experiment(project["project_dir"])
        self.assertEqual(loaded["dataset"]["schema"], "schema0")
        command = self.service.build_trainer_command(loaded, python_executable="python")
        self.assertIn("--data-schema", command)
        self.assertEqual(command[command.index("--data-schema") + 1], "schema0")
        self.assertNotIn("--export-manifest", command)

    def test_preflight_rejects_unsupported_model_method_and_output_collision(self):
        unsupported_model = self.root / "qwen"
        unsupported_model.mkdir()
        (unsupported_model / "config.json").write_text(json.dumps({
            "model_type": "qwen2",
            "architectures": ["Qwen2ForCausalLM"],
        }), encoding="utf-8")
        (unsupported_model / "model.safetensors").write_bytes(b"weights")
        result = self.service.preflight(
            model_path=unsupported_model,
            model_id="local/qwen",
            dataset_dir=self.v2_dataset,
            data_schema="v2",
            training_config=_training_config(method="qlora"),
            output_dir=self.root / "new-output",
            hardware={"mps_available": False},
        )
        self.assertFalse(result["ready"])
        self.assertNotIn("model_capability", {item["name"] for item in result["errors"]})
        self.assertIn("training_method", {item["name"] for item in result["errors"]})

        collision = self.root / "existing-output"
        collision.mkdir()
        result = self.service.preflight(
            model_path=self.model,
            model_id="local/gemma3",
            dataset_dir=self.v2_dataset,
            data_schema="v2",
            training_config=_training_config(),
            output_dir=collision,
            hardware={"mps_available": False},
        )
        self.assertIn("output_directory", {item["name"] for item in result["errors"]})

    def test_load_detects_dataset_hash_change_and_preserves_checkpoint_files(self):
        project = self._create_experiment()
        checkpoint = Path(project["project_dir"]) / "checkpoints" / "checkpoint-1"
        checkpoint.mkdir()
        sentinel = checkpoint / "historical.bin"
        sentinel.write_bytes(b"leave intact")
        with self.assertRaisesRegex(ValueError, "registry registration"):
            manifest = Path(project["project_dir"]) / "project.json"
            manifest.write_text(manifest.read_text(encoding="utf-8") + " ", encoding="utf-8")
            self.service.load_experiment(project["project_dir"])
        self.assertEqual(sentinel.read_bytes(), b"leave intact")

        project = self._create_experiment()
        train_path = Path(project["dataset"]["splits"]["train"]["path"])
        train_path.write_text(train_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "split no longer matches"):
            self.service.load_experiment(project["project_dir"])

    def test_resume_and_existing_output_paths_are_never_silent(self):
        with self.assertRaisesRegex(ValueError, "does not support resuming"):
            self.service.create_experiment(
                experiment_root=self.ground_root,
                model_path=self.model,
                model_id="local/gemma3-test",
                model_revision=None,
                dataset_dir=self.v2_dataset,
                data_schema="v2",
                training_config=_training_config(),
                parent_checkpoint=self.root / "checkpoint",
            )
        project = self._create_experiment()
        checkpoint_root = Path(project["project_dir"]) / "checkpoints"
        checkpoint = checkpoint_root / "checkpoint-3"
        checkpoint.mkdir()
        state = checkpoint / "trainer_state.json"
        state.write_text(json.dumps({"global_step": 3}), encoding="utf-8")
        result = self.service.validate_checkpoint(project["project_dir"], checkpoint)
        self.assertFalse(result["valid"])
        self.assertFalse(result["resumable"])
        self.assertEqual(result["global_step"], 3)


if __name__ == "__main__":
    unittest.main()
