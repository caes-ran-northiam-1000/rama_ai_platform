import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

from rama_finetuner.core import PROJECT_ROOT
import rama_finetuner.qt_app as qt_app
from rama_finetuner.core import (
    ExperimentRegistry,
    build_training_metadata,
    validate_resume_checkpoint,
)
from rama_finetuner.evaluate_compare import _generate, write_report_no_overwrite
from rama_finetuner.qt_app import RamaFineTunerApp, parse_evaluation_settings
from scripts.finetune_rama import train_with_resume


class FineTunerV4Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def _metadata(self, root: Path) -> dict:
        model = root / "model"
        model.mkdir()
        (model / "config.json").write_text('{"model_type":"gemma3"}', encoding="utf-8")
        for name in ("train.jsonl", "validation.jsonl", "test.jsonl"):
            (root / name).write_text('{"record_type":"conversation.sft"}\n', encoding="utf-8")
        return build_training_metadata(
            base_model=model,
            base_model_id="google/gemma-3-270m-it",
            train_data=root / "train.jsonl",
            validation_data=root / "validation.jsonl",
            test_data=root / "test.jsonl",
            data_schema="schema0",
            settings={
                "device": "cpu",
                "epochs": 3.0,
                "learning_rate": 0.0001,
                "seed": 17,
            },
        )

    def test_checkpoint_resume_requires_complete_state_and_matching_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            metadata = self._metadata(root)
            output = root / "adapter"
            checkpoint = output / "checkpoint-10"
            checkpoint.mkdir(parents=True)
            (output / "run_config.json").write_text(json.dumps(metadata), encoding="utf-8")
            for name in (
                "trainer_state.json", "optimizer.pt", "scheduler.pt", "rng_state.pth",
                "adapter_model.safetensors", "adapter_config.json",
            ):
                (checkpoint / name).write_text(
                    '{"global_step":10}' if name == "trainer_state.json" else "state",
                    encoding="utf-8",
                )
            path, errors = validate_resume_checkpoint(checkpoint, output, metadata)
            self.assertEqual(path, checkpoint.resolve())
            self.assertEqual(errors, [])

            changed = dict(metadata)
            changed["settings"] = {**metadata["settings"], "epochs": 4.0}
            _, errors = validate_resume_checkpoint(checkpoint, output, changed)
            self.assertTrue(any("settings" in error for error in errors))

            (root / "train.jsonl").write_text('{"record_type":"conversation.sft","changed":true}\n', encoding="utf-8")
            changed_dataset = self._metadata_with_existing(root)
            _, errors = validate_resume_checkpoint(checkpoint, output, changed_dataset)
            self.assertTrue(any("train_data_sha256" in error for error in errors))

            (checkpoint / "optimizer.pt").unlink()
            _, errors = validate_resume_checkpoint(checkpoint, output, metadata)
            self.assertTrue(any("optimizer state" in error for error in errors))

    def _metadata_with_existing(self, root: Path) -> dict:
        return build_training_metadata(
            base_model=root / "model",
            base_model_id="google/gemma-3-270m-it",
            train_data=root / "train.jsonl",
            validation_data=root / "validation.jsonl",
            test_data=root / "test.jsonl",
            data_schema="schema0",
            settings={
                "device": "cpu",
                "epochs": 3.0,
                "learning_rate": 0.0001,
                "seed": 17,
            },
        )

    def test_resume_is_forwarded_to_transformers_trainer(self):
        trainer = Mock()
        checkpoint = Path("/runs/adapter/checkpoint-10")
        train_with_resume(trainer, checkpoint)
        trainer.train.assert_called_once_with(resume_from_checkpoint=str(checkpoint))
        trainer.train.reset_mock()
        train_with_resume(trainer, None)
        trainer.train.assert_called_once_with(resume_from_checkpoint=None)

    def test_evaluation_report_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            report_path = Path(temporary) / "evaluation.json"
            write_report_no_overwrite({"seed": 17}, report_path)
            original = report_path.read_bytes()
            with self.assertRaises(FileExistsError):
                write_report_no_overwrite({"seed": 18}, report_path)
            self.assertEqual(report_path.read_bytes(), original)
            self.assertEqual(json.loads(original), {"seed": 17})

    def test_fresh_registry_records_reproducibility_fields_and_theme_is_dark(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "registry.sqlite3"
            connection = sqlite3.connect(database)
            try:
                connection.execute("""
                    CREATE TABLE runs (
                        run_id TEXT PRIMARY KEY, status TEXT NOT NULL, started_at TEXT NOT NULL,
                        finished_at TEXT, base_model TEXT NOT NULL, train_data TEXT NOT NULL,
                        validation_data TEXT NOT NULL, test_data TEXT, output_dir TEXT NOT NULL,
                        device TEXT NOT NULL, config_json TEXT NOT NULL, train_sha256 TEXT,
                        validation_sha256 TEXT, log_path TEXT NOT NULL, report_path TEXT NOT NULL,
                        exit_code INTEGER, error TEXT
                    )
                """)
                connection.commit()
            finally:
                connection.close()
            ExperimentRegistry(database)
            connection = sqlite3.connect(database)
            try:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(runs)")}
            finally:
                connection.close()
            self.assertTrue({"train_sha256", "validation_sha256", "test_sha256", "trainer_version"} <= columns)

    def test_runs_workspace_selection_does_not_refresh_and_clear_its_table(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = root / "profile.json"
            profile.write_text(json.dumps({"model": {"path": "missing"}}), encoding="utf-8")
            registry_path = root / "registry.sqlite3"
            hardware = {
                "mps_available": False, "cuda_available": False, "machine": "test",
                "platform": "test", "python": "3", "cpu_count": 1,
                "memory_total_bytes": None, "memory_available_bytes": None,
                "torch_version": "missing", "transformers_version": "missing",
                "peft_version": "missing", "mlx_lm_version": "missing", "mlx_available": False,
            }
            with (
                patch.object(qt_app, "ExperimentRegistry", lambda: ExperimentRegistry(registry_path)),
                patch.object(qt_app, "DatasetService", lambda _root: object()),
                patch.object(qt_app, "ObservabilityStore", lambda _root: object()),
                patch.object(qt_app, "detect_hardware", return_value=hardware),
                patch.object(qt_app, "inspect_model", return_value={
                    "path": "missing", "available": False, "model_type": "unknown",
                    "architecture": "unknown", "context_length": None,
                }),
            ):
                app = RamaFineTunerApp(profile)
            try:
                app.registry.create_run({
                    "run_id": "test-run",
                    "status": "failed",
                    "started_at": "2026-01-01T00:00:00+00:00",
                    "base_model": "/model",
                    "train_data": "/train.jsonl",
                    "validation_data": "/validation.jsonl",
                    "test_data": None,
                    "output_dir": "/adapter",
                    "device": "cpu",
                    "config_json": "{malformed",
                    "train_sha256": None,
                    "validation_sha256": None,
                    "test_sha256": None,
                    "trainer_version": None,
                    "log_path": "/run.log",
                    "report_path": "",
                })
                app._refresh_experiments()
                app.runs_table.selectRow(0)
                refresh = Mock(wraps=app._refresh_experiments)
                app._refresh_experiments = refresh
                app._select_experiment()
                refresh.assert_not_called()
                self.assertEqual(app.runs_table.rowCount(), 1)
                self.assertIn("configuration_error", app.run_details.toPlainText())
            finally:
                app.close()
                self.qt_app.processEvents()

    def test_evaluation_settings_validate_sampling_controls(self):
        settings = parse_evaluation_settings(
            limit="5",
            max_new_tokens="256",
            do_sample=True,
            temperature="0.8",
            top_k="40",
            top_p="0.9",
            repetition_penalty="1.1",
            seed="21",
        )
        self.assertEqual(settings, {
            "limit": 5,
            "max_new_tokens": 256,
            "do_sample": True,
            "temperature": 0.8,
            "top_k": 40,
            "top_p": 0.9,
            "repetition_penalty": 1.1,
            "seed": 21,
        })
        with self.assertRaisesRegex(ValueError, "Top-p"):
            parse_evaluation_settings(
                limit="1", max_new_tokens="20", do_sample=False,
                temperature="0.7", top_k="10", top_p="1.5",
                repetition_penalty="1.0", seed="1",
            )

    def test_evaluator_passes_generation_parameters_and_per_case_seed(self):
        generation = {
            "max_new_tokens": 77,
            "do_sample": True,
            "temperature": 0.8,
            "top_k": 40,
            "top_p": 0.9,
            "repetition_penalty": 1.1,
            "seed": 21,
        }
        cases = [
            {"messages": [{"role": "user", "content": "Q1"}]},
            {"messages": [{"role": "user", "content": "Q2"}]},
        ]
        generator = Mock()
        generator.generate.side_effect = ("A1", "A2")
        generator.last_generation_info = {"device": "cpu"}
        with patch("rama_finetuner.evaluate_compare.Gemma3Generator", return_value=generator):
            with patch("torch.manual_seed") as seed:
                output = _generate(
                    Path("/base"), None, cases, "cpu", generation, "test",
                )
        self.assertEqual([call.args[0] for call in seed.call_args_list], [21, 22])
        self.assertEqual(generator.generate.call_args_list[0].kwargs, {
            "max_new_tokens": 77,
            "do_sample": True,
            "temperature": 0.8,
            "top_k": 40,
            "top_p": 0.9,
            "repetition_penalty": 1.1,
        })
        self.assertEqual([item["answer"] for item in output], ["A1", "A2"])


if __name__ == "__main__":
    unittest.main()
