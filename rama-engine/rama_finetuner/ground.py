"""Ground experiment orchestration independent of the desktop interface."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from . import __version__
from .core import (
    PROJECT_ROOT,
    build_model_manifest,
    detect_hardware,
    inspect_dataset_folder,
    inspect_model,
    package_version,
    project_path,
    sha256_file,
)

GROUND_EXPERIMENT_VERSION = "rama.finetuner.ground_experiment.v1"
TRAINER_ENTRY_POINT = PROJECT_ROOT / "scripts" / "finetune_rama.py"


@dataclass(frozen=True)
class TrainingCapability:
    capability_id: str
    model_family: str
    model_types: tuple[str, ...]
    architectures: tuple[str, ...]
    training_methods: tuple[str, ...]
    precision_modes: tuple[str, ...]
    tokenizer_requirements: tuple[str, ...]
    quantization_modes: tuple[str, ...]
    hardware: tuple[str, ...]
    max_sequence_length: int | None
    training_entry_point: str
    resume_supported: bool
    dependencies: tuple[str, ...]


CAPABILITY_REGISTRY: dict[str, TrainingCapability] = {
    "transformers_lora_causal": TrainingCapability(
        capability_id="transformers_lora_causal",
        model_family="auto",
        model_types=(),
        architectures=(),
        training_methods=("lora",),
        precision_modes=("fp32",),
        tokenizer_requirements=("tokenizer_config.json", "chat_template"),
        quantization_modes=("none",),
        hardware=("cpu", "mps"),
        max_sequence_length=None,
        training_entry_point=str(TRAINER_ENTRY_POINT),
        resume_supported=False,
        dependencies=("torch", "transformers", "peft"),
    ),
}

PLANNED_MODEL_FAMILIES = ()
_PROJECT_DIRECTORIES = (
    "model",
    "dataset",
    "splits",
    "config",
    "checkpoints",
    "logs",
    "metrics",
    "evaluation",
    "reports",
)


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def _check(name: str, status: str, detail: str, resolution: str | None = None) -> dict:
    return {
        "name": name,
        "status": status,
        "detail": detail,
        "suggested_resolution": resolution,
    }


_CAUSAL_ARCH_SUFFIX = "forcausallm"
_KNOWN_CAUSAL_TYPES = {
    "llama", "mistral", "mixtral", "gemma", "gemma2", "gemma3", "qwen2",
    "qwen3", "qwen2_moe", "phi", "phi3", "phi4", "stablelm", "falcon",
    "internlm", "internlm2", "yi", "baichuan", "deepseek", "gpt2",
    "gpt_neox", "gptj", "gpt_neo", "opt", "bloom", "mpt", "starcoder",
    "codellama", "aya", "command_r", "olmo", "smollm", "granite",
    "exaone", "janus", "minicpm", "telechat", "skywork", "openchat",
}


def _is_verified_causal(model: dict, architecture_names: set[str]) -> bool:
    """A wildcard capability may only match architectures we can positively
    identify as causal LMs — never arbitrary/unknown model types."""
    if any(name.endswith(_CAUSAL_ARCH_SUFFIX) for name in architecture_names):
        return True
    model_type = str(model.get("model_type", "")).casefold()
    if model_type in _KNOWN_CAUSAL_TYPES:
        return True
    # model_type like "qwen3_text", "gemma3_text" — family prefix + suffix
    base = model_type.split("_", 1)[0]
    return base in _KNOWN_CAUSAL_TYPES or any(
        model_type.startswith(t) for t in _KNOWN_CAUSAL_TYPES
    )


def capability_for_model(model: dict) -> TrainingCapability | None:
    model_type = str(model.get("model_type", "")).casefold()
    architecture_names = {
        value.strip().casefold()
        for value in str(model.get("architecture", "")).split(",")
    }
    for capability in CAPABILITY_REGISTRY.values():
        type_ok = (not capability.model_types
                    or model_type in {item.casefold() for item in capability.model_types})
        arch_ok = (not capability.architectures
                   or architecture_names.intersection(
                       item.casefold() for item in capability.architectures))
        if not (type_ok and arch_ok):
            continue
        # Wildcard declarations still require verified causal-LM identity —
        # verified via the backend registry (single source of truth).
        if not capability.model_types:
            try:
                from .backends import compatible_backends
                # only consult the registry when weight-status was actually
                # inspected; bare dicts (tests/callers) fall back to heuristic
                if "available" in model:
                    if not compatible_backends(model, {}):
                        continue
                elif not _is_verified_causal(model, architecture_names):
                    continue
            except Exception:
                if not _is_verified_causal(model, architecture_names):
                    continue
        return capability
    return None


class GroundOrchestrator:
    """Prepare, verify, and register immutable Ground experiments."""

    def __init__(
        self,
        registry=None,
        *,
        hardware_provider=detect_hardware,
        dependency_provider=None,
    ):
        self.registry = registry
        self.hardware_provider = hardware_provider
        self.dependency_provider = dependency_provider or (
            lambda name: find_spec(name) is not None
        )

    @staticmethod
    def inspect_model(model_path: str | Path) -> dict:
        return inspect_model(model_path)

    @staticmethod
    def inspect_dataset(dataset_dir: str | Path, data_schema: str) -> dict:
        return inspect_dataset_folder(dataset_dir, data_schema=data_schema)

    def preflight(
        self,
        *,
        model_path: str | Path,
        model_id: str,
        dataset_dir: str | Path,
        data_schema: str,
        training_config: dict,
        output_dir: str | Path,
        hardware: dict | None = None,
        dependency_availability: dict[str, bool] | None = None,
    ) -> dict:
        checks: list[dict] = []
        model_root = project_path(model_path)
        dataset_root = project_path(dataset_dir)
        output_root = project_path(output_dir)
        model = inspect_model(model_root)
        current_hardware = hardware or self.hardware_provider()

        if model.get("available"):
            checks.append(_check("model_files", "passed", f"Model weights and config found at {model_root}."))
        else:
            checks.append(_check(
                "model_files", "error", f"Model weights/configuration are incomplete: {model_root}.",
                "Select a complete local model directory; Ground will not download it.",
            ))

        capability = capability_for_model(model)
        if capability:
            checks.append(_check(
                "model_capability", "passed",
                f"{model['model_type']} / {model['architecture']} matches {capability.capability_id}.",
            ))
        else:
            checks.append(_check(
                "model_capability", "error",
                f"Model type {model.get('model_type')!r} and architecture "
                f"{model.get('architecture')!r} have no operational Ground backend.",
                "Select a causal language model supported by the Transformers LoRA backend.",
            ))

        tokenizer_present = bool(model.get("tokenizer_config_available"))
        chat_template_present = bool(model.get("chat_template_available"))
        if tokenizer_present and chat_template_present:
            checks.append(_check("tokenizer", "passed", "Tokenizer config and chat template are present."))
        else:
            missing = []
            if not tokenizer_present:
                missing.append("tokenizer_config.json")
            if not chat_template_present:
                missing.append("chat_template")
            checks.append(_check(
                "tokenizer", "error", f"Missing required tokenizer data: {', '.join(missing)}.",
                "Select a complete local model/tokenizer directory.",
            ))

        if data_schema not in {"schema0", "v2"}:
            checks.append(_check(
                "dataset_schema", "error", f"Unsupported data schema: {data_schema!r}.",
                "Choose RAMA Schema 0 or V2.",
            ))
            dataset = {"ready": False, "splits": {}, "manifest": None}
        else:
            dataset = inspect_dataset_folder(dataset_root, data_schema=data_schema)
            if dataset["ready"]:
                checks.append(_check(
                    "dataset", "passed",
                    f"{data_schema.upper()} dataset splits validated at {dataset_root}.",
                ))
            else:
                errors = [
                    error
                    for split in dataset["splits"].values()
                    for error in split.get("errors", [])
                ]
                checks.append(_check(
                    "dataset", "error",
                    "; ".join(errors[:5]) or "Training and validation splits are not ready.",
                    "Fix the dataset schema/split errors and prepare non-empty training and validation splits.",
                ))

        method = training_config.get("method", "lora")
        precision = training_config.get("precision", "fp32")
        if capability and method in capability.training_methods and precision in capability.precision_modes:
            checks.append(_check(
                "training_method", "passed", f"{method} with {precision} is supported.",
            ))
        else:
            checks.append(_check(
                "training_method", "error",
                f"Method {method!r} and precision {precision!r} are not supported by the selected backend.",
                "Use the registered Transformers LoRA backend with FP32 precision.",
            ))
        if training_config.get("quantization", "none") != "none":
            checks.append(_check(
                "quantization", "error", "The registered backend does not support quantized training.",
                "Set quantization to 'none'.",
            ))

        device = training_config.get("device", "mps")
        if capability and device in capability.hardware:
            available = device == "cpu" or (
                device == "mps" and current_hardware.get("mps_available")
            )
            if available:
                checks.append(_check("hardware", "passed", f"Training device {device!r} is available."))
            else:
                checks.append(_check(
                    "hardware", "error", f"Training device {device!r} is not available.",
                    "Choose an available CPU or Apple MPS device.",
                ))
        elif capability:
            checks.append(_check(
                "hardware", "error", f"Device {device!r} is not supported by this backend.",
                "Choose CPU or MPS.",
            ))
        else:
            checks.append(_check(
                "hardware", "warning", "Hardware compatibility cannot be assessed without a supported backend.",
            ))

        dependencies = dependency_availability or {
            name: self.dependency_provider(name)
            for name in ("torch", "transformers", "peft")
        }
        missing_dependencies = [
            name for name in (capability.dependencies if capability else ("torch", "transformers", "peft"))
            if not dependencies.get(name, False)
        ]
        if missing_dependencies:
            checks.append(_check(
                "dependencies", "error", f"Missing training dependencies: {', '.join(missing_dependencies)}.",
                "Install the Fine Tuner's training dependencies in the active environment.",
            ))
        else:
            checks.append(_check("dependencies", "passed", "Required training packages are installed."))

        config_errors = _validate_training_config(training_config)
        if config_errors:
            checks.append(_check(
                "configuration", "error", "; ".join(config_errors),
                "Correct the invalid hyperparameter values.",
            ))
        else:
            checks.append(_check("configuration", "passed", "Training parameters are valid."))
        context_length = model.get("context_length")
        requested_length = training_config.get("max_seq_length")
        if isinstance(context_length, int) and isinstance(requested_length, int):
            if requested_length <= context_length:
                checks.append(_check(
                    "sequence_length", "passed",
                    f"Configured sequence length {requested_length} is within model context {context_length}.",
                ))
            else:
                checks.append(_check(
                    "sequence_length", "error",
                    f"Configured sequence length {requested_length} exceeds model context {context_length}.",
                    "Lower max_seq_length to the model's supported context length or less.",
                ))
        else:
            checks.append(_check(
                "sequence_length", "warning",
                "Model context length is unavailable; the configured sequence length cannot be bounded from model metadata.",
            ))

        if output_root.exists():
            checks.append(_check(
                "output_directory", "error", f"Output path already exists: {output_root}.",
                "Choose a fresh output directory; Ground never overwrites checkpoints.",
            ))
        else:
            checks.append(_check(
                "output_directory", "passed", f"Output path is fresh: {output_root}.",
            ))

        weight_bytes = sum(
            (model_root / filename).stat().st_size
            for filename in model.get("weight_files", [])
            if (model_root / filename).is_file()
        )
        available_memory = current_hardware.get("memory_available_bytes")
        if isinstance(available_memory, int) and weight_bytes > available_memory:
            checks.append(_check(
                "memory_estimate", "error",
                f"Serialized model weights ({weight_bytes:,} bytes) exceed reported available memory "
                f"({available_memory:,} bytes); training needs additional memory.",
                "Free memory or select a smaller model before attempting local training.",
            ))
        elif weight_bytes:
            checks.append(_check(
                "memory_estimate", "warning",
                f"Serialized weights are {weight_bytes:,} bytes; peak training memory is higher and cannot "
                "be reliably estimated from checkpoint files alone.",
            ))
        else:
            checks.append(_check(
                "memory_estimate", "warning",
                "A reliable peak-memory estimate is unavailable for this local model/device configuration.",
            ))
        return {
            "ready": not any(item["status"] == "error" for item in checks),
            "checks": checks,
            "passed": [item for item in checks if item["status"] == "passed"],
            "warnings": [item for item in checks if item["status"] == "warning"],
            "errors": [item for item in checks if item["status"] == "error"],
            "model": model,
            "dataset": dataset,
            "capability": capability.capability_id if capability else None,
        }

    def create_experiment(
        self,
        *,
        experiment_root: str | Path,
        model_path: str | Path,
        model_id: str,
        model_revision: str | None,
        dataset_dir: str | Path,
        data_schema: str,
        training_config: dict,
        parent_checkpoint: str | Path | None = None,
    ) -> dict:
        if parent_checkpoint is not None:
            raise ValueError("This Ground backend does not support resuming from a parent checkpoint.")
        training = dict(training_config)
        training.setdefault("method", "lora")
        training.setdefault("precision", "fp32")
        training.setdefault("quantization", "none")
        experiment_id = f"ground_{uuid.uuid4().hex}"
        root = project_path(experiment_root)
        destination = root / experiment_id
        output_dir = destination / "checkpoints" / "adapter"
        result = self.preflight(
            model_path=model_path,
            model_id=model_id,
            dataset_dir=dataset_dir,
            data_schema=data_schema,
            training_config=training,
            output_dir=output_dir,
        )
        if not result["ready"]:
            reasons = "; ".join(item["detail"] for item in result["errors"])
            raise ValueError(f"Ground preflight failed: {reasons}")

        model_manifest = build_model_manifest(
            model_path, model_id=model_id, revision=model_revision,
        )
        dataset = _dataset_manifest(dataset_dir, data_schema, result["dataset"])
        capability = CAPABILITY_REGISTRY[result["capability"]]
        now = datetime.now(timezone.utc).isoformat()
        project = {
            "schema_version": GROUND_EXPERIMENT_VERSION,
            "experiment_id": experiment_id,
            "created_at": now,
            "status": "prepared",
            "model": {
                **model_manifest,
                "tokenizer_identity": {
                    "path": str(project_path(model_path)),
                    "tokenizer_config_sha256": _optional_file_hash(
                        project_path(model_path) / "tokenizer_config.json",
                    ),
                },
            },
            "dataset": dataset,
            "training": {
                **training,
                "random_seed": training["seed"],
            },
            "trainer": {
                "capability_id": capability.capability_id,
                "entry_point": capability.training_entry_point,
                "version": __version__,
                "resume_supported": capability.resume_supported,
            },
            "dependencies": {
                name: package_version(name)
                for name in ("torch", "transformers", "peft", "accelerate")
            },
            "output_dir": str(output_dir),
            "project_dir": str(destination),
            "parent_checkpoint": None,
            "preflight": {
                "passed": [item["name"] for item in result["passed"]],
                "warnings": [item["name"] for item in result["warnings"]],
            },
        }

        root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".ground-staging-", dir=root))
        try:
            for relative in _PROJECT_DIRECTORIES:
                (staging / relative).mkdir()
            _atomic_write_json(staging / "model" / "manifest.json", model_manifest)
            _atomic_write_json(staging / "dataset" / "manifest.json", dataset)
            _atomic_write_json(staging / "config" / "training.json", training)
            _atomic_write_json(staging / "project.json", project)
            _verify_experiment(project)
            _verify_project_snapshots(staging, project)
            if destination.exists():
                raise FileExistsError(f"Ground experiment already exists: {destination}")
            staging.replace(destination)
        except Exception:
            if staging.exists():
                shutil.rmtree(staging)
            raise

        if self.registry is not None:
            try:
                self.registry.register_ground_experiment({
                    "experiment_id": experiment_id,
                    "status": "prepared",
                    "created_at": now,
                    "project_dir": str(destination),
                    "model_id": model_id,
                    "dataset_id": dataset["dataset_id"],
                    "data_schema": data_schema,
                    "manifest_sha256": sha256_file(destination / "project.json"),
                })
            except Exception as exc:  # recoverable: dir + manifest already committed
                project["status"] = "unregistered"
                project["registration_error"] = repr(exc)
                try:
                    _atomic_write_json(destination / "project.json", project)
                except OSError:
                    pass
        return project

    def load_experiment(self, project_dir: str | Path, *, verify_hashes: bool = True) -> dict:
        root = project_path(project_dir)
        project_file = root / "project.json"
        if not project_file.is_file():
            raise FileNotFoundError(f"Ground project file is missing: {project_file}")
        try:
            project = json.loads(project_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read Ground project {project_file}: {exc}") from exc
        if (
            not isinstance(project, dict)
            or project.get("schema_version") != GROUND_EXPERIMENT_VERSION
            or project.get("experiment_id") != root.name
        ):
            raise ValueError(f"Unsupported or malformed Ground experiment: {project_file}")
        if verify_hashes:
            _verify_experiment(project)
            _verify_project_snapshots(root, project)
            if self.registry is not None:
                registered = self.registry.get_ground_experiment(project["experiment_id"])
                if registered and registered["manifest_sha256"] != sha256_file(project_file):
                    raise ValueError("Ground project manifest changed after registry registration.")
        project["project_dir"] = str(root)
        return project

    @staticmethod
    def build_trainer_command(
        project: dict,
        *,
        python_executable: str | Path = sys.executable,
    ) -> list[str]:
        capability = CAPABILITY_REGISTRY.get(project.get("trainer", {}).get("capability_id"))
        if capability is None:
            raise ValueError("Ground project references an unavailable trainer capability.")
        if not capability.resume_supported and project.get("parent_checkpoint") is not None:
            raise ValueError("This trainer does not support checkpoint resumption.")
        model = project["model"]
        dataset = project["dataset"]
        training = project["training"]
        command = [
            str(python_executable),
            capability.training_entry_point,
            "--base-model", model["local_path"],
            "--base-model-id", model["model_id"],
            "--train-data", dataset["splits"]["train"]["path"],
            "--validation-data", dataset["splits"]["validation"]["path"],
            "--data-schema", dataset["schema"],
            "--output-dir", project["output_dir"],
            "--device", str(training["device"]),
            "--epochs", str(training["epochs"]),
            "--batch-size", str(training["batch_size"]),
            "--gradient-accumulation-steps", str(training["gradient_accumulation_steps"]),
            "--learning-rate", str(training["learning_rate"]),
            "--max-seq-length", str(training["max_seq_length"]),
            "--lora-rank", str(training["lora_rank"]),
            "--lora-alpha", str(training["lora_alpha"]),
            "--lora-dropout", str(training["lora_dropout"]),
            "--seed", str(training["seed"]),
        ]
        if training.get("max_train_samples") is not None:
            command.extend(["--max-train-samples", str(training["max_train_samples"])])
        return command

    @staticmethod
    def discover_checkpoints(experiment_dir: str | Path) -> list[dict]:
        root = project_path(experiment_dir)
        checkpoint_root = root / "checkpoints"
        if not checkpoint_root.is_dir():
            return []
        discovered = []
        for path in sorted(checkpoint_root.glob("**/checkpoint-*")):
            if not path.is_dir() or not (path / "trainer_state.json").is_file():
                continue
            discovered.append({
                "path": str(path),
                "valid": False,
                "validation_error": "Checkpoint resume is not supported by the current trainer.",
            })
        return discovered

    @staticmethod
    def validate_checkpoint(experiment_dir: str | Path, checkpoint_path: str | Path) -> dict:
        root = project_path(experiment_dir)
        checkpoint = project_path(checkpoint_path)
        try:
            checkpoint.relative_to(root / "checkpoints")
        except ValueError:
            return {"valid": False, "error": "Checkpoint is outside this experiment's checkpoint directory."}
        state_path = checkpoint / "trainer_state.json"
        if not checkpoint.is_dir() or not state_path.is_file():
            return {"valid": False, "error": "Checkpoint is missing trainer_state.json."}
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"valid": False, "error": f"Cannot read checkpoint trainer state: {exc}"}
        if not isinstance(state, dict) or type(state.get("global_step")) is not int:
            return {"valid": False, "error": "Checkpoint trainer state has no valid global_step."}
        return {
            "valid": False,
            "resumable": False,
            "global_step": state["global_step"],
            "state_sha256": sha256_file(state_path),
            "error": "Checkpoint is structurally recognizable but this trainer does not support resume.",
        }


def _validate_training_config(training: dict) -> list[str]:
    import math
    errors = []
    numeric_ranges = (
        ("epochs", float, lambda value: value > 0),
        ("batch_size", int, lambda value: value > 0),
        ("gradient_accumulation_steps", int, lambda value: value > 0),
        ("learning_rate", float, lambda value: value > 0),
        ("max_seq_length", int, lambda value: value >= 64),
        ("lora_rank", int, lambda value: value > 0),
        ("lora_alpha", int, lambda value: value > 0),
        ("lora_dropout", float, lambda value: 0 <= value < 1),
        ("seed", int, lambda value: value >= 0),
    )
    for name, converter, valid in numeric_ranges:
        try:
            value = converter(training[name])
            # reject non-finite floats and bools posing as numbers
            if isinstance(training[name], bool):
                raise ValueError
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError
            if isinstance(training[name], float) and not math.isfinite(training[name]):
                raise ValueError
            if not valid(value):
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            errors.append(f"{name} must be a valid finite positive/in-range value")
    if training.get("max_train_samples") not in (None, ""):
        try:
            if int(training["max_train_samples"]) < 1:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            errors.append("max_train_samples must be a positive integer or empty")
    return errors


def _optional_file_hash(path: Path) -> str | None:
    return sha256_file(path) if path.is_file() else None


def _dataset_manifest(dataset_dir: str | Path, data_schema: str, inspection: dict) -> dict:
    root = project_path(dataset_dir)
    split_files = {
        name: details
        for name, details in inspection["splits"].items()
        if details["records"]
    }
    splits = {
        name: {
            "path": details["path"],
            "records": details["records"],
            "sha256": sha256_file(details["path"]),
        }
        for name, details in split_files.items()
    }
    manifest_path = root / "manifest.json"
    identity = _combined_split_hash(splits)
    dataset_id = root.name
    preparation_manifest = str(manifest_path) if manifest_path.is_file() else None
    preparation_manifest_hash = _optional_file_hash(manifest_path)
    return {
        "schema_version": "rama.finetuner.dataset_manifest.v1",
        "schema": data_schema,
        "dataset_id": dataset_id,
        "directory": str(root),
        "identity_sha256": identity,
        "preparation_manifest": preparation_manifest,
        "preparation_manifest_sha256": preparation_manifest_hash,
        "splits": splits,
    }


def _combined_split_hash(splits: dict) -> str:
    import hashlib

    digest = hashlib.sha256()
    for name in sorted(splits):
        digest.update(name.encode("utf-8"))
        digest.update(splits[name]["sha256"].encode("ascii"))
    return digest.hexdigest()


def _verify_experiment(project: dict) -> None:
    model = project.get("model")
    dataset = project.get("dataset")
    if not isinstance(model, dict) or not isinstance(dataset, dict):
        raise ValueError("Ground project is missing model or dataset manifests.")
    model_root = Path(model.get("local_path", ""))
    files = model.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("Ground project has no model file hashes.")
    for item in files:
        relative = Path(item.get("path", ""))
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Ground model manifest contains an unsafe file path.")
        path = model_root / relative
        if (
            not path.is_file()
            or path.stat().st_size != item.get("size_bytes")
            or sha256_file(path) != item.get("sha256")
        ):
            raise ValueError(f"Model file no longer matches the saved manifest: {path}")
    for split_name, split in dataset.get("splits", {}).items():
        path = Path(split.get("path", ""))
        if not path.is_file() or sha256_file(path) != split.get("sha256"):
            raise ValueError(f"Dataset {split_name} split no longer matches the saved manifest: {path}")
    preparation_manifest = dataset.get("preparation_manifest")
    if preparation_manifest and (
        not Path(preparation_manifest).is_file()
        or sha256_file(preparation_manifest) != dataset.get("preparation_manifest_sha256")
    ):
        raise ValueError("V2 preparation manifest changed after Ground experiment creation.")
    refreshed = inspect_dataset_folder(dataset["directory"], data_schema=dataset["schema"])
    if not refreshed["ready"]:
        raise ValueError("Ground dataset no longer passes schema and split validation.")


def _verify_project_snapshots(root: Path, project: dict) -> None:
    for relative, expected in (
        ("model/manifest.json", {
            key: value for key, value in project["model"].items()
            if key != "tokenizer_identity"
        }),
        ("dataset/manifest.json", project["dataset"]),
        ("config/training.json", {
            key: value for key, value in project["training"].items()
            if key != "random_seed"
        }),
    ):
        path = root / relative
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read Ground experiment snapshot {path}: {exc}") from exc
        if snapshot != expected:
            raise ValueError(f"Ground experiment snapshot changed after creation: {path}")
