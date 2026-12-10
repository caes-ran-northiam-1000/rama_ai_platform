"""Project services shared by the Rama Fine Tuner interface and workers."""
from __future__ import annotations

import hashlib
import json
import platform
import sqlite3
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib import metadata
from importlib.util import find_spec
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GROUND_PROJECT_VERSION = "rama.finetuner.ground_project.v1"
TRAINER_VERSION = "rama.lora.trainer.v5"


def project_path(value: str | Path, root: Path = PROJECT_ROOT) -> Path:
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def load_profile(config_file: str | Path) -> dict:
    path = project_path(config_file)
    if not path.is_file():
        raise FileNotFoundError(f"Rama profile does not exist: {path}")
    profile = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(profile, dict):
        raise ValueError("Rama profile must contain a JSON object.")
    return profile


def package_version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return "not installed"


def detect_hardware() -> dict:
    info = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cpu_count": __import__("os").cpu_count() or 1,
        "memory_total_bytes": None,
        "memory_available_bytes": None,
        "memory_source": "unavailable",
        "mps_available": False,
        "cuda_available": False,
        "mlx_available": find_spec("mlx") is not None and find_spec("mlx_lm") is not None,
    }
    try:
        import psutil
        memory = psutil.virtual_memory()
        info["memory_total_bytes"] = int(memory.total)
        info["memory_available_bytes"] = int(memory.available)
        info["memory_source"] = "psutil"
    except ImportError:
        if platform.system() == "Darwin":
            try:
                raw = subprocess.check_output(
                    ["sysctl", "-n", "hw.memsize"], text=True, timeout=2,
                ).strip()
                info["memory_total_bytes"] = int(raw)
                info["memory_source"] = "sysctl"
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
    if find_spec("torch") is not None:
        try:
            import torch
            info["mps_available"] = bool(torch.backends.mps.is_available())
            info["cuda_available"] = bool(torch.cuda.is_available())
        except (ImportError, AttributeError, RuntimeError):
            pass
    info["transformers_version"] = package_version("transformers")
    info["peft_version"] = package_version("peft")
    info["torch_version"] = package_version("torch")
    info["mlx_lm_version"] = package_version("mlx-lm")
    return info


def inspect_model(model_path: str | Path) -> dict:
    path = project_path(model_path)
    config_path = path / "config.json"
    info = {"path": str(path), "available": config_path.is_file(), "model_type": "unknown",
            "architecture": "unknown", "context_length": None}
    if not config_path.is_file():
        return info
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        info.update({"available": False, "error": str(exc)})
        return info
    info.update({
        "model_type": str(config.get("model_type", "unknown")),
        "architecture": ", ".join(config.get("architectures", [])) or str(config.get("model_type", "unknown")),
        "context_length": config.get("max_position_embeddings"),
        "hidden_size": config.get("hidden_size"),
        "num_hidden_layers": config.get("num_hidden_layers"),
    })
    # Index files are NOT weights — a lone index with missing shards must not
    # mark the model ready. Verify every shard the index references exists.
    weight_files = sorted(
        str(item.relative_to(path))
        for item in path.rglob("*")
        if item.is_file()
        and not item.is_symlink()
        and item.suffix in {".safetensors", ".bin", ".pt", ".pth"}
        and "index" not in item.name
    )
    index_files = sorted(
        str(item.relative_to(path))
        for item in path.rglob("*")
        if item.is_file()
        and item.name in {"model.safetensors.index.json", "pytorch_model.bin.index.json"}
    )
    missing_shards: list[str] = []
    for index_name in index_files:
        try:
            index = json.loads((path / index_name).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            missing_shards.append(f"{index_name} (unreadable)")
            continue
        for shard in set((index.get("weight_map") or {}).values()):
            if not (path / shard).is_file():
                missing_shards.append(shard)
    info["weight_index_files"] = index_files
    info["missing_shards"] = sorted(set(missing_shards))
    info["weight_files"] = weight_files
    info["weights_ready"] = bool(weight_files) and not missing_shards
    if missing_shards:
        info["weights_error"] = f"Missing weight shards: {', '.join(sorted(set(missing_shards))[:5])}"
    info["available"] = bool(info.get("weights_ready"))
    tokenizer_config_path = path / "tokenizer_config.json"
    info["tokenizer_config_available"] = tokenizer_config_path.is_file()
    info["chat_template_available"] = False
    if tokenizer_config_path.is_file():
        try:
            tokenizer_config = json.loads(tokenizer_config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            info["tokenizer_error"] = str(exc)
        else:
            info["chat_template_available"] = bool(tokenizer_config.get("chat_template"))
    info["supported_family"] = _model_family(info["model_type"], info["architecture"])
    return info


def _model_family(model_type: str, architecture: str) -> str:
    value = f"{model_type} {architecture}".casefold()
    for family, markers in (
        ("gemma", ("gemma",)),
        ("qwen", ("qwen",)),
        ("deepseek", ("deepseek",)),
        ("llama", ("llama",)),
        ("mistral", ("mistral",)),
        ("gpt_neox", ("gptneox", "gpt_neox")),
        ("gpt2", ("gpt2", "gpt-2")),
    ):
        if any(marker in value for marker in markers):
            return family
    return "auto"


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_model_manifest(
    model_path: str | Path,
    *,
    model_id: str,
    revision: str | None = None,
) -> dict:
    path = project_path(model_path)
    inspection = inspect_model(path)
    if not inspection.get("available"):
        raise ValueError(f"Model weights/configuration are incomplete: {path}")
    files = []
    for item in sorted(path.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        files.append({
            "path": str(item.relative_to(path)),
            "size_bytes": item.stat().st_size,
            "sha256": _hash_file(item),
        })
    if not files:
        raise ValueError(f"No regular model/tokenizer files were found in {path}.")
    return {
        "schema_version": "rama.finetuner.model_manifest.v1",
        "model_id": model_id,
        "revision": revision or None,
        "source": "huggingface_hub" if model_id else "local",
        "local_path": str(path),
        "model_type": inspection["model_type"],
        "architecture": inspection["architecture"],
        "family": inspection["supported_family"],
        "context_length": inspection["context_length"],
        "files": files,
    }


def save_ground_project(
    project_dir: str | Path,
    *,
    model_path: str | Path,
    model_id: str,
    model_revision: str | None,
    dataset_dir: str | Path,
    data_schema: str,
    training_config: dict,
    output_dir: str | Path,
) -> dict:
    destination = project_path(project_dir)
    if destination.exists():
        raise FileExistsError(f"Ground project directory already exists: {destination}")
    model_path = project_path(model_path)
    dataset_dir = project_path(dataset_dir)
    if data_schema not in {"schema0", "v2"}:
        raise ValueError(f"Unsupported dataset schema: {data_schema!r}")
    if not dataset_dir.is_dir():
        raise FileNotFoundError(f"Dataset export folder does not exist: {dataset_dir}")

    model_manifest = build_model_manifest(
        model_path, model_id=model_id, revision=model_revision,
    )
    inspection = inspect_dataset_folder(
        dataset_dir,
        data_schema=data_schema,
    )
    if not inspection["ready"]:
        raise ValueError("Dataset is not ready for training; inspect its split errors first.")
    dataset_manifest = {
        "schema_version": "rama.finetuner.dataset_manifest.v1",
        "schema": data_schema,
        "directory": str(dataset_dir),
        "splits": {
            name: {
                "path": split["path"],
                "records": split["records"],
                "sha256": _hash_file(Path(split["path"])),
            }
            for name, split in inspection["splits"].items()
            if split["records"]
        },
        "experiment_scope": "local_experiment",
    }
    source_manifest = dataset_dir / "manifest.json"
    if source_manifest.is_file():
        dataset_manifest["preparation_manifest_sha256"] = _hash_file(source_manifest)

    project = {
        "schema_version": GROUND_PROJECT_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": model_manifest,
        "dataset": dataset_manifest,
        "training": dict(training_config),
        "output_dir": str(project_path(output_dir)),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "packages": {
                name: package_version(name)
                for name in ("torch", "transformers", "peft", "accelerate", "bitsandbytes")
            },
        },
    }
    destination.mkdir(parents=True, exist_ok=False)
    try:
        (destination / "model_manifest.json").write_text(
            json.dumps(model_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (destination / "dataset_manifest.json").write_text(
            json.dumps(dataset_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (destination / "project.json").write_text(
            json.dumps(project, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    except Exception:
        for child in destination.iterdir():
            child.unlink()
        destination.rmdir()
        raise
    return project


def load_ground_project(project_dir: str | Path, *, verify_hashes: bool = True) -> dict:
    root = project_path(project_dir)
    project_file = root / "project.json"
    if not project_file.is_file():
        raise FileNotFoundError(f"Ground project file is missing: {project_file}")
    try:
        project = json.loads(project_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read Ground project {project_file}: {exc}") from exc
    if not isinstance(project, dict) or project.get("schema_version") != GROUND_PROJECT_VERSION:
        raise ValueError(f"Unsupported or malformed Ground project: {project_file}")
    if verify_hashes:
        model = project.get("model")
        dataset = project.get("dataset")
        if not isinstance(model, dict) or not isinstance(dataset, dict):
            raise ValueError("Ground project is missing model or dataset manifests.")
        model_root = Path(model.get("local_path", ""))
        for item in model.get("files", []):
            relative = Path(item["path"])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("Ground model manifest contains an unsafe file path.")
            path = model_root / relative
            if (
                not path.is_file()
                or path.stat().st_size != item.get("size_bytes")
                or _hash_file(path) != item.get("sha256")
            ):
                raise ValueError(f"Model file no longer matches the saved manifest: {path}")
        for split in dataset.get("splits", {}).values():
            path = Path(split["path"])
            if not path.is_file() or _hash_file(path) != split.get("sha256"):
                raise ValueError(f"Dataset split no longer matches the saved manifest: {path}")
    return project


def inspect_split(
    path: str | Path,
    expected_split: str,
    *,
    data_schema: str = "v2",
) -> dict:
    resolved = project_path(path)
    if data_schema == "v2":
        from rama_slm.data.sft_schema import validate_sft_jsonl

        result = validate_sft_jsonl(
            resolved, expected_split=expected_split, training_ready=True,
        )
        return {"path": str(resolved), **result}
    if data_schema == "schema0":
        from rama_slm.data.schema0_training import validate_training_jsonl

        report = validate_training_jsonl(resolved)
        errors = [
            f"line {item['line']}: {', '.join(item['errors'])}"
            for item in report["errors"][:20]
        ]
        return {
            "path": str(resolved),
            "valid": report["valid"],
            "records": report["records"],
            "counts": {},
            "errors": errors,
        }
    raise ValueError(f"Unsupported dataset schema: {data_schema!r}")


def inspect_dataset_folder(
    folder: str | Path,
    *,
    data_schema: str = "schema0",
) -> dict:
    if not str(folder).strip():
        return {
            "folder": "",
            "ready": False,
            "manifest": None,
            "splits": {
                name: {
                    "path": "",
                    "valid": False,
                    "records": 0,
                    "counts": {},
                    "errors": ["Choose a dataset export folder."],
                }
                for name in ("train", "validation", "test")
            },
        }
    root = project_path(folder)
    if data_schema == "v2":
        filenames = {"train": "train.jsonl", "validation": "valid.jsonl", "test": "test.jsonl"}
    elif data_schema == "schema0":
        filenames = {
            "train": "train.jsonl",
            "validation": "validation.jsonl",
            "test": "test.jsonl",
        }
    else:
        raise ValueError(f"Unsupported dataset schema: {data_schema!r}")

    splits = {}
    for name, filename in filenames.items():
        path = root / filename
        if path.is_file() and (name != "test" or path.stat().st_size):
            splits[name] = inspect_split(
                path,
                name,
                data_schema=data_schema,
            )
        else:
            splits[name] = {"path": str(path), "valid": name == "test", "records": 0,
                            "counts": {}, "errors": [] if name == "test" else [f"Missing {path.name}."]}
    ready = all(splits[name]["valid"] and splits[name]["records"] > 0 for name in ("train", "validation"))
    return {
        "folder": str(root),
        "ready": ready,
        "manifest": None,
        "splits": splits,
    }


def preview_records(path: str | Path, limit: int = 5, *, data_schema: str = "schema0") -> list[dict]:
    rows = []
    with project_path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if data_schema == "schema0":
                messages = record.get("messages", [])
                if not isinstance(messages, list):
                    messages = []
                last_user = next(
                    (
                        message.get("content", "")
                        for message in reversed(messages)
                        if isinstance(message, dict) and message.get("role") == "user"
                    ),
                    "",
                )
                assistant_outputs = [
                    message.get("content", "")
                    for message in messages
                    if isinstance(message, dict) and message.get("role") == "assistant"
                ]
                rows.append({
                    "record_id": str(record.get("record_id") or "—"),
                    "record_type": "chat SFT",
                    "input": str(last_user),
                    "output": "\n\n".join(str(value) for value in assistant_outputs),
                    "messages": [
                        {"role": str(m.get("role", "")), "content": str(m.get("content", ""))}
                        for m in messages if isinstance(m, dict)
                    ],
                    "turns": sum(1 for m in messages if isinstance(m, dict) and m.get("role") == "user"),
                })
            else:
                rows.append({
                    "record_id": str(record.get("record_id") or "—"),
                    "record_type": "",
                    "input": str(record.get("input") or ""),
                    "output": str(record.get("output") or ""),
                })
            if len(rows) >= limit:
                break
    return rows


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with project_path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_training_metadata(
    *,
    base_model: str | Path,
    base_model_id: str,
    train_data: str | Path,
    validation_data: str | Path,
    test_data: str | Path | None,
    data_schema: str,
    settings: dict,
) -> dict:
    try:
        from . import __version__ as app_version
    except ImportError:  # single-file/inlined builds have no package context
        app_version = globals().get("__version__", "unknown")

    model_path = project_path(base_model)
    train_path = project_path(train_data)
    validation_path = project_path(validation_data)
    test_path = project_path(test_data) if test_data else None
    config_file = model_path / "config.json"
    trainer_file = PROJECT_ROOT / "scripts" / "finetune_rama.py"
    return {
        "app_version": app_version,
        "trainer_version": TRAINER_VERSION,
        "trainer_code_sha256": sha256_file(trainer_file),
        "base_model": str(model_path),
        "base_model_id": base_model_id,
        "base_model_config_sha256": sha256_file(config_file) if config_file.is_file() else None,
        "data_schema": data_schema,
        "train_data": str(train_path),
        "train_data_sha256": sha256_file(train_path),
        "validation_data": str(validation_path),
        "validation_data_sha256": sha256_file(validation_path),
        "test_data": str(test_path) if test_path else None,
        "test_data_sha256": sha256_file(test_path) if test_path and test_path.is_file() else None,
        "settings": dict(settings),
        "runtime_versions": {
            "python": platform.python_version(),
            "torch": package_version("torch"),
            "transformers": package_version("transformers"),
            "peft": package_version("peft"),
        },
    }


def validate_resume_checkpoint(
    checkpoint: str | Path,
    output_dir: str | Path,
    expected_metadata: dict,
) -> tuple[Path, list[str]]:
    checkpoint_path = project_path(checkpoint)
    output_path = project_path(output_dir)
    errors = []
    checkpoint_step = checkpoint_path.name.removeprefix("checkpoint-")
    if (
        checkpoint_path.parent != output_path
        or not checkpoint_step.isdigit()
        or int(checkpoint_step) < 1
    ):
        errors.append("Choose a checkpoint-* folder directly inside the selected adapter output folder.")
    if not checkpoint_path.is_dir():
        errors.append(f"Checkpoint folder does not exist: {checkpoint_path}")
    else:
        if (output_path / "finetune_report.json").exists():
            errors.append("This output folder already has a completed training report; resume is only for unfinished runs.")
        for alternatives, description in (
            (("trainer_state.json",), "trainer state"),
            (("optimizer.pt", "optimizer.safetensors"), "optimizer state"),
            (("scheduler.pt",), "learning-rate scheduler state"),
            (("rng_state.pth",), "random-number-generator state"),
            (("adapter_model.safetensors", "adapter_model.bin"), "LoRA adapter weights"),
            (("adapter_config.json",), "LoRA adapter configuration"),
        ):
            if not any((checkpoint_path / name).is_file() for name in alternatives):
                errors.append(f"Checkpoint is missing its {description}.")
        state_file = checkpoint_path / "trainer_state.json"
        if state_file.is_file():
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"Could not read checkpoint trainer state: {exc}")
            else:
                if not isinstance(state, dict) or not isinstance(state.get("global_step"), int) or state["global_step"] < 1:
                    errors.append("Checkpoint trainer state has no completed training step.")
    config_file = output_path / "run_config.json"
    if not config_file.is_file():
        errors.append(f"Run metadata is missing: {config_file}")
    else:
        try:
            saved_metadata = json.loads(config_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Could not read run metadata: {exc}")
        else:
            if not isinstance(saved_metadata, dict):
                errors.append("Saved run metadata must contain a JSON object.")
            else:
                changed = [
                    key for key, value in expected_metadata.items()
                    if saved_metadata.get(key) != value
                ]
                if changed:
                    errors.append(
                        "Resume settings do not match the saved run for: " + ", ".join(changed)
                    )
    return checkpoint_path, errors


def new_run_id(prefix: str = "rama_lora") -> str:
    return f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"


def new_dataset_id(source: str | Path) -> str:
    stem = "".join(char.lower() if char.isalnum() else "_" for char in Path(source).stem).strip("_")
    stem = "_".join(filter(None, stem.split("_")))[:32] or "ramai01"
    return f"{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


class ExperimentRegistry:
    """Small local SQLite registry; model and dataset files remain in their own folders."""

    def __init__(self, database: str | Path | None = None):
        self.path = project_path(database or "experiments/rama_finetuner/registry.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    base_model TEXT NOT NULL,
                    train_data TEXT NOT NULL,
                    validation_data TEXT NOT NULL,
                    test_data TEXT,
                    output_dir TEXT NOT NULL,
                    device TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    train_sha256 TEXT,
                    validation_sha256 TEXT,
                    log_path TEXT NOT NULL,
                    report_path TEXT NOT NULL,
                    exit_code INTEGER,
                    error TEXT
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS evaluations (
                    evaluation_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    report_path TEXT NOT NULL,
                    log_path TEXT NOT NULL,
                    exit_code INTEGER,
                    error TEXT,
                    FOREIGN KEY(run_id) REFERENCES runs(run_id)
                )
            """)
            run_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(runs)")
            }
            for name in ("test_sha256", "trainer_version"):
                if name not in run_columns:
                    connection.execute(f"ALTER TABLE runs ADD COLUMN {name} TEXT")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS ground_experiments (
                    experiment_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    project_dir TEXT NOT NULL UNIQUE,
                    model_id TEXT NOT NULL,
                    dataset_id TEXT NOT NULL,
                    data_schema TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL
                )
            """)

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=10000")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def create_run(self, run: dict) -> None:
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO runs (run_id,status,started_at,base_model,train_data,validation_data,test_data,
                  output_dir,device,config_json,train_sha256,validation_sha256,test_sha256,trainer_version,
                  log_path,report_path)
                VALUES (:run_id,:status,:started_at,:base_model,:train_data,:validation_data,:test_data,
                  :output_dir,:device,:config_json,:train_sha256,:validation_sha256,:test_sha256,:trainer_version,
                  :log_path,:report_path)
            """, run)

    def finish_run(self, run_id: str, status: str, exit_code: int, error: str | None = None) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET status=?, finished_at=?, exit_code=?, error=? WHERE run_id=?",
                (status, datetime.now(timezone.utc).isoformat(), exit_code, error, run_id),
            )

    def recover_interrupted(self) -> dict:
        """Mark runs/evaluations stuck in 'running' as 'interrupted' — called
        at startup since a live QProcess cannot survive an app restart."""
        stamp = datetime.now(timezone.utc).isoformat()
        counts = {}
        with self._connect() as connection:
            for table, id_col in (("runs", "run_id"), ("evaluations", "evaluation_id")):
                cur = connection.execute(
                    f"UPDATE {table} SET status='interrupted', finished_at=?, "
                    f"error='Process lost on application restart.' "
                    f"WHERE status='running'", (stamp,))
                counts[table] = cur.rowcount
        return counts

    def list_runs(self, limit: int = 100) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_evaluation(self, evaluation: dict) -> None:
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO evaluations (evaluation_id,run_id,status,started_at,report_path,log_path)
                VALUES (:evaluation_id,:run_id,:status,:started_at,:report_path,:log_path)
            """, evaluation)

    def finish_evaluation(self, evaluation_id: str, status: str, exit_code: int,
                          error: str | None = None) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE evaluations SET status=?, finished_at=?, exit_code=?, error=? WHERE evaluation_id=?",
                (status, datetime.now(timezone.utc).isoformat(), exit_code, error, evaluation_id),
            )

    def register_ground_experiment(self, experiment: dict) -> None:
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO ground_experiments (
                    experiment_id,status,created_at,project_dir,model_id,dataset_id,
                    data_schema,manifest_sha256
                ) VALUES (
                    :experiment_id,:status,:created_at,:project_dir,:model_id,:dataset_id,
                    :data_schema,:manifest_sha256
                )
            """, experiment)

    def list_ground_experiments(self, limit: int = 100) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM ground_experiments ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_ground_experiment(self, experiment_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM ground_experiments WHERE experiment_id=?",
                (experiment_id,),
            ).fetchone()
        return dict(row) if row is not None else None
