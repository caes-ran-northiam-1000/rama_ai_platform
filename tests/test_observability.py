import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.cli import main
from rama_slm.observability import ObservabilityStore


class ObservabilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "archive").mkdir()
        (self.root / "data").mkdir()
        (self.root / "config.json").write_text(json.dumps({"paths": {}}), encoding="utf-8")
        self.store = ObservabilityStore(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def test_events_are_persisted_and_filterable(self):
        event = self.store.record_event(
            "dataset.validated", "Dataset check completed",
            severity="warning", actor="operator", details={"invalid_records": 2},
        )

        reopened = ObservabilityStore(self.root)
        events = reopened.list_events(severity="warning")

        self.assertEqual(events[0]["event_id"], event["event_id"])
        self.assertEqual(events[0]["details"], {"invalid_records": 2})
        with self.assertRaises(ValueError):
            self.store.record_event("invalid", "invalid severity", severity="fatal")

    def test_job_lifecycle_enforces_monotonic_progress_and_terminal_states(self):
        job = self.store.create_job("dataset_import", message="Waiting")
        self.store.update_job(job["job_id"], "running", progress=25, message="Reading")
        updated = self.store.update_job(job["job_id"], "running", progress=60)
        completed = self.store.update_job(job["job_id"], "succeeded")

        self.assertEqual(updated["progress"], 60)
        self.assertEqual(updated["message"], "Reading")
        self.assertEqual(completed["progress"], 100)
        self.assertIsNotNone(completed["completed_at"])
        with self.assertRaises(ValueError):
            self.store.update_job(job["job_id"], "running", progress=80)
        other = self.store.create_job("dataset_export")
        with self.assertRaises(ValueError):
            self.store.update_job(other["job_id"], "succeeded")

    def test_health_and_catalog_snapshots_are_durable(self):
        (self.root / "archive" / "data.jsonl").write_text(
            json.dumps({
                "record_type": "knowledge.qa",
                "record_id": "Q-1",
                "question": "Question?",
                "answer": "Answer.",
            }) + "\n",
            encoding="utf-8",
        )

        health = self.store.run_health_check()
        catalog = self.store.snapshot_catalog()
        reopened = ObservabilityStore(self.root)

        self.assertEqual(health["status"], "healthy")
        self.assertEqual(reopened.latest_health()["snapshot_id"], health["snapshot_id"])
        self.assertEqual(reopened.latest_catalog_snapshot()["snapshot_id"], catalog["snapshot_id"])
        self.assertEqual(catalog["counts"]["healthy"], 1)

    def test_store_rejects_paths_outside_project_root(self):
        with tempfile.TemporaryDirectory() as external:
            with self.assertRaises(PermissionError):
                ObservabilityStore(self.root, Path(external) / "outside.sqlite3")

    def test_cli_health_and_job_commands_use_shared_operational_store(self):
        job = self.store.create_job("dataset_import", message="Queued")
        self.store.update_job(job["job_id"], "running", progress=20)

        def invoke(arguments):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                exit_code = main(arguments)
            self.assertEqual(exit_code, 0)
            return json.loads(output.getvalue())

        health = invoke(["health", "check", "--root", str(self.root)])
        latest = invoke(["health", "latest", "--root", str(self.root)])
        catalog = invoke(["health", "catalog", "--root", str(self.root)])
        jobs = invoke(["jobs", "list", "--root", str(self.root), "--status", "running"])
        shown = invoke(["jobs", "show", job["job_id"], "--root", str(self.root)])

        self.assertEqual(latest["snapshot_id"], health["snapshot_id"])
        self.assertIn("snapshot_id", catalog)
        self.assertEqual([item["job_id"] for item in jobs["jobs"]], [job["job_id"]])
        self.assertEqual(shown["progress"], 20)

    def test_cli_discovery_and_dataset_commands_use_shared_dataset_services(self):
        source = self.root / "archive" / "canonical.jsonl"
        source.write_text(json.dumps({
            "record_type": "knowledge.qa",
            "record_id": "CLI-1",
            "question": "What?",
            "answer": "A verified answer.",
        }) + "\n", encoding="utf-8")

        def invoke(arguments):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                exit_code = main(arguments)
            self.assertEqual(exit_code, 0)
            return json.loads(output.getvalue())

        discovered = invoke([
            "discover", "--view", "datasets", "--root", str(self.root),
        ])
        catalog = invoke(["dataset", "list", "--root", str(self.root)])
        item = next(
            item for item in catalog["datasets"]
            if item["location"] == "archive/canonical.jsonl"
        )
        validation = invoke([
            "dataset", "validate", item["dataset_id"], "--root", str(self.root),
        ])

        self.assertTrue(any(
            item["location"] == "archive/canonical.jsonl"
            for item in discovered["datasets"]
        ))
        self.assertEqual(validation["validation_status"], "valid")


if __name__ == "__main__":
    unittest.main()
