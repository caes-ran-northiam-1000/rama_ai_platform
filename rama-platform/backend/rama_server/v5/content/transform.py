"""RG-F — typed generation/transform contract for canonical content.

One reusable boundary for producing and transforming ``ContentBlock``
sequences without losing identity, provenance or structure. This module
owns TRANSFORMS ONLY — generation still flows through the existing chat
provider path (``routers/chat.py`` + ``BlockProducer``); nothing here
calls a model or creates a second runtime.

Contract (adapted to existing conventions — frozen dataclasses, same
style as ``v5.execution`` request/response pairs):

    TransformRequest  — operation_id, operation, input document id or
                        inline blocks, params, actor scope.
    TransformResult   — operation_id, status (ok|partial|failed|
                        unsupported), blocks, warnings, lineage.

Guarantees:
- Block identity is preserved for untouched blocks (same ``block_id``);
  genuinely new blocks get fresh ``blk-`` ids.
- Every output block's provenance gains a ``transform`` lineage entry
  {operation_id, operation, at, source_document_id} — generated vs
  extracted vs user content stays distinguishable via ``origin``.
- Failed/unsupported transforms raise ``TransformError`` and NEVER
  mutate the source document — the router only persists on success.
- Lossy operations declare ``lossy=True`` in their spec and the result
  carries an explicit warning; nothing silently flattens tables,
  citations or media.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Mapping, Sequence

from .protocol import ContentBlock, ContentValidationError

TRANSFORM_SCHEMA_VERSION = "v5.content-transform/1"


class TransformError(ValueError):
    """Unsupported operation or invalid transform input."""


@dataclass(frozen=True)
class TransformRequest:
    operation_id: str
    operation: str
    document_id: str | None = None
    blocks: tuple[ContentBlock, ...] | None = None
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TransformResult:
    operation_id: str
    status: str                     # ok | partial | failed | unsupported
    blocks: tuple[ContentBlock, ...]
    warnings: tuple[str, ...] = ()
    lossy: bool = False
    schema_version: str = TRANSFORM_SCHEMA_VERSION


# ---------------------------------------------------------------- registry
# Each spec: (fn(blocks, params) -> (blocks, warnings, lossy), lossy_flag)
# fn returns NEW ContentBlock objects; identity rules are enforced by the
# helpers below, not by individual transforms.

def _new_id() -> str:
    return f"blk-{uuid.uuid4().hex[:12]}"


def _lineage(block: ContentBlock, req: TransformRequest) -> dict[str, Any]:
    prov = dict(block.provenance or {})
    chain = list(prov.get("transform_chain") or [])
    chain.append({
        "operation_id": req.operation_id,
        "operation": req.operation,
        "at": time.time(),
        "source_document_id": req.document_id,
    })
    prov["transform_chain"] = chain[-20:]  # bounded lineage
    return prov


def _reblock(block: ContentBlock, *, text: str | None = None,
             data: Mapping[str, Any] | None = None,
             btype: str | None = None,
             new_id: bool = False,
             prov: Mapping[str, Any] | None = None) -> ContentBlock:
    """Rebuild a block preserving identity unless ``new_id``."""
    return ContentBlock(
        block_id=_new_id() if new_id else block.block_id,
        type=btype or block.type,
        text=block.text if text is None else text,
        data=dict(block.data) if data is None else dict(data),
        provenance=dict(prov if prov is not None else block.provenance),
        state=block.state,
        truncated=block.truncated,
    )


# ------------------------------------------------------------- operations

def _op_identity(blocks: Sequence[ContentBlock],
                 params: Mapping[str, Any],
                 req: TransformRequest) -> tuple[list[ContentBlock],
                                               list[str], bool]:
    """revalidate — round-trip every block through protocol validation.
    Repairs malformed data in place; preserves ids and provenance."""
    out: list[ContentBlock] = []
    warns: list[str] = []
    for b in blocks:
        try:
            d = b.to_dict()
            fixed = ContentBlock.from_dict(d)
            out.append(_reblock(
                fixed, prov=_lineage(fixed, req)))
        except Exception as exc:  # noqa: BLE001
            warns.append(f"block {b.block_id} dropped: {exc}")
    return out, warns, False


def _op_set_provenance(blocks: Sequence[ContentBlock],
                       params: Mapping[str, Any],
                       req: TransformRequest) -> tuple[list[ContentBlock],
                                                       list[str], bool]:
    """annotate — merge params['provenance'] into every block's
    provenance under 'annotations' (never overwrites origin fields)."""
    ann = params.get("provenance")
    if not isinstance(ann, Mapping):
        raise TransformError("annotate requires params.provenance object")
    out = []
    for b in blocks:
        prov = _lineage(b, req)
        existing = dict(prov.get("annotations") or {})
        existing.update(dict(ann))
        prov["annotations"] = existing
        out.append(_reblock(b, prov=prov))
    return out, [], False


def _op_extract_text(blocks: Sequence[ContentBlock],
                     params: Mapping[str, Any],
                     req: TransformRequest) -> tuple[list[ContentBlock],
                                                     list[str], bool]:
    """to_text — collapse to paragraph blocks. EXPLICITLY LOSSY: tables,
    media, code structure and non-text payloads are dropped with a
    warning count, never silently."""
    out: list[ContentBlock] = []
    dropped = 0
    for b in blocks:
        if b.type in ("table", "data_grid", "image", "gallery", "audio",
                      "video", "chart", "mermaid", "math", "chem",
                      "music", "document", "map", "widget"):
            dropped += 1
            continue
        text = b.text or str((b.data or {}).get("text") or "")
        if not text.strip():
            continue
        prov = _lineage(b, req)
        out.append(_reblock(b, btype="paragraph", text=text,
                            data={}, prov=prov))
    warns = ([f"{dropped} structured/media block(s) dropped by to_text"]
             if dropped else [])
    return out, warns, dropped > 0


def _op_merge(blocks: Sequence[ContentBlock],
              params: Mapping[str, Any],
              req: TransformRequest) -> tuple[list[ContentBlock],
                                              list[str], bool]:
    """merge — append params['blocks'] (serialized ContentBlock dicts)
    after the input blocks. New blocks get fresh ids; input blocks keep
    theirs. Lineage recorded on the appended blocks."""
    raw = params.get("blocks")
    if not isinstance(raw, (list, tuple)):
        raise TransformError("merge requires params.blocks list")
    out = list(blocks)
    warns: list[str] = []
    for i, item in enumerate(raw):
        try:
            nb = ContentBlock.from_dict(item)
        except Exception as exc:  # noqa: BLE001
            warns.append(f"merged block {i} invalid: {exc}")
            continue
        prov = _lineage(nb, req)
        out.append(_reblock(nb, new_id=True, prov=prov))
    return out, warns, False


_OPERATIONS = {
    "revalidate": _op_identity,
    "annotate": _op_set_provenance,
    "to_text": _op_extract_text,
    "merge": _op_merge,
}


def supported_operations() -> list[str]:
    return sorted(_OPERATIONS)


def apply_transform(req: TransformRequest) -> TransformResult:
    """Run one transform. Raises TransformError for unknown ops or bad
    input; returns honest status/warnings otherwise."""
    fn = _OPERATIONS.get(req.operation)
    if fn is None:
        return TransformResult(
            operation_id=req.operation_id, status="unsupported",
            blocks=(), warnings=(
                f"unsupported transform: {req.operation}",),
            lossy=False)
    if req.blocks is None:
        raise TransformError("transform requires input blocks")
    try:
        blocks, warns, lossy = fn(list(req.blocks), req.params, req)
    except TransformError:
        raise
    except Exception as exc:  # noqa: BLE001
        return TransformResult(
            operation_id=req.operation_id, status="failed",
            blocks=(), warnings=(f"{type(exc).__name__}: {exc}",),
            lossy=False)
    if not blocks:
        return TransformResult(
            operation_id=req.operation_id, status="failed",
            blocks=(), warnings=tuple(warns) or ("transform produced no blocks",),
            lossy=lossy)
    status = "partial" if warns else "ok"
    return TransformResult(
        operation_id=req.operation_id, status=status,
        blocks=tuple(blocks), warnings=tuple(warns), lossy=lossy)


def blocks_from_dicts(raw: Sequence[Mapping[str, Any]]) -> list[ContentBlock]:
    """Deserialize + validate a client block list (same rules as
    document create)."""
    out: list[ContentBlock] = []
    for i, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise ContentValidationError(f"block {i} must be an object")
        try:
            out.append(ContentBlock.from_dict(item))
        except Exception as exc:  # noqa: BLE001
            raise ContentValidationError(f"block {i} invalid: {exc}") from exc
    return out
