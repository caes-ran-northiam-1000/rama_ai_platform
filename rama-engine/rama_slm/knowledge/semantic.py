"""Transformers embeddings and a versioned NumPy semantic index."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Sequence


INDEX_VERSION = 3


def _is_gguf_file(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(4) == b"GGUF"
    except OSError:
        return False


def resolve_gguf(model_reference: str | Path) -> Path | None:
    """Return the GGUF file for a reference: direct file (any extension),
    or a folder containing exactly one .gguf / GGUF-magic file."""
    path = Path(str(model_reference).strip()).expanduser()
    if not path.exists():
        return None
    if path.is_file():
        return path if _is_gguf_file(path) else None
    if path.is_dir():
        candidates = [f for f in path.iterdir() if f.is_file() and (
            f.suffix.lower() == ".gguf" or _is_gguf_file(f))]
        if len(candidates) == 1:
            return candidates[0]
    return None


def model_availability(model_reference: str | Path) -> dict[str, str | bool]:
    from rama_slm.model.inference_engine import validate_model_reference

    reference = str(model_reference).strip()
    path = Path(reference).expanduser()
    if not path.exists():
        try:
            validate_model_reference(reference)
        except ValueError as exc:
            return {"available": False, "status": "invalid_model_reference", "reason": str(exc)}
        return {
            "available": True,
            "status": "hub_reference",
            "reason": "",
        }
    gguf = resolve_gguf(reference)
    if gguf is not None:
        return {"available": True, "status": "available", "reason": "", "format": "gguf", "path": str(gguf)}
    if path.is_file():
        return {"available": False, "status": "not_gguf_file",
                "reason": f"File found but it is not a GGUF model (missing GGUF magic bytes): {path}"}
    if not path.is_dir():
        return {"available": False, "status": "not_found", "reason": f"No model found at path: {path}"}
    path = path.resolve()
    if not (path / "config.json").is_file():
        return {"available": False, "status": "missing_config",
                "reason": f"Hugging Face folder expected (config.json) but none found, and no GGUF file detected inside: {path}"}

    for index_name in ("model.safetensors.index.json", "pytorch_model.bin.index.json"):
        weight_index = path / index_name
        if not weight_index.is_file():
            continue
        try:
            weight_map = json.loads(weight_index.read_text(encoding="utf-8")).get("weight_map", {})
        except (OSError, json.JSONDecodeError) as exc:
            return {"available": False, "status": "invalid_weight_index", "reason": f"Cannot read embedding model weight index: {exc}"}
        if weight_map and all((path / name).is_file() for name in set(weight_map.values())):
            return {"available": True, "status": "available", "reason": ""}
        return {"available": False, "status": "missing_weight_shards", "reason": f"Embedding model weight shards are missing: {path}"}
    if any((path / name).is_file() for name in ("model.safetensors", "pytorch_model.bin")):
        return {"available": True, "status": "available", "reason": ""}
    return {"available": False, "status": "missing_weights", "reason": f"Embedding model weights are missing: {path}"}


def _digest(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _model_signature(
    model_reference: str,
    model_path: Path | None,
    model_config: Any,
    revision: str | None,
) -> dict:
    gguf = resolve_gguf(model_reference)
    if gguf is not None:
        st = gguf.stat()
        return {"format": "gguf", "path": str(gguf.resolve()),
                "size": st.st_size, "mtime_ns": st.st_mtime_ns}
    if model_path is None:
        return {
            "reference": model_reference,
            "revision": revision,
            "commit_hash": getattr(model_config, "_commit_hash", None),
            "model_type": getattr(model_config, "model_type", None),
        }
    config = json.loads((model_path / "config.json").read_text(encoding="utf-8"))
    files = ["config.json", "tokenizer.json", "tokenizer_config.json", "1_Pooling/config.json"]
    index_path = next(
        (model_path / name for name in (
            "model.safetensors.index.json", "pytorch_model.bin.index.json",
        ) if (model_path / name).is_file()),
        None,
    )
    if index_path is not None:
        files.append(index_path.name)
        weight_map = json.loads(index_path.read_text(encoding="utf-8")).get("weight_map", {})
        files.extend(sorted(set(weight_map.values())))
    else:
        files.extend(name for name in ("model.safetensors", "pytorch_model.bin") if (model_path / name).is_file())
    signature = {}
    for name in files:
        path = model_path / name
        if path.is_file():
            stat = path.stat()
            signature[name] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    return {"path": str(model_path.resolve()), "model_type": config.get("model_type"), "files": signature}


class IndexCancelled(Exception):
    """Raised when an index build is cancelled via the on_progress callback."""


class TransformersEmbeddingIndex:
    """Build/load configurable Transformers embeddings for knowledge records."""

    model_availability = staticmethod(model_availability)

    def __init__(
        self,
        model_reference: str | Path,
        index_path: str | Path,
        *,
        device: str = "cpu",
        chunk_tokens: int = 180,
        overlap_tokens: int = 35,
        max_sequence_tokens: int = 256,
        batch_size: int = 32,
        pooling: str = "auto",
        query_prefix: str = "",
        document_prefix: str = "",
        revision: str | None = None,
        trust_remote_code: bool = False,
        precision: str = "auto",
        embedder=None,
    ):
        self.model_reference = str(model_reference).strip()
        self.model_path = Path(self.model_reference).expanduser()
        if self.model_path.is_dir():
            self.model_path = self.model_path.resolve()
        self._local_model_path = self.model_path if self.model_path.is_dir() else None
        self.index_path = Path(index_path).expanduser()
        self.manifest_path = self.index_path.with_suffix(self.index_path.suffix + ".manifest.json")
        self.device = device
        self.chunk_tokens = chunk_tokens
        self.overlap_tokens = overlap_tokens
        self.max_sequence_tokens = max_sequence_tokens
        self.batch_size = batch_size
        self._index_lock = threading.RLock()  # serialize ensure_index/reindex/search writes
        self.pooling = pooling
        ref_name = str(model_reference).lower()
        if "nomic-embed" in ref_name:
            query_prefix = query_prefix or "search_query: "
            document_prefix = document_prefix or "search_document: "
        self.query_prefix = query_prefix
        self.document_prefix = document_prefix
        self.revision = revision
        self.trust_remote_code = bool(trust_remote_code)
        self.precision = precision.casefold()
        if self.precision not in {"auto", "fp32", "fp16", "bf16"}:
            raise ValueError("Embedding precision must be auto, fp32, fp16, or bf16.")
        if chunk_tokens < 1 or overlap_tokens < 0 or overlap_tokens >= chunk_tokens:
            raise ValueError("Embedding chunk size/overlap is invalid.")
        if resolve_gguf(model_reference) is not None:
            max_sequence_tokens = min(int(max_sequence_tokens or 512), 2048)
        if max_sequence_tokens < 8 or max_sequence_tokens > 65536:
            raise ValueError("Embedding maximum sequence length must be between 8 and 65,536 tokens.")
        self.max_sequence_tokens = max_sequence_tokens
        if batch_size < 1:
            raise ValueError("Embedding batch size must be positive.")
        if pooling not in {"auto", "mean", "cls", "max", "last_token"}:
            raise ValueError("Embedding pooling must be auto, mean, cls, max, or last_token.")
        self._tokenizer = None
        self._model = None
        self._model_config = None
        self._pooling_config: dict = {}
        self._vectors = None
        self._entries: list[dict] = []
        self._source_fingerprint = ""
        self._embedder = embedder  # optional ModelManager-backed shared embedder

    def _load_model(self) -> None:
        if self._model is not None:
            return
        availability = model_availability(self.model_reference)
        if not availability["available"]:
            raise FileNotFoundError(str(availability["reason"]))
        # GGUF embedding models load through llama.cpp instead of Transformers
        gguf_path = resolve_gguf(self.model_reference)
        if gguf_path is not None:
            try:
                import llama_cpp
            except ImportError as exc:
                raise RuntimeError("GGUF embedding models require llama-cpp-python.") from exc
            self._llama_embedder = llama_cpp.Llama(
                model_path=str(gguf_path), embedding=True,
                n_ctx=min(int(self.max_sequence_tokens or 512), 2048),
                n_gpu_layers=-1, use_mmap=True, verbose=False,
            )
            self._gguf_model_path = gguf_path
            return
        try:
            import torch
            import torch.nn.functional as functional
            from rama_slm.model.inference_engine import resolve_device, torch_dtype
            from transformers import AutoModel, AutoTokenizer
        except ImportError as exc:
            raise RuntimeError("Semantic retrieval requires PyTorch and Transformers.") from exc
        # "auto" -> cpu for embedders: MPS on 8GB unified memory OOMs alongside a loaded LLM
        if str(self.device).lower() in {"", "auto"}:
            self.device = "cpu"
        else:
            self.device = resolve_device(torch, self.device)
        dtype, self.precision = torch_dtype(torch, self.device, self.precision)
        self._torch = torch
        self._functional = functional
        load_options = {"trust_remote_code": self.trust_remote_code}
        if self.revision:
            load_options["revision"] = self.revision
        self._tokenizer = AutoTokenizer.from_pretrained(self.model_reference, **load_options)
        self._model = AutoModel.from_pretrained(
            self.model_reference,
            dtype=dtype,
            **load_options,
        ).to(self.device).eval()
        self._model_config = getattr(self._model, "config", None)
        if self._local_model_path:
            pooling_path = self._local_model_path / "1_Pooling" / "config.json"
            if pooling_path.is_file():
                self._pooling_config = json.loads(pooling_path.read_text(encoding="utf-8"))

    def _source_fingerprint_for(self, documents: Sequence[dict]) -> str:
        records = [{
            key: str(document.get(key) or "")
            for key in ("record_id", "document_id", "question", "text", "topic", "tags", "source_location")
        } for document in documents]
        return _digest(records)

    def _make_chunks(self, documents: Sequence[dict]) -> list[dict]:
        self._load_model()
        chunks = []
        stride = self.chunk_tokens - self.overlap_tokens
        for document in documents:
            body = str(document.get("text") or "").strip()
            question = str(document.get("question") or "").strip()
            if not body and not question:
                continue
            if self._tokenizer is not None:
                body_ids = self._tokenizer.encode(body or question, add_special_tokens=False, verbose=False)
                question_ids = self._tokenizer.encode(question, add_special_tokens=False, verbose=False)[:32]
                _dec = lambda ids: self._tokenizer.decode(ids, skip_special_tokens=True).strip()
            else:
                # GGUF path: llama.cpp tokenize/detokenize
                llm = self._llama_embedder
                body_ids = llm.tokenize((body or question).encode("utf-8"), add_bos=False)
                question_ids = llm.tokenize(question.encode("utf-8"), add_bos=False)[:32]
                _dec = lambda ids: llm.detokenize(ids).decode("utf-8", "ignore").strip()
            spans = [(0, len(body_ids))] if len(body_ids) <= self.chunk_tokens else [
                (start, min(start + self.chunk_tokens, len(body_ids)))
                for start in range(0, len(body_ids), stride)
            ]
            for chunk_number, (start, end) in enumerate(spans, start=1):
                body_text = _dec(body_ids[start:end])
                question_text = _dec(question_ids)
                embed_text = f"{question_text}\n{body_text}" if question_text else body_text
                embed_text = f"{self.document_prefix}{embed_text}"
                if not embed_text:
                    continue
                chunks.append({
                    "record_id": str(document.get("record_id") or document.get("document_id") or ""),
                    "document_id": str(document.get("document_id") or document.get("record_id") or ""),
                    "feedback_id": str(document.get("feedback_id") or ""),
                    "source_type": str(document.get("source_type") or "canonical"),
                    "chunk_id": chunk_number,
                    "question": question,
                    "topic": str(document.get("topic") or ""),
                    "tags": str(document.get("tags") or ""),
                    "source_location": str(document.get("source_location") or ""),
                    "language": str(document.get("language") or ""),
                    "context": str(document.get("context") or ""),
                    "user_comment": str(document.get("user_comment") or ""),
                    "text": body_text,
                    "embed_text": embed_text,
                })
        return chunks

    def _encode(self, texts: Sequence[str]):
        if getattr(self, "_llama_embedder", None) is not None:
            import numpy as np
            vecs = []
            for start in range(0, len(texts), self.batch_size):
                batch = list(texts[start:start + self.batch_size])
                resp = self._llama_embedder.create_embedding(batch)
                data = resp.get("data") if isinstance(resp, dict) else resp
                for item in data or []:
                    vec = item.get("embedding") if isinstance(item, dict) else item
                    vecs.append(vec)
            arr = np.asarray(vecs, dtype=np.float32)
            if arr.ndim == 2 and arr.size:
                norms = np.linalg.norm(arr, axis=1, keepdims=True)
                norms[norms == 0] = 1.0
                arr = arr / norms
            return arr
        if self._embedder is not None:
            import numpy as np
            out = self._embedder(list(texts))
            return np.asarray(out, dtype=np.float32)
        vectors = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start:start + self.batch_size]
            inputs = self._tokenizer(
                list(batch), padding=True, truncation=True,
                max_length=self.max_sequence_tokens, return_tensors="pt",
            )
            inputs = {key: value.to(self.device) for key, value in inputs.items()}
            if "attention_mask" not in inputs:
                inputs["attention_mask"] = self._torch.ones_like(inputs["input_ids"])
            with self._torch.inference_mode():
                outputs = self._model(**inputs)
                hidden = getattr(outputs, "last_hidden_state", None)
                if hidden is None:
                    hidden = outputs[0]
                if hidden.ndim == 2:
                    pooled = hidden
                elif hidden.ndim == 3:
                    mask = inputs["attention_mask"].bool()
                    pooled = self._pool_hidden(hidden, mask)
                else:
                    raise ValueError("The selected Transformers model did not return token embeddings.")
                normalized = self._functional.normalize(pooled.float(), p=2, dim=1)
            vectors.append(normalized.cpu().numpy())
        import numpy as np
        return np.concatenate(vectors, axis=0) if vectors else np.empty((0, 0), dtype=np.float32)

    def _pool_hidden(self, hidden, mask):
        import torch

        if self.pooling == "auto":
            modes = [
                (key, name)
                for key, name in (
                    ("pooling_mode_cls_token", "cls"),
                    ("pooling_mode_max_tokens", "max"),
                    ("pooling_mode_mean_tokens", "mean"),
                    ("pooling_mode_lasttoken", "last_token"),
                )
                if self._pooling_config.get(key, False)
            ]
            selected = [name for _, name in modes] or ["mean"]
        else:
            selected = [self.pooling]

        pooled = []
        expanded_mask = mask.unsqueeze(-1).to(hidden.dtype)
        if "cls" in selected:
            pooled.append(hidden[:, 0])
        if "max" in selected:
            masked = hidden.masked_fill(~mask.unsqueeze(-1), float("-inf"))
            pooled.append(masked.max(dim=1).values)
        if "mean" in selected:
            pooled.append((hidden * expanded_mask).sum(dim=1) / expanded_mask.sum(dim=1).clamp(min=1))
        if "last_token" in selected:
            token_positions = torch.arange(hidden.shape[1], device=hidden.device).expand_as(mask)
            last_indices = token_positions.masked_fill(~mask, -1).max(dim=1).values.clamp(min=0)
            pooled.append(hidden[torch.arange(hidden.shape[0], device=hidden.device), last_indices])
        return torch.cat(pooled, dim=1) if len(pooled) > 1 else pooled[0]

    def _read_cache(self, source_fingerprint: str, model_signature: dict) -> bool:
        if not self.index_path.is_file() or not self.manifest_path.is_file():
            return False
        try:
            manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            if (
                manifest.get("index_version") != INDEX_VERSION
                or manifest.get("source_fingerprint") != source_fingerprint
                or manifest.get("model_signature") != model_signature
                or manifest.get("chunk_tokens") != self.chunk_tokens
                or manifest.get("overlap_tokens") != self.overlap_tokens
                or manifest.get("max_sequence_tokens") != self.max_sequence_tokens
                or manifest.get("pooling") != self.pooling
                or manifest.get("query_prefix") != self.query_prefix
                or manifest.get("document_prefix") != self.document_prefix
                or manifest.get("precision") != self.precision
                or manifest.get("trust_remote_code") != self.trust_remote_code
            ):
                return False
            import numpy as np
            with np.load(self.index_path, allow_pickle=False) as archive:
                vectors = archive["vectors"]
            entries = manifest.get("entries")
            if not isinstance(entries, list) or len(entries) != vectors.shape[0]:
                return False
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            return False
        self._vectors = vectors
        self._entries = entries
        self._source_fingerprint = source_fingerprint
        return True

    def ensure_index(self, documents: Sequence[dict], on_progress=None) -> dict:
        """Build/refresh the index. ``on_progress(phase, done, total)`` reports
        phase boundaries; returning False from it cancels — index files are only
        replaced at the end, so a cancelled build keeps the previous index."""
        with self._index_lock:
            return self._ensure_index_locked(documents, on_progress=on_progress)

    def _ensure_index_locked(self, documents: Sequence[dict], on_progress=None) -> dict:
        def _prog(phase, done=0, total=0):
            if on_progress is not None and on_progress(phase, done, total) is False:
                raise IndexCancelled(phase)
        _prog("loading_model")
        self._load_model()
        source_fingerprint = self._source_fingerprint_for(documents)
        model_signature = _model_signature(
            self.model_reference,
            self._local_model_path,
            self._model_config,
            self.revision,
        )
        if self._read_cache(source_fingerprint, model_signature):
            _prog("cached")
            return {"rebuilt": False, "chunks": len(self._entries), "cache": str(self.index_path)}
        _prog("chunking")
        chunks = self._make_chunks(documents)
        _prog("encoding", 0, len(chunks))
        vectors = self._encode([chunk["embed_text"] for chunk in chunks])
        _prog("writing", len(chunks), len(chunks))
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        manifest = {
            "index_version": INDEX_VERSION,
            "source_fingerprint": source_fingerprint,
            "model_signature": model_signature,
            "model_reference": self.model_reference,
            "pooling": self.pooling,
            "query_prefix": self.query_prefix,
            "document_prefix": self.document_prefix,
            "precision": self.precision,
            "trust_remote_code": self.trust_remote_code,
            "embedding_dimension": int(vectors.shape[1]) if vectors.ndim == 2 and vectors.size else 0,
            "chunk_tokens": self.chunk_tokens,
            "overlap_tokens": self.overlap_tokens,
            "max_sequence_tokens": self.max_sequence_tokens,
            "entries": [{key: value for key, value in chunk.items() if key != "embed_text"} for chunk in chunks],
        }
        vector_temp = self.index_path.with_suffix(self.index_path.suffix + ".tmp")
        manifest_temp = self.manifest_path.with_suffix(self.manifest_path.suffix + ".tmp")
        import numpy as np
        with vector_temp.open("wb") as handle:
            np.savez_compressed(handle, vectors=vectors.astype(np.float32, copy=False))
        manifest_temp.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        os.replace(vector_temp, self.index_path)
        os.replace(manifest_temp, self.manifest_path)
        self._vectors = vectors
        self._entries = manifest["entries"]
        self._source_fingerprint = source_fingerprint
        _prog("done", len(chunks), len(chunks))
        return {"rebuilt": True, "chunks": len(self._entries), "cache": str(self.index_path)}

    def compatibility(self) -> dict:
        """Explicit index-vs-embedding-model compatibility state."""
        if not self.manifest_path.is_file():
            return {"state": "unknown", "reason": "no index manifest"}
        try:
            manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except Exception as e:
            return {"state": "unknown", "reason": f"unreadable manifest: {e}"}
        sig = _model_signature(self.model_reference, self._local_model_path,
                               self._model_config, self.revision)
        stored = manifest.get("model_signature")
        if stored is None:
            return {"state": "unknown", "reason": "legacy index without model signature"}
        if stored == sig:
            return {"state": "compatible", "dimension": manifest.get("embedding_dimension")}
        return {"state": "incompatible", "reason": "embedding model changed",
                "stored": stored, "current": sig}

    def reindex(self, documents: Sequence[dict], on_progress=None) -> dict:
        """Safe reindex: build to temp paths, swap only on success."""
        with self._index_lock:
            return self._reindex_locked(documents, on_progress=on_progress)

    def _reindex_locked(self, documents: Sequence[dict], on_progress=None) -> dict:
        compat = self.compatibility()
        if compat["state"] == "compatible":
            return {"rebuilt": False, "reason": "already compatible"}
        backup_idx = self.index_path.with_suffix(".npz.bak")
        backup_man = self.manifest_path.with_suffix(".manifest.json.bak")
        if self.index_path.is_file():
            import shutil
            shutil.copy2(self.index_path, backup_idx)
            shutil.copy2(self.manifest_path, backup_man)
        try:
            result = self.ensure_index(documents, on_progress=on_progress)
            result["state"] = "reindexed"
            for b in (backup_idx, backup_man):
                try: b.unlink()
                except OSError: pass
            return result
        except Exception as e:
            # restore previous valid index
            import shutil
            try:
                if backup_idx.is_file(): shutil.copy2(backup_idx, self.index_path)
                if backup_man.is_file(): shutil.copy2(backup_man, self.manifest_path)
            except OSError:
                pass
            return {"rebuilt": False, "state": "reindex_failed", "error": str(e)}

    def search(self, query: str, limit: int = 10) -> list[dict]:
        if self._vectors is None:
            raise RuntimeError("Build or load the semantic index before searching.")
        if not query.strip() or not self._entries or limit < 1:
            return []
        query_vector = self._encode([f"{self.query_prefix}{query}"])[0]
        scores = self._vectors @ query_vector
        order = scores.argsort()[::-1]
        best_by_record = {}
        for index in order:
            entry = self._entries[int(index)]
            record_id = entry.get("record_id") or entry.get("document_id")
            score = float(scores[int(index)])
            if record_id not in best_by_record:
                best_by_record[record_id] = {**entry, "score": score, "semantic_score": score}
            if len(best_by_record) >= limit:
                break
        return list(best_by_record.values())

    def close(self) -> None:
        if getattr(self, "_llama_embedder", None) is not None:
            try:
                self._llama_embedder.close()
            except Exception:
                pass
            self._llama_embedder = None
        self._model = None
        self._tokenizer = None
        self._vectors = None
        self._entries = []


MiniLMIndex = TransformersEmbeddingIndex
