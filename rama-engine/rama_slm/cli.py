"""CLI-first entry point for Rama SLM."""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

from . import __version__
from .data.adapters import load_normalized_dataset
from .data.prepare import prepare_dataset
from .data.field_schema import load_field_schema
from .data.schema import FIELDS, require_valid
from .knowledge.retriever import BM25Retriever
from .knowledge.store import KnowledgeStore, ingest_sources

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "config.json"

def load_config(path: str | Path | None = None) -> dict:
    config_path = Path(path) if path else DEFAULT_CONFIG
    data = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
    data["_config_path"] = str(config_path.resolve())
    return data

def rooted(config: dict, key: str, fallback: str) -> Path:
    path = Path(config.get(key) or fallback)
    return path if path.is_absolute() else PROJECT_ROOT / path

def _add_config_option(parser):
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="Path to a Rama JSON config.")

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rama",
        description=f"Rama SLM {__version__} — local-first model and knowledge tools.",
    )
    parser.add_argument("--version", action="version", version=f"Rama SLM {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="Validate input/output TSV data and its optional Rama fields.")
    validate.add_argument("dataset", type=Path)

    prepare = commands.add_parser("prepare", help="Normalize CSV/TSV, JSON/JSONL, text, or Parquet data into training files.")
    prepare.add_argument("datasets", nargs="+", type=Path, help="One or more supported dataset files or directories.")
    prepare.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "data/processed")
    prepare.add_argument("--mapping", type=Path, help="Optional JSON object mapping Rama fields to source columns, such as {\"target\": \"completion\"}.")
    prepare.add_argument("--field-schema", type=Path, help="JSON schema describing extra fields to serialize into training text.")
    prepare.add_argument("--seed", type=int, default=17)
    prepare.add_argument("--validation-fraction", type=float, default=0.05)
    prepare.add_argument("--test-fraction", type=float, default=0.05)
    prepare.add_argument("--derive-pretraining", action="store_true",
                         help="Create pretraining views from train/validation rows only; test rows are excluded.")

    tokenizer = commands.add_parser("train-tokenizer", help="Train custom byte-level BPE on normalized train-split text only.")
    tokenizer.add_argument("datasets", nargs="+", type=Path, help="One or more source datasets.")
    tokenizer.add_argument("--output", type=Path, default=PROJECT_ROOT / "data/tokenizer/tokenizer.json")
    tokenizer.add_argument("--vocab-size", type=int, default=1024)
    tokenizer.add_argument("--min-frequency", type=int, default=2)
    tokenizer.add_argument("--max-chars", type=int, default=1_000_000,
                           help="Tokenizer training text budget; increase to learn merges from a larger corpus.")
    tokenizer.add_argument("--mapping", type=Path, help="Optional JSON object mapping Rama fields to source columns.")
    tokenizer.add_argument("--field-schema", type=Path, help="JSON schema describing extra fields to include during tokenizer training.")
    tokenizer.add_argument("--seed", type=int, default=17)
    tokenizer.add_argument("--validation-fraction", type=float, default=0.05)
    tokenizer.add_argument("--test-fraction", type=float, default=0.05)

    train = commands.add_parser("train", help="Train from scratch or continue a Rama scratch checkpoint.")
    train.add_argument("stage", choices=("pretrain", "domain", "instruction"))
    train.add_argument("--data", type=Path, help="Prepared JSONL. Defaults to the stage-specific file.")
    train.add_argument("--tokenizer", type=Path)
    train.add_argument("--output", type=Path)
    train.add_argument("--init-checkpoint", type=Path, help="Continue only from a Rama scratch checkpoint using the same tokenizer.")
    train.add_argument("--resume", type=Path, help="Resume the same training stage, including optimizer and random-generator state.")
    train_schedule = train.add_mutually_exclusive_group()
    train_schedule.add_argument("--steps", type=int)
    train_schedule.add_argument("--epochs", type=int, help="Consume the complete prepared training set this many times.")
    train.add_argument("--learning-rate", type=float)
    train.add_argument("--batch-size", type=int, help="Micro-batch size for each forward/backward pass.")
    train.add_argument("--gradient-accumulation-steps", type=int,
                       help="Micro-batches accumulated per optimizer update; multiplies effective batch size.")
    train.add_argument("--seed", type=int)
    train.add_argument("--optimizer", choices=("adamw", "adam"))
    train.add_argument("--warmup-ratio", type=float)
    train.add_argument("--max-grad-norm", type=float, help="Use 0 to disable gradient clipping.")
    train.add_argument("--weight-decay", type=float)
    train.add_argument("--dropout", type=float, help="Applied when creating a fresh model.")
    train.add_argument("--early-stopping-patience", type=int, help="Validation checks; 0 disables early stopping.")
    precision = train.add_mutually_exclusive_group()
    precision.add_argument("--fp16", dest="fp16", action="store_true")
    precision.add_argument("--no-fp16", dest="fp16", action="store_false")
    train.set_defaults(fp16=None)
    train.add_argument("--validation-data", type=Path, help="Prepared validation JSONL used to select the best checkpoint.")
    train.add_argument("--no-source-balance", action="store_true", help="Disable equal-source loss weighting for multi-source training data.")
    train.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda", "mps"))
    _add_config_option(train)

    evaluation = commands.add_parser("evaluate", help="Measure next-token loss on validation or test data only.")
    evaluation.add_argument("--checkpoint", type=Path, required=True)
    evaluation.add_argument("--data", type=Path, nargs="+", required=True, help="One or more supported source datasets; explicit validation/test splits are preserved.")
    evaluation.add_argument("--split", choices=("validation", "test"), default="test")
    evaluation.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda", "mps"))
    evaluation.add_argument("--mapping", type=Path, help="Optional JSON field mapping for nonstandard source columns.")
    evaluation.add_argument("--field-schema", type=Path, help="JSON schema used to serialize extra fields for evaluation.")
    evaluation.add_argument("--seed", type=int, default=17)
    evaluation.add_argument("--validation-fraction", type=float, default=0.05)
    evaluation.add_argument("--test-fraction", type=float, default=0.05)

    ingest = commands.add_parser("ingest", help="Ingest local .txt, .md, .rst, or JSONL philosophy sources.")
    ingest.add_argument("source", type=Path)
    ingest.add_argument("--store", type=Path, default=PROJECT_ROOT / "data/philosophy/knowledge.jsonl")
    ingest.add_argument("--chunk-chars", type=int, default=1200)

    search = commands.add_parser("search", help="Search the local philosophy JSONL library or SQLite FTS5 index with BM25.")
    search.add_argument("query")
    search.add_argument("--store", type=Path, default=PROJECT_ROOT / "data/philosophy/knowledge.jsonl")
    search.add_argument("--limit", type=int, default=5)

    ask = commands.add_parser("ask", help="Ask Rama one question.")
    ask.add_argument("question", nargs="?")
    ask.add_argument("--checkpoint", type=Path)
    ask.add_argument("--store", type=Path)
    ask.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda", "mps"))
    ask.add_argument("--max-new-tokens", type=int, help="Generation ceiling; otherwise Rama chooses a concise, standard, or in-depth budget.")
    ask.add_argument("--response-profile", choices=("automatic", "concise", "standard", "deep", "comprehensive"), default="automatic")
    ask.add_argument("--sentiment-script", type=Path)
    ask.add_argument("--sentiment-model", type=Path)
    _add_config_option(ask)

    chat = commands.add_parser("chat", help="Start a simple interactive CLI session.")
    chat.add_argument("--checkpoint", type=Path)
    chat.add_argument("--store", type=Path)
    chat.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda", "mps"))
    chat.add_argument("--max-new-tokens", type=int, help="Generation ceiling; otherwise Rama chooses a budget from the question depth.")
    chat.add_argument("--response-profile", choices=("automatic", "concise", "standard", "deep", "comprehensive"), default="automatic")
    _add_config_option(chat)

    status = commands.add_parser("status", help="Show configured local model and knowledge-library state.")
    _add_config_option(status)

    discover = commands.add_parser(
        "discover",
        help="Inspect Rama resources and datasets without modifying source files.",
    )
    discover.add_argument("--root", type=Path, default=PROJECT_ROOT, help="Rama project root to inspect.")
    discover.add_argument(
        "--view", choices=("datasets", "resources"), default="datasets",
        help="Return the dataset catalog or system resource registry.",
    )

    dataset = commands.add_parser("dataset", help="Inspect and operate on datasets through shared data services.")
    dataset_actions = dataset.add_subparsers(dest="dataset_action", required=True)
    for action, help_text in (
        ("list", "List discovered datasets."),
        ("aliases", "List reviewed dataset identity aliases."),
        ("schemas", "List registered data schemas."),
    ):
        command = dataset_actions.add_parser(action, help=help_text)
        command.add_argument("--root", type=Path, default=PROJECT_ROOT)
    for action, help_text in (
        ("inspect", "Inspect dataset metadata."),
        ("validate", "Validate dataset structure and integrity."),
    ):
        command = dataset_actions.add_parser(action, help=help_text)
        command.add_argument("dataset_id")
        command.add_argument("--root", type=Path, default=PROJECT_ROOT)
    compare = dataset_actions.add_parser("compare", help="Compare records and content across two datasets.")
    compare.add_argument("left_dataset_id")
    compare.add_argument("right_dataset_id")
    compare.add_argument("--root", type=Path, default=PROJECT_ROOT)
    search_dataset = dataset_actions.add_parser("search", help="Search records in a dataset.")
    search_dataset.add_argument("dataset_id")
    search_dataset.add_argument("query")
    search_dataset.add_argument("--limit", type=int, default=100)
    search_dataset.add_argument("--root", type=Path, default=PROJECT_ROOT)
    export_dataset = dataset_actions.add_parser("export", help="Export a dataset to a new file.")
    export_dataset.add_argument("dataset_id")
    export_dataset.add_argument("destination", type=Path)
    export_dataset.add_argument("--root", type=Path, default=PROJECT_ROOT)
    alias = dataset_actions.add_parser("alias-create", help="Persist a reviewed dataset identity alias.")
    alias.add_argument("alias_id")
    alias.add_argument("dataset_ids", nargs="+")
    alias.add_argument("--rationale", required=True)
    alias.add_argument("--actor", default="local-user")
    alias.add_argument("--confirm", action="store_true", help="Confirm this identity assertion.")
    alias.add_argument("--root", type=Path, default=PROJECT_ROOT)

    health = commands.add_parser("health", help="Run and persist a local health or catalog snapshot.")
    health.add_argument("action", choices=("check", "catalog", "latest"))
    health.add_argument("--root", type=Path, default=PROJECT_ROOT)

    jobs = commands.add_parser("jobs", help="Inspect shared local operational job history.")
    job_actions = jobs.add_subparsers(dest="job_action", required=True)
    job_list = job_actions.add_parser("list", help="List recorded jobs.")
    job_list.add_argument("--limit", type=int, default=100)
    job_list.add_argument("--status", choices=("queued", "running", "succeeded", "failed", "cancelled"))
    job_list.add_argument("--root", type=Path, default=PROJECT_ROOT)
    job_show = job_actions.add_parser("show", help="Show a recorded job.")
    job_show.add_argument("job_id")
    job_show.add_argument("--root", type=Path, default=PROJECT_ROOT)
    return parser

def _json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))

def _train_tokenizer(args):
    from .model.tokenizer import ByteBPETokenizer
    mapping = json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else None
    field_schema = load_field_schema(args.field_schema) if args.field_schema else None
    rows, info = load_normalized_dataset(args.datasets, mapping=mapping, seed=args.seed,
                                         validation_fraction=args.validation_fraction,
                                         test_fraction=args.test_fraction,
                                         field_schema=field_schema)
    rows = [row for row in rows if row["split"] == "train"]
    texts = []
    for row in rows:
        texts.extend(row[key] for key in ("text", "prompt", "target") if row[key])
    tokenizer_training_bytes = min(args.max_chars, sum(len(text.encode("utf-8")) for text in texts))
    random.Random(args.seed).shuffle(texts)
    tokenizer = ByteBPETokenizer.train(texts, vocab_size=args.vocab_size,
                                       min_frequency=args.min_frequency, max_chars=args.max_chars)
    tokenizer.save(args.output)
    _json({"tokenizer": str(args.output), "vocab_size": tokenizer.vocab_size,
           "train_records_only": len(rows), "tokenizer_training_bytes": tokenizer_training_bytes,
           "source_files": info["source_files"], "split_counts": info["split_counts"]})

def _run_train(args):
    from .training.train import train as train_model
    config = load_config(args.config)
    stage_map = {"pretrain": ("pretraining_data", "pretraining_checkpoint", "pretraining"),
                 "domain": ("domain_data", "domain_checkpoint", "domain"),
                 "instruction": ("instruction_data", "instruction_checkpoint", "instruction")}
    data_key, output_key, objective = stage_map[args.stage]
    defaults = config.get("training", {})
    default_data = {"pretrain": "data/processed/pretraining_train.jsonl", "domain": "data/processed/domain_train.jsonl", "instruction": "data/processed/instruction_train.jsonl"}[args.stage]
    data = args.data or rooted(config.get("paths", {}), data_key, default_data)
    output = args.output or rooted(config.get("paths", {}), output_key, f"checkpoints/{args.stage}")
    tokenizer = args.tokenizer or rooted(config.get("paths", {}), "tokenizer", "data/tokenizer/tokenizer.json")
    params = {key: defaults[key] for key in (
        "d_model", "n_heads", "n_layers", "block_size", "dropout", "batch_size",
        "micro_batch_size", "gradient_accumulation_steps", "steps", "epochs",
        "learning_rate", "optimizer", "warmup_ratio", "max_grad_norm", "weight_decay",
        "seed", "deterministic", "fp16", "log_every", "eval_every",
        "early_stopping_patience", "validation_sample_size", "balance_sources",
    ) if key in defaults}
    if args.steps is not None:
        params["steps"] = args.steps
        params.pop("epochs", None)
    overrides = {
        "learning_rate": args.learning_rate,
        "batch_size": args.batch_size,
        "gradient_accumulation_steps": args.gradient_accumulation_steps,
        "seed": args.seed,
        "optimizer": args.optimizer,
        "warmup_ratio": args.warmup_ratio,
        "max_grad_norm": args.max_grad_norm,
        "weight_decay": args.weight_decay,
        "dropout": args.dropout,
        "early_stopping_patience": args.early_stopping_patience,
        "fp16": args.fp16,
    }
    params.update({key: value for key, value in overrides.items() if value is not None})
    if params.get("seed", 0) < 0:
        raise ValueError("seed must be non-negative.")
    if params.get("batch_size", 1) < 1 or params.get("gradient_accumulation_steps", 1) < 1:
        raise ValueError("batch_size and gradient_accumulation_steps must be positive.")
    if params.get("learning_rate", 1) <= 0:
        raise ValueError("learning_rate must be positive.")
    if not 0 <= params.get("warmup_ratio", 0) < 1:
        raise ValueError("warmup_ratio must be in [0, 1).")
    if params.get("max_grad_norm", 1) < 0 or params.get("weight_decay", 0) < 0:
        raise ValueError("max_grad_norm and weight_decay cannot be negative.")
    if not 0 <= params.get("dropout", 0.1) < 1:
        raise ValueError("dropout must be in [0, 1).")
    if params.get("early_stopping_patience", 0) < 0:
        raise ValueError("early_stopping_patience cannot be negative.")
    if args.no_source_balance:
        params["balance_sources"] = False
    validation_data = args.validation_data
    if validation_data is None and config.get("paths", {}).get("validation_data"):
        validation_data = rooted(config.get("paths", {}), "validation_data", "")
    result = train_model(
        data, tokenizer, output, objective, params, args.init_checkpoint, args.device, args.resume,
        validation_dataset=validation_data, epochs=args.epochs,
        use_full_pass=args.steps is None,
    )
    _json(result)

def _make_orchestrator(config, checkpoint=None, store=None, device="auto", sentiment_script=None,
                       sentiment_model=None, feedback_path=None):
    from .core.orchestrator import RamaOrchestrator
    paths = config.get("paths", {})
    explicit_checkpoint = checkpoint is not None
    model_config = config.get("model", {})
    generator_backend = "scratch" if explicit_checkpoint else model_config.get("backend", "scratch")
    model_path = None
    adapter_path = None
    if generator_backend == "transformers" and not explicit_checkpoint:
        configured_path = str(model_config.get("path", ""))
        if configured_path.strip():
            path = Path(configured_path).expanduser()
            if path.exists():
                model_path = str(path.resolve())
            else:
                model_path = configured_path
        configured_adapter = model_config.get("adapter_path")
        if configured_adapter:
            configured_adapter = Path(configured_adapter)
            adapter_path = configured_adapter if configured_adapter.is_absolute() else PROJECT_ROOT / configured_adapter
        checkpoint = None
    else:
        checkpoint = checkpoint or rooted(paths, "active_checkpoint", "checkpoints/instruction")
        checkpoint_file = checkpoint / "model.safetensors" if checkpoint.is_dir() else checkpoint
        if not checkpoint_file.is_file():
            if explicit_checkpoint:
                raise FileNotFoundError(f"Safetensors checkpoint not found: {checkpoint_file}")
            checkpoint = None
    if store is None:
        default_store = paths.get("knowledge_source", "data/philosophy/knowledge.jsonl")
        indexed_store = rooted(paths, "knowledge_index", paths.get("knowledge_store", default_store))
        jsonl_store = rooted(paths, "knowledge_store", default_store)
        store = indexed_store if indexed_store.exists() else jsonl_store
    sentiment = config.get("sentiment_adapter", {})
    if sentiment_script is None and sentiment.get("script_path"):
        sentiment_script = Path(sentiment["script_path"])
        if not sentiment_script.is_absolute():
            sentiment_script = PROJECT_ROOT / sentiment_script
    if sentiment_model is None and sentiment.get("model_path"):
        sentiment_model = Path(sentiment["model_path"])
        if not sentiment_model.is_absolute():
            sentiment_model = PROJECT_ROOT / sentiment_model
    if bool(sentiment_script) != bool(sentiment_model):
        raise ValueError("The optional sentiment adapter needs both a script path and a model path.")
    retrieval_config = dict(config.get("retrieval", {}))
    embedding_reference = retrieval_config.get("embedding_model")
    if isinstance(embedding_reference, str) and embedding_reference:
        embedding_path = Path(embedding_reference).expanduser()
        if not embedding_path.is_absolute() and (PROJECT_ROOT / embedding_path).exists():
            retrieval_config["embedding_model"] = str((PROJECT_ROOT / embedding_path).resolve())
    semantic_index = retrieval_config.get("semantic_index")
    if isinstance(semantic_index, str) and semantic_index:
        path = Path(semantic_index).expanduser()
        retrieval_config["semantic_index"] = str(path if path.is_absolute() else PROJECT_ROOT / path)
    return RamaOrchestrator(
        store, checkpoint, sentiment_script, sentiment_model, device,
        generator_backend=generator_backend, model_path=model_path,
        generation_config=config.get("generation", {}), adapter_path=adapter_path,
        feedback_path=feedback_path or rooted(paths, "feedback_store", "data/feedback/feedback.jsonl"),
        retrieval_config=retrieval_config,
        model_precision=model_config.get("precision", "auto"),
        trust_remote_code=bool(model_config.get("trust_remote_code", False)),
        model_revision=model_config.get("revision") or None,
    )

def run(args) -> int:
    if args.command == "dataset":
        from .dataset_service import DatasetService
        from .schema_registry import SchemaRegistry
        service = DatasetService(args.root)
        if args.dataset_action == "list":
            result = service.list_datasets()
        elif args.dataset_action == "aliases":
            result = {"aliases": service.list_identity_aliases()}
        elif args.dataset_action == "schemas":
            result = {"schemas": SchemaRegistry().list_schemas()}
        elif args.dataset_action == "inspect":
            result = service.inspect_dataset(args.dataset_id)
        elif args.dataset_action == "validate":
            result = service.validate_dataset(args.dataset_id)
        elif args.dataset_action == "compare":
            result = service.compare_datasets(args.left_dataset_id, args.right_dataset_id)
        elif args.dataset_action == "search":
            result = service.search_records(args.dataset_id, args.query, limit=args.limit)
        elif args.dataset_action == "export":
            result = service.export_dataset(args.dataset_id, args.destination)
        elif args.dataset_action == "alias-create":
            if not args.confirm:
                raise ValueError("Dataset alias creation requires --confirm.")
            result = service.create_identity_alias(
                args.alias_id, args.dataset_ids, rationale=args.rationale, actor=args.actor,
            )
        else:
            raise ValueError(f"Unsupported dataset action: {args.dataset_action}")
        _json(result)
    elif args.command == "health":
        from .observability import ObservabilityStore
        service = ObservabilityStore(args.root)
        if args.action == "check":
            result = service.run_health_check()
        elif args.action == "catalog":
            result = service.snapshot_catalog()
        else:
            result = service.latest_health()
            if result is None:
                raise ValueError("No health snapshot has been recorded.")
        _json(result)
    elif args.command == "jobs":
        from .observability import ObservabilityStore
        service = ObservabilityStore(args.root)
        if args.job_action == "list":
            _json({"jobs": service.list_jobs(limit=args.limit, status=args.status)})
        else:
            _json(service.get_job(args.job_id))
    elif args.command == "discover":
        from .discovery import DiscoveryService
        discovery = DiscoveryService(args.root)
        _json(
            discovery.list_datasets()
            if args.view == "datasets"
            else discovery.list_resources()
        )
    elif args.command == "validate":
        report = require_valid(args.dataset)
        _json({"valid": True, "rows": len(report.rows), "schema_columns": list(FIELDS), "split_counts": {split: sum(r["split"] == split for r in report.rows) for split in ("train", "validation", "test")}, "warnings": report.warnings})
    elif args.command == "prepare":
        mapping = json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else None
        field_schema = load_field_schema(args.field_schema) if args.field_schema else None
        _json({"prepared": str(args.output_dir), "counts": prepare_dataset(
            args.datasets, args.output_dir, mapping=mapping, seed=args.seed,
            validation_fraction=args.validation_fraction, test_fraction=args.test_fraction,
            field_schema=field_schema, derive_pretraining=args.derive_pretraining)})
    elif args.command == "train-tokenizer":
        _train_tokenizer(args)
    elif args.command == "train":
        _run_train(args)
    elif args.command == "evaluate":
        from .training.evaluate import evaluate
        mapping = json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else None
        field_schema = load_field_schema(args.field_schema) if args.field_schema else None
        _json(evaluate(args.checkpoint, args.data, args.split, args.device, mapping,
                       args.seed, args.validation_fraction, args.test_fraction,
                       field_schema=field_schema))
    elif args.command == "ingest":
        _json(ingest_sources(args.source, args.store, args.chunk_chars))
    elif args.command == "search":
        _json(BM25Retriever.from_store(args.store).search(args.query, args.limit))
    elif args.command == "status":
        config = load_config(args.config)
        model_config = config.get("model", {})
        backend = model_config.get("backend", "scratch")
        checkpoint = rooted(config.get("paths", {}), "active_checkpoint", "checkpoints/instruction")
        paths = config.get("paths", {})
        default_store = paths.get("knowledge_source", "data/philosophy/knowledge.jsonl")
        indexed_store = rooted(paths, "knowledge_index", paths.get("knowledge_store", default_store))
        jsonl_store = rooted(paths, "knowledge_store", default_store)
        store_path = indexed_store if indexed_store.exists() else jsonl_store
        if backend == "transformers":
            model_reference = str(model_config.get("path", "")).strip()
            try:
                from rama_slm.model.inference_engine import validate_model_reference
                model_reference = validate_model_reference(model_reference)
                base_model_available = True
            except ValueError:
                base_model_available = False
            configured_adapter = model_config.get("adapter_path")
            adapter_path = None
            adapter_available = None
            if configured_adapter:
                adapter_path = Path(configured_adapter)
                if not adapter_path.is_absolute():
                    adapter_path = PROJECT_ROOT / adapter_path
                adapter_available = (
                    adapter_path.is_dir()
                    and (adapter_path / "adapter_config.json").is_file()
                    and any(
                        (adapter_path / name).is_file()
                        for name in ("adapter_model.safetensors", "adapter_model.bin")
                    )
                )
            generator_ready = base_model_available and adapter_available is not False
            checkpoint_available = generator_ready
        else:
            checkpoint_file = checkpoint / "model.safetensors" if checkpoint.is_dir() else checkpoint
            checkpoint_available = checkpoint_file.is_file()
            model_path = None
            base_model_available = None
            generator_ready = checkpoint_available
            adapter_path = None
            adapter_available = None
        if store_path.suffix.casefold() in {".sqlite", ".db"} and store_path.exists():
            from .knowledge.retriever import SQLiteFTSRetriever
            knowledge_documents = SQLiteFTSRetriever(store_path).document_count
        else:
            knowledge_documents = len(KnowledgeStore(store_path).load())
        retrieval_config = config.get("retrieval", {})
        embedding_model_reference = str(
            retrieval_config.get("embedding_model", "sentence-transformers/all-MiniLM-L6-v2")
        )
        embedding_model_path = Path(embedding_model_reference).expanduser()
        if not embedding_model_path.is_absolute() and (PROJECT_ROOT / embedding_model_path).exists():
            embedding_model_reference = str((PROJECT_ROOT / embedding_model_path).resolve())
        semantic_index_path = Path(
            retrieval_config.get("semantic_index", "data/derived/semantic.embeddings.npz")
        )
        if not semantic_index_path.is_absolute():
            semantic_index_path = PROJECT_ROOT / semantic_index_path
        semantic_manifest_path = semantic_index_path.with_suffix(semantic_index_path.suffix + ".manifest.json")
        from .knowledge.semantic import model_availability
        semantic_model = model_availability(embedding_model_reference)
        _json({"version": __version__, "generator_backend": backend,
               "model_path": str(model_path) if model_path else str(checkpoint),
               "generator_available": generator_ready,
               "base_model_available": base_model_available,
               "adapter_path": str(adapter_path) if adapter_path else None,
               "adapter_available": adapter_available,
               "knowledge_store": str(store_path), "knowledge_documents": knowledge_documents,
               "semantic_retrieval_enabled": bool(retrieval_config.get("semantic_enabled", False)),
               "semantic_retrieval_status": (
                   "disabled" if not retrieval_config.get("semantic_enabled", False)
                   else "available" if semantic_model["available"]
                   else "unavailable"
               ),
               "embedding_model_available": semantic_model["available"],
               "semantic_model_status": semantic_model["status"],
               "semantic_model_error": semantic_model["reason"] or None,
               "semantic_index_cached": semantic_index_path.is_file() and semantic_manifest_path.is_file(),
               "semantic_index_status": (
                   "unavailable" if retrieval_config.get("semantic_enabled", False) and not semantic_model["available"]
                   else "present" if semantic_index_path.is_file() and semantic_manifest_path.is_file()
                   else "missing"
               ),
               "semantic_model_path": embedding_model_reference,
               "semantic_index_path": str(semantic_index_path),
               "architecture": "Model answer synthesized with relevant Rama records and traceable citations when available"})
    elif args.command == "ask":
        config = load_config(args.config)
        orchestrator = _make_orchestrator(config, args.checkpoint, args.store, args.device, args.sentiment_script, args.sentiment_model)
        question = args.question or input("You: ")
        _json(orchestrator.answer(
            question, args.max_new_tokens,
            response_profile=args.response_profile,
        ))
    elif args.command == "chat":
        config = load_config(args.config)
        orchestrator = _make_orchestrator(config, args.checkpoint, args.store, args.device)
        backend_name = "Transformers model" if orchestrator.generator is not None else (
            "scratch model" if orchestrator.model is not None else "model unavailable"
        )
        print(f"Rama SLM {__version__} — type /exit to leave. Mode: {backend_name}; depth: {args.response_profile}")
        while True:
            try:
                question = input("\nYou: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nRama: Session ended.")
                break
            if question.casefold() in {"/exit", "/quit", "exit", "quit"}:
                break
            if question:
                result = orchestrator.answer(
                    question, args.max_new_tokens,
                    response_profile=args.response_profile,
                )
                print("\nRama: " + result["answer"])
                if result["sources"]:
                    print("Rama corpus sources: " + "; ".join(str(s.get("source_location") or s.get("record_id") or "Local passage") for s in result["sources"]))
                if result["mode"] == "scratch_model_independent":
                    print("[Generated by a small scratch-trained model; inspect carefully.]" )
    return 0

def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except (ValueError, OSError, ImportError, AttributeError, FileNotFoundError) as exc:
        print(f"rama: {exc}", file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
