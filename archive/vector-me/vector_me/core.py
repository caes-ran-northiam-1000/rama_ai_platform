"""Filesystem and validation logic for Rama vector stores (no Qt dependency)."""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_ROOT = ROOT / "data"
GENERATOR = ROOT / "scripts" / "generate_embeddings.py"
EXPORTER = ROOT / "scripts" / "export_knowledge_store.py"
TESTS_FILENAME = "vector_store_tests.json"
SAFE_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,127}$")
KEYRING_SERVICE = "RamaVectorStoreGUI"

OWNER_TEST_TEMPLATE = [{
    "name": "Owner impulse question",
    "query": ("How do linear and angular impulse govern the response "
              "of an extended body struck at an off-center point?"),
    "expected_ids": ["59f331a0-ad48-5bc5-aa38-73a57dcc119d"],
    "limit": 10,
    "max_mismatch": 0,
}]


def validate_model_name(name: str) -> str:
    name = (name or "").strip()
    if not SAFE_MODEL_RE.match(name) or name in {".", ".."} or ".." in name:
        raise ValueError(
            "Model name must start with a letter or digit and contain only "
            "letters, digits, '.', '_' or '-' (max 128 chars).")
    return name


def human_size(num: int | float | None) -> str:
    if num is None:
        return "-"
    value = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return "-"


def resolve_model_path(text: str) -> Path | None:
    text = (text or "").strip()
    if not text:
        return None
    selected = Path(text).expanduser()
    if selected.is_dir():
        for pattern in ("*.gguf", "*.safetensors", "*.bin"):
            found = sorted(selected.glob(pattern))
            if found:
                return found[0]
        return None
    return selected if selected.is_file() else None


def parse_progress_line(line: str):
    """Return ('progress', done, total) | ('error', msg) | ('tick',) | None."""
    stripped = line.strip()
    if stripped.startswith("{"):
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            return None
        if isinstance(event, dict):
            kind = event.get("event")
            if kind == "progress":
                try:
                    return ("progress", int(event.get("done", 0)),
                            int(event.get("total", 0)))
                except (TypeError, ValueError):
                    return None
            if kind == "error":
                return ("error", str(event.get("message", "")))
        return None
    if stripped.startswith("generated vector "):
        return ("tick",)
    return None


def extract_results(result: dict) -> list[dict]:
    rows = []
    for rank, row in enumerate(result.get("results", []) or [], 1):
        if not isinstance(row, dict):
            continue
        snippet = ""
        for key in ("snippet", "text", "content", "chunk_text"):
            if row.get(key):
                snippet = str(row[key])
                break
        raw_score = row.get("score")
        if raw_score is None:
            raw_score = row.get("similarity")
        try:
            score = float(raw_score) if raw_score is not None else None
            if score is not None and not math.isfinite(score):
                score = None
        except (TypeError, ValueError):
            score = None
        rows.append({
            "rank": rank,
            "score": score,
            "record_id": str(row.get("record_id") or ""),
            "snippet": " ".join(snippet.split()),
        })
    return rows


def filter_results_min_score(rows: list[dict], min_score: float) -> list[dict]:
    if min_score <= 0:
        return rows
    return [row for row in rows
            if row.get("score") is not None and row["score"] >= min_score]


def python_executable() -> str:
    for candidate in (ROOT / "rama-platform" / ".venv" / "bin" / "python",
                      ROOT / "rama-platform" / ".venv" / "Scripts" / "python.exe"):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


class VectorStoreService:
    """Filesystem logic for knowledge exports and vector stores."""

    def __init__(self, data_root: str | Path):
        self.data_root = Path(data_root).expanduser()

    @property
    def vector_root(self) -> Path:
        return self.data_root / "vector_store"

    @property
    def knowledge_root(self) -> Path:
        return self.data_root / "knowledge_store"

    @staticmethod
    def _read_json(path: Path):
        return json.loads(path.read_text(encoding="utf-8"))

    def knowledge_folders(self) -> list[str]:
        base = self.data_root
        if not base.is_dir():
            return []
        candidates = [base / "knowledge_store"]
        try:
            candidates.extend(sorted(f for f in base.iterdir() if f.is_dir()))
        except OSError:
            pass
        found: list[str] = []
        for folder in candidates:
            if (folder / "chunks.jsonl").is_file():
                value = str(folder)
                if value not in found:
                    found.append(value)
        return found

    @staticmethod
    def folder_size(path: Path) -> int:
        total = 0
        for item in path.rglob("*"):
            try:
                if item.is_file():
                    total += item.stat().st_size
            except OSError:
                continue
        return total

    def list_stores(self, with_size: bool = True) -> list[dict]:
        stores = []
        if not self.vector_root.is_dir():
            return stores
        for folder in sorted(self.vector_root.iterdir()):
            if not folder.is_dir():
                continue
            manifest = folder / "manifest.json"
            if not manifest.is_file():
                continue
            entry = {"model": folder.name, "status": "invalid", "count": None,
                     "dimensions": None, "created": "", "size": None}
            try:
                value = self._read_json(manifest)
                entry.update(
                    status=value.get("status", "unknown"),
                    count=value.get("count"),
                    dimensions=value.get("dimensions"))
                created = value.get("created_at") or value.get("created")
                if not created:
                    created = datetime.fromtimestamp(
                        manifest.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
                entry["created"] = str(created)[:19]
            except (OSError, json.JSONDecodeError, AttributeError):
                pass
            if with_size:
                entry["size"] = self.folder_size(folder)
            stores.append(entry)
        return stores

    def active_model(self) -> str | None:
        active_file = self.vector_root / "active.json"
        if not active_file.is_file():
            return None
        try:
            return self._read_json(active_file).get("model")
        except (OSError, json.JSONDecodeError, AttributeError):
            return None

    def load_status(self) -> dict:
        folders = self.knowledge_folders()
        return {
            "knowledge_folders": folders,
            "models": self.list_stores(),
            "active_model": self.active_model(),
        }

    def read_ids(self, model: str) -> list[str]:
        validate_model_name(model)
        ids = self._read_json(self.vector_root / model / "ids.json")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ValueError(f"Vector store {model} has an invalid IDs file")
        return ids

    def chunk_ids(self, knowledge_root: Path | None = None) -> set[str]:
        chunks = (knowledge_root or self.knowledge_root) / "chunks.jsonl"
        ids: set[str] = set()
        with chunks.open("r", encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    chunk_id = str(json.loads(line).get("chunk_id") or "")
                    if chunk_id:
                        ids.add(chunk_id)
        return ids

    def missing_vector_ids(self, model: str, vector_ids: list[str] | None = None,
                           chunk_ids: set[str] | None = None,
                           knowledge_root: Path | None = None) -> list[str]:
        if vector_ids is None:
            vector_ids = self.read_ids(model)
        if chunk_ids is None:
            chunk_ids = self.chunk_ids(knowledge_root)
        return [i for i in vector_ids if i not in chunk_ids]

    def stale_counts(self, knowledge_root: Path | None = None) -> dict[str, int | None]:
        try:
            chunk_ids = self.chunk_ids(knowledge_root)
        except (OSError, json.JSONDecodeError):
            return {}
        result: dict[str, int | None] = {}
        for store in self.list_stores(with_size=False):
            try:
                result[store["model"]] = len(
                    self.missing_vector_ids(store["model"], chunk_ids=chunk_ids))
            except (OSError, ValueError, json.JSONDecodeError):
                result[store["model"]] = None
        return result

    def deactivate_local(self) -> bool:
        path = self.vector_root / "active.json"
        if path.is_file():
            path.unlink()
            return True
        return False

    def delete_store(self, model: str, session_id: str = "default") -> str:
        validate_model_name(model)
        if model == self.active_model():
            raise ValueError("Deactivate this store before deleting it.")
        target = self.vector_root / model
        if not target.is_dir():
            raise ValueError(f"Store {model} does not exist.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", session_id):
            raise ValueError("Invalid deletion session identifier.")
        trash_root = self.vector_root / ".trash" / session_id
        trash_root.mkdir(parents=True, exist_ok=True)
        entry = f"{time.time_ns()}-{model}"
        shutil.move(str(target), str(trash_root / entry))
        return entry

    def restore_deleted_store(self, model: str, session_id: str, entry: str) -> None:
        validate_model_name(model)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", session_id):
            raise ValueError("Invalid deletion session identifier.")
        if not re.fullmatch(rf"[0-9]+-{re.escape(model)}", entry):
            raise ValueError("Invalid deleted-store entry.")
        source = self.vector_root / ".trash" / session_id / entry
        target = self.vector_root / model
        if not source.is_dir():
            raise ValueError(f"Deleted store {model} is no longer available to restore.")
        if target.exists():
            raise ValueError(f"Store {model} already exists.")
        shutil.move(str(source), str(target))

    def cleanup_trash(self, session_id: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", session_id):
            raise ValueError("Invalid deletion session identifier.")
        shutil.rmtree(self.vector_root / ".trash" / session_id, ignore_errors=True)

    def activate_local(self, model: str) -> None:
        validate_model_name(model)
        manifest_path = self.vector_root / model / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"No manifest exists for {model}.")
        manifest = self._read_json(manifest_path)
        if manifest.get("status") != "complete":
            raise ValueError(f"{model} is not complete: {manifest.get('status', 'unknown')}")
        ids = self.read_ids(model)
        if int(manifest.get("count") or 0) != len(ids):
            raise ValueError(f"{model} manifest count does not match its IDs file.")
        if not (manifest_path.parent / "vectors.npy").is_file():
            raise ValueError(f"{model} is missing vectors.npy.")
        missing = self.missing_vector_ids(model)
        if missing:
            raise ValueError(f"{model} references {len(missing)} chunk(s) no longer present.")
        self.vector_root.mkdir(parents=True, exist_ok=True)
        temporary = self.vector_root / f".active-{time.time_ns()}.tmp"
        temporary.write_text(json.dumps({"model": model}) + "\n", encoding="utf-8")
        temporary.replace(self.vector_root / "active.json")

    def duplicate_store(self, source: str, destination: str) -> None:
        validate_model_name(source)
        validate_model_name(destination)
        src, dst = self.vector_root / source, self.vector_root / destination
        if not src.is_dir():
            raise ValueError(f"Store {source} does not exist.")
        if dst.exists():
            raise ValueError(f"Store {destination} already exists.")
        shutil.copytree(src, dst)
        manifest = dst / "manifest.json"
        try:
            value = self._read_json(manifest)
            if isinstance(value, dict) and "model" in value:
                value["model"] = destination
                manifest.write_text(json.dumps(value, indent=2), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass

    def compare_stores(self, a: str, b: str) -> dict:
        ids_a, ids_b = set(self.read_ids(a)), set(self.read_ids(b))
        stores = {s["model"]: s for s in self.list_stores(with_size=False)}
        union = ids_a | ids_b
        return {
            "a": a, "b": b,
            "count_a": len(ids_a), "count_b": len(ids_b),
            "shared": len(ids_a & ids_b),
            "only_a": len(ids_a - ids_b), "only_b": len(ids_b - ids_a),
            "jaccard": (len(ids_a & ids_b) / len(union)) if union else 1.0,
            "dims_a": stores.get(a, {}).get("dimensions"),
            "dims_b": stores.get(b, {}).get("dimensions"),
        }


# --------------------------------------------------------------------------
# Self-tests (`python3 vector-me --self-test`)
# --------------------------------------------------------------------------
class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "knowledge_store").mkdir()
        (self.root / "knowledge_store" / "chunks.jsonl").write_text(
            '{"chunk_id": "a"}\n{"chunk_id": "b"}\n\n', encoding="utf-8")
        store = self.root / "vector_store" / "m1"
        store.mkdir(parents=True)
        (store / "manifest.json").write_text(
            json.dumps({"status": "complete", "count": 2, "dimensions": 4}))
        (store / "ids.json").write_text(json.dumps(["a", "b"]))
        (self.root / "vector_store" / "active.json").write_text(
            json.dumps({"model": "m1"}))
        self.svc = VectorStoreService(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_validate_model_name(self):
        self.assertEqual(validate_model_name("nomic-embed_v1.5"), "nomic-embed_v1.5")
        for bad in ("", "../x", "a/b", "a b", ".hidden", "a..b", "x" * 200):
            with self.assertRaises(ValueError):
                validate_model_name(bad)

    def test_load_status(self):
        status = self.svc.load_status()
        self.assertEqual(status["active_model"], "m1")
        self.assertEqual(status["models"][0]["status"], "complete")
        self.assertEqual(len(status["knowledge_folders"]), 1)

    def test_load_status_missing_root(self):
        status = VectorStoreService(self.root / "nope").load_status()
        self.assertEqual(status["models"], [])
        self.assertIsNone(status["active_model"])

    def test_missing_vector_ids(self):
        self.assertEqual(self.svc.missing_vector_ids("m1"), [])
        (self.root / "knowledge_store" / "chunks.jsonl").write_text(
            '{"chunk_id": "a"}\n', encoding="utf-8")
        self.assertEqual(self.svc.missing_vector_ids("m1"), ["b"])
        self.assertEqual(self.svc.stale_counts(), {"m1": 1})

    def test_delete_active_refused_and_duplicate(self):
        with self.assertRaises(ValueError):
            self.svc.delete_store("m1")
        self.svc.duplicate_store("m1", "m2")
        entry = self.svc.delete_store("m2", "test-session")
        self.assertFalse((self.root / "vector_store" / "m2").exists())
        self.svc.restore_deleted_store("m2", "test-session", entry)
        self.assertTrue((self.root / "vector_store" / "m2").is_dir())
        self.svc.cleanup_trash("test-session")

    def test_compare(self):
        self.svc.duplicate_store("m1", "m2")
        report = self.svc.compare_stores("m1", "m2")
        self.assertEqual(report["shared"], 2)
        self.assertEqual(report["jaccard"], 1.0)

    def test_resolve_model_path(self):
        self.assertIsNone(resolve_model_path(""))
        self.assertIsNone(resolve_model_path("   "))
        gguf = self.root / "x.gguf"
        gguf.write_bytes(b"0")
        self.assertEqual(resolve_model_path(str(self.root)), gguf)
        self.assertEqual(resolve_model_path(str(gguf)), gguf)

    def test_parse_progress(self):
        self.assertEqual(parse_progress_line(
            '{"event":"progress","done":3,"total":9}'), ("progress", 3, 9))
        self.assertEqual(parse_progress_line("generated vector 5"), ("tick",))
        self.assertEqual(parse_progress_line(
            '{"event":"error","message":"boom"}'), ("error", "boom"))
        self.assertIsNone(parse_progress_line("hello"))

    def test_extract_results_and_min_score_handle_missing_scores(self):
        rows = extract_results({"results": [
            {"record_id": "with-score", "score": 0.8, "text": "x" * 300},
            {"record_id": "without-score", "text": "no score"},
            {"record_id": "similarity", "score": None, "similarity": 0.9},
        ]})
        self.assertEqual(len(rows[0]["snippet"]), 300)
        self.assertEqual(rows[2]["score"], 0.9)
        filtered = filter_results_min_score(rows, 0.5)
        self.assertEqual([row["record_id"] for row in filtered],
                         ["with-score", "similarity"])


def run_self_tests() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ServiceTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1
