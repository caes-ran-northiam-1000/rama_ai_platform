import contextlib
import gzip
import io
import json
import tempfile
import unittest
from pathlib import Path

from rama_slm.discovery import DataCatalog, DiscoveryService, SystemRegistry
from rama_slm.cli import main


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "archive").mkdir()
        (self.root / "data").mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def test_scans_repeatably_without_modifying_sources_and_reports_ids(self):
        record = {
            "record_type": "knowledge.qa",
            "record_id": "Q-1",
            "question": "What is justice?",
            "answer": "A test answer.",
        }
        source = self.root / "archive" / "canonical.jsonl"
        source.write_text(json.dumps(record) + "\n" + json.dumps({
            "record_type": "knowledge.qa",
            "question": "What is care?",
            "answer": "Another test answer.",
        }) + "\n", encoding="utf-8")
        copy = self.root / "data" / "copy.jsonl"
        copy.write_bytes(source.read_bytes())
        config = self.root / "config.json"
        config.write_text(json.dumps({
            "paths": {"knowledge_source": "archive/canonical.jsonl"},
        }), encoding="utf-8")
        before = {
            path: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in (source, copy, config)
        }

        catalog = DataCatalog(self.root)
        first = catalog.scan()
        second = catalog.scan()
        first_by_location = {item["location"]: item for item in first["datasets"]}
        second_by_location = {item["location"]: item for item in second["datasets"]}

        expected = (
            "dataset_id", "location", "format", "schema", "record_count",
            "valid_record_count", "invalid_record_count", "missing_identifier_count",
            "duplicate_identifier_count", "file_size_bytes", "content_fingerprint",
            "validation_status", "health_status", "source_kind", "authority",
        )
        self.assertEqual(
            {key: first_by_location["archive/canonical.jsonl"][key] for key in expected},
            {key: second_by_location["archive/canonical.jsonl"][key] for key in expected},
        )
        dataset = first_by_location["archive/canonical.jsonl"]
        self.assertEqual(dataset["record_count"], 2)
        self.assertEqual(dataset["valid_record_count"], 2)
        self.assertEqual(dataset["invalid_record_count"], 0)
        self.assertEqual(dataset["missing_identifier_count"], 1)
        self.assertEqual(dataset["validation_status"], "valid")
        self.assertEqual(dataset["health_status"], "warning")
        self.assertEqual(dataset["authority"], "unknown")
        self.assertNotEqual(
            first_by_location["archive/canonical.jsonl"]["dataset_id"],
            first_by_location["data/copy.jsonl"]["dataset_id"],
        )
        self.assertEqual(
            first_by_location["archive/canonical.jsonl"]["content_fingerprint"],
            first_by_location["data/copy.jsonl"]["content_fingerprint"],
        )
        self.assertIn(
            first_by_location["data/copy.jsonl"]["dataset_id"],
            first_by_location["archive/canonical.jsonl"]["content_equivalent_dataset_ids"],
        )
        for path, state in before.items():
            self.assertEqual(path.read_bytes(), state[0])
            self.assertEqual(path.stat().st_mtime_ns, state[1])

    def test_reports_duplicate_ids_and_invalid_schema0_records(self):
        path = self.root / "archive" / "records.jsonl"
        valid = {
            "record_type": "knowledge.qa",
            "record_id": "duplicate",
            "question": "Question?",
            "answer": "Answer.",
        }
        invalid = {
            "record_type": "knowledge.qa",
            "record_id": "duplicate",
            "question": "",
            "answer": "Missing question.",
        }
        path.write_text(
            json.dumps(valid) + "\n" + json.dumps(invalid) + "\n",
            encoding="utf-8",
        )

        result = DataCatalog(self.root).scan()["datasets"][0]

        self.assertEqual(result["record_count"], 2)
        self.assertEqual(result["valid_record_count"], 1)
        self.assertEqual(result["invalid_record_count"], 1)
        self.assertEqual(result["duplicate_identifier_count"], 1)
        self.assertEqual(result["missing_identifier_count"], 0)
        self.assertEqual(result["validation_status"], "invalid")
        self.assertEqual(result["health_status"], "unhealthy")
        self.assertTrue(result["issues"])

    def test_explicit_legacy_tag_compatibility_is_reported_without_source_changes(self):
        source = self.root / "archive" / "legacy.jsonl"
        source.write_text(json.dumps({
            "record_type": "knowledge.qa",
            "record_id": "legacy-1",
            "question": "What?",
            "answer": "An answer.",
            "tags": "ethics; philosophy",
        }) + "\n", encoding="utf-8")
        before = source.read_bytes()

        result = DataCatalog(self.root).scan()["datasets"][0]

        self.assertEqual(result["schema"]["schema_id"], "rama.schema0.legacy-json-tags")
        self.assertEqual(result["validation_status"], "valid")
        self.assertEqual(result["valid_record_count"], 1)
        self.assertEqual(source.read_bytes(), before)

    def test_compressed_jsonl_is_discovered_and_inspected_without_mutation(self):
        source = self.root / "archive" / "records.jsonl.gz"
        payload = (json.dumps({
            "record_type": "knowledge.qa",
            "record_id": "compressed-1",
            "question": "Question?",
            "answer": "Answer.",
        }) + "\n").encode()
        source.write_bytes(gzip.compress(payload))
        before = source.read_bytes()

        dataset = DataCatalog(self.root).scan()["datasets"][0]

        self.assertEqual(dataset["format"], "jsonl.gz")
        self.assertEqual(dataset["record_count"], 1)
        self.assertEqual(dataset["validation_status"], "valid")
        self.assertEqual(source.read_bytes(), before)

    def test_missing_configured_resource_is_not_reported_as_empty_or_healthy(self):
        (self.root / "config.json").write_text(json.dumps({
            "paths": {"knowledge_source": "archive/not-created.jsonl"},
        }), encoding="utf-8")

        result = DataCatalog(self.root).scan()["datasets"][0]

        self.assertEqual(result["location"], "archive/not-created.jsonl")
        self.assertEqual(result["scan_status"], "missing")
        self.assertEqual(result["health_status"], "unknown")
        self.assertIsNone(result["record_count"])
        self.assertEqual(result["authority"], "unknown")

    def test_external_configured_source_is_reported_but_not_read(self):
        with tempfile.TemporaryDirectory() as external:
            outside = Path(external) / "outside.jsonl"
            outside.write_text("{}\n", encoding="utf-8")
            (self.root / "config.json").write_text(json.dumps({
                "paths": {"knowledge_source": str(outside)},
            }), encoding="utf-8")

            result = DataCatalog(self.root).scan()

            self.assertEqual(result["datasets"], [])
            self.assertEqual(result["scan_errors"][0]["status"], "unverified")

    def test_invalid_json_file_is_not_reported_as_empty_or_healthy(self):
        path = self.root / "data" / "invalid.json"
        path.write_text("{broken", encoding="utf-8")

        result = DataCatalog(self.root).scan()["datasets"][0]

        self.assertEqual(result["scan_status"], "invalid")
        self.assertEqual(result["validation_status"], "invalid")
        self.assertEqual(result["health_status"], "unhealthy")
        self.assertIsNone(result["record_count"])
        self.assertTrue(result["issues"])

    def test_json_array_counts_non_object_rows_as_invalid(self):
        path = self.root / "data" / "records.json"
        path.write_text(json.dumps([
            {
                "record_type": "knowledge.qa",
                "question": "What?",
                "answer": "An answer.",
            },
            "not a record object",
        ]), encoding="utf-8")

        result = DataCatalog(self.root).scan()["datasets"][0]

        self.assertEqual(result["record_count"], 2)
        self.assertIsNone(result["valid_record_count"])
        self.assertEqual(result["invalid_record_count"], 1)
        self.assertEqual(result["validation_status"], "invalid")
        self.assertEqual(result["health_status"], "unhealthy")

    def test_table_counts_are_reported_without_claiming_schema_validity(self):
        table = self.root / "data" / "rows.tsv"
        table.write_text("record_id\tlabel\nA\tone\nA\ttwo\n\tthree\n", encoding="utf-8")

        result = DataCatalog(self.root).scan()["datasets"][0]

        self.assertEqual(result["record_count"], 3)
        self.assertEqual(result["duplicate_identifier_count"], 1)
        self.assertEqual(result["missing_identifier_count"], 1)
        self.assertEqual(result["valid_record_count"], None)
        self.assertEqual(result["validation_status"], "unverified")
        self.assertEqual(result["health_status"], "unknown")

    def test_registry_lists_current_applications_without_retired_processor(self):
        resources = SystemRegistry(self.root).list_resources()
        by_id = {resource["resource_id"]: resource for resource in resources}

        self.assertNotIn("app.rdw", by_id)
        self.assertNotIn("app.combinator", by_id)
        self.assertNotIn("app.ifc", by_id)
        self.assertIn("database.accounts", by_id)

    def test_discovery_service_resolves_dataset_ids_and_lists_resources(self):
        path = self.root / "archive" / "knowledge.jsonl"
        path.write_text(json.dumps({
            "record_type": "knowledge.qa",
            "question": "What?",
            "answer": "An answer.",
        }) + "\n", encoding="utf-8")
        discovery = DiscoveryService(self.root)

        catalog = discovery.list_datasets()
        dataset_id = catalog["datasets"][0]["dataset_id"]

        self.assertEqual(discovery.get_dataset(dataset_id)["location"], "archive/knowledge.jsonl")
        self.assertEqual(discovery.get_dataset("unknown"), None)
        resources = discovery.list_resources()["resources"]
        self.assertTrue(any(resource["resource_id"] == dataset_id for resource in resources))

    def test_cli_exposes_read_only_dataset_discovery(self):
        source = self.root / "archive" / "data.jsonl"
        source.write_text(json.dumps({
            "record_type": "knowledge.qa",
            "question": "What?",
            "answer": "An answer.",
        }) + "\n", encoding="utf-8")
        output = io.StringIO()

        with contextlib.redirect_stdout(output):
            exit_code = main(["discover", "--root", str(self.root)])

        self.assertEqual(exit_code, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["datasets"][0]["location"], "archive/data.jsonl")


if __name__ == "__main__":
    unittest.main()
