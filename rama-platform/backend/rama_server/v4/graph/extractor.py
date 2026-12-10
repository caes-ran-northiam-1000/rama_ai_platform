"""Heuristic v1 entity/relation extraction for the knowledge graph.

Pure functions — no I/O. The output is *proposals*: every produced node/edge
carries provenance so extraction stays reviewable, reversible and explainable
(master_v4 §13.4).

Extraction rules (v1):

- **Quoted spans** (``"..."`` / ``'...'``)          → ``concept`` nodes.
- **Capitalized spans** (incl. internal connectors
  like "of"/"the"/"and")                            → ``entity`` nodes.
- **Corpus terms** (chunk titles/headings passed as
  ``known_terms``)                                  → ``concept`` nodes.
- **Co-occurrence** within one document/chunk       → ``co_occurs_with``
  edges, weight = number of shared documents.
- **Citation/evidence links** are *not* extracted here — ``bridge.py`` maps
  ``v4_evidence_links`` / ``v4_web_claim_links`` rows onto graph edges with
  their original ``evidence_link_id`` preserved.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any
from collections.abc import Iterable, Mapping, Sequence

from .schema import dumps_json

# ---------------------------------------------------------------------------
# token helpers
# ---------------------------------------------------------------------------

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9'’\-]*", re.UNICODE)
_QUOTED = re.compile(r"[\"“]([^\"”\n]{2,120})[\"”]|[‘']([^'’\n]{2,120})[’']")
_WS = re.compile(r"\s+")

#: Capitalized-span connectors allowed *inside* a multi-word entity.
_CONNECTORS = frozenset({
    "of", "the", "and", "for", "in", "on", "at", "to", "de", "la", "le",
    "der", "die", "das", "van", "von", "du", "des", "del", "y", "e",
})

#: Single capitalized tokens too generic to be entities on their own.
_STOP_SINGLE = frozenset({
    "I", "A", "An", "The", "This", "That", "These", "Those", "It", "He",
    "She", "They", "We", "You", "But", "And", "Or", "If", "When", "While",
    "After", "Before", "However", "Therefore", "Moreover", "Furthermore",
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December", "Monday", "Tuesday",
    "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
})

_MIN_LABEL_LEN = 2
_MAX_LABEL_LEN = 160


def slugify(label: str) -> str:
    """Stable node-id suffix for a label (lowercase, ascii-ish, bounded)."""
    text = _WS.sub("-", (label or "").strip().lower())
    text = re.sub(r"[^a-z0-9\-]+", "-", text, flags=re.UNICODE)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text[:80] or "unnamed"


def node_id_for(kind: str, label: str) -> str:
    """Deterministic node id: ``<type>:<slug>``.

    Deterministic ids are what make re-extraction idempotent — the same
    surface form always resolves to the same node, and aliases absorb
    spelling variants.
    """
    return f"{kind}:{slugify(label)}"


# ---------------------------------------------------------------------------
# entity extraction
# ---------------------------------------------------------------------------

def _clean_label(raw: str) -> str:
    label = _WS.sub(" ", (raw or "").strip(" \t\"'“”‘’()[]{}.,;:!?"))
    # drop leading articles/connectors ("The Melbourne Institute" →
    # "Melbourne Institute"); keep at least one token
    parts = label.split()
    while len(parts) > 1 and parts[0].lower() in (
            _CONNECTORS | {"the", "a", "an"}):
        parts.pop(0)
    return " ".join(parts)[:_MAX_LABEL_LEN]


def _iter_capitalized_spans(text: str) -> Iterable[str]:
    """Yield candidate capitalized spans (single words + multi-word runs)."""
    tokens = list(_WORD.finditer(text))
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        word = tok.group(0)
        if not word[:1].isupper():
            i += 1
            continue
        # extend while following tokens are capitalized or connectors
        parts = [word]
        j = i + 1
        while j < n:
            nxt = tokens[j].group(0)
            if nxt[:1].isupper():
                parts.append(nxt)
                j += 1
            elif nxt.lower() in _CONNECTORS and j + 1 < n \
                    and tokens[j + 1].group(0)[:1].isupper():
                parts.append(nxt)
                parts.append(tokens[j + 1].group(0))
                j += 2
            else:
                break
        span = _clean_label(" ".join(parts))
        if len(span) >= _MIN_LABEL_LEN:
            yield span
        i = max(j, i + 1)


def extract_mentions(text: str,
                     known_terms: Sequence[str] | None = None
                     ) -> list[dict[str, str]]:
    """Extract ``{label, kind}`` mentions from free text.

    ``kind`` is ``entity`` (capitalized spans) or ``concept`` (quoted spans
    and corpus terms). Results are deduplicated by normalized label, first
    occurrence wins; longer labels win over contained shorter ones for the
    same span.
    """
    text = text or ""
    found: dict[str, dict[str, str]] = {}

    def add(label: str, kind: str) -> None:
        label = _clean_label(label)
        if len(label) < _MIN_LABEL_LEN or len(label) > _MAX_LABEL_LEN:
            return
        key = label.lower()
        if key in found:
            # prefer 'entity' over 'concept' on ties? keep first-seen kind
            return
        found[key] = {"label": label, "kind": kind}

    # quoted spans → concepts
    for m in _QUOTED.finditer(text):
        add(m.group(1) or m.group(2) or "", "concept")

    # capitalized spans → entities
    for span in _iter_capitalized_spans(text):
        tokens = span.split()
        if len(tokens) == 1 and span in _STOP_SINGLE:
            continue
        add(span, "entity")

    # corpus terms (chunk titles/headings) → concepts, case-insensitive
    if known_terms:
        lowered = text.lower()
        for term in known_terms:
            term = _clean_label(str(term))
            if len(term) < _MIN_LABEL_LEN:
                continue
            if term.lower() in lowered:
                add(term, "concept")

    # drop single-token entity mentions that are substrings of a longer
    # extracted label (e.g. "United" inside "United Nations")
    labels = sorted(found.values(), key=lambda d: len(d["label"]),
                    reverse=True)
    kept: list[dict[str, str]] = []
    for item in labels:
        low = item["label"].lower()
        if item["kind"] == "entity" and " " not in item["label"] and any(
                low != other["label"].lower()
                and low in other["label"].lower()
                and " " in other["label"] for other in kept):
            continue
        kept.append(item)
    return kept


def extract_document_nodes(doc: Mapping[str, Any],
                           known_terms: Sequence[str] | None = None
                           ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Nodes+mentions for one document/chunk.

    ``doc`` keys: ``id`` (optional), ``title``/``heading`` (optional),
    ``text`` (required-ish). Returns ``(node_specs, mentions)`` where
    ``node_specs`` is a single ``source`` node for the document itself and
    ``mentions`` feed edge inference.
    """
    doc_id = str(doc.get("id") or doc.get("document_id") or "doc")
    title = _clean_label(str(doc.get("title") or doc.get("heading") or ""))
    text = str(doc.get("text") or "")
    corpus = [t for t in (known_terms or [])]
    if title:
        corpus = corpus + [title]
    mentions = extract_mentions(text, corpus)
    if title:
        mentions = extract_mentions(title, corpus) + mentions

    node = {
        "type": "source",
        "id": node_id_for("source", f"doc:{doc_id}"),
        "label": title or f"Document {doc_id}",
        "props": {"doc_id": doc_id,
                  "heading": doc.get("heading"),
                  "page": doc.get("page")},
    }
    return [node], mentions


# ---------------------------------------------------------------------------
# relation inference
# ---------------------------------------------------------------------------

def cooccurrence_edges(docs: Iterable[Mapping[str, Any]],
                       known_terms: Sequence[str] | None = None,
                       *,
                       min_weight: int = 1,
                       max_edges: int = 5000
                       ) -> list[dict[str, Any]]:
    """``co_occurs_with`` edges between entities/concepts sharing documents.

    ``docs``: iterable of ``{id, title?, text, workspace_id?}``. Each unique
    unordered mention pair inside one document contributes 1 to ``weight``.
    Returns edge spec dicts ready for ``GraphService.upsert_edge``:
    ``{src, dst, relation, weight, provenance}`` where ``src``/``dst`` are
    node ids and provenance records method + contributing document ids
    (bounded).
    """
    pair_docs: dict[tuple[str, str], list[str]] = defaultdict(list)
    pair_meta: dict[tuple[str, str], tuple[str, str]] = {}
    seen_pairs_per_doc: set[tuple[str, str, str]] = set()

    for doc in docs:
        doc_key = str(doc.get("id") or doc.get("document_id") or id(doc))
        _, mentions = extract_document_nodes(doc, known_terms)
        # node ids for mentions
        ids = []
        for m in mentions:
            kind = "concept" if m["kind"] == "concept" else "entity"
            nid = node_id_for(kind, m["label"])
            ids.append((nid, kind, m["label"]))
        # unique pairs per document
        uniq = sorted({(a[0], b[0]) for a in ids for b in ids if a[0] != b[0]})
        labels = {nid: (kind, label) for nid, kind, label in ids}
        for a, b in uniq:
            lo, hi = (a, b) if a < b else (b, a)
            key = (lo, hi, doc_key)
            if key in seen_pairs_per_doc:
                continue
            seen_pairs_per_doc.add(key)
            pair = (lo, hi)
            pair_docs[pair].append(doc_key)
            pair_meta.setdefault(pair, (labels[lo][1], labels[hi][1]))

    edges: list[dict[str, Any]] = []
    ranked = sorted(pair_docs.items(), key=lambda kv: -len(kv[1]))
    for (src, dst), doc_ids in ranked[:max_edges]:
        if len(doc_ids) < min_weight:
            continue
        edges.append({
            "src": src,
            "dst": dst,
            "relation": "co_occurs_with",
            "weight": float(len(doc_ids)),
            "provenance": {
                "method": "cooccurrence_v1",
                "documents": doc_ids[:25],
                "document_count": len(doc_ids),
            },
        })
    return edges


def evidence_relation_to_graph(relation: str) -> str:
    """Map ``v4_evidence_links.relation`` onto graph relation vocabulary."""
    return {
        "supports": "supports",
        "refutes": "contradicts",
        "qualifies": "qualifies",
        "mentions": "mentions",
    }.get(str(relation or "").lower(), "relates_to")


def claim_edge_specs(claim_node_id: str,
                     extracted: Sequence[Mapping[str, str]],
                     *,
                     workspace_id: str | None = None
                     ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Nodes+edges linking a claim node to its extracted mentions.

    Each mention becomes ``claim -mentions-> entity|concept`` (the claim
    *mentions* the entity). Returns ``(node_specs, edge_specs)``.
    """
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    for m in extracted:
        kind = "concept" if m.get("kind") == "concept" else "entity"
        label = _clean_label(str(m.get("label") or ""))
        if not label:
            continue
        nid = node_id_for(kind, label)
        nodes.append({
            "type": kind,
            "id": nid,
            "label": label,
            "props": {"extracted_from": "claim_text"},
            "workspace_id": workspace_id,
            "aliases": [label],
        })
        edges.append({
            "src": claim_node_id,
            "dst": nid,
            "relation": "mentions",
            "weight": 1.0,
            "provenance": {"method": "claim_entity_extraction_v1",
                           "label": label},
        })
    return nodes, edges


def edge_spec_json(edge: Mapping[str, Any]) -> str:
    return dumps_json(edge.get("provenance") or {})
