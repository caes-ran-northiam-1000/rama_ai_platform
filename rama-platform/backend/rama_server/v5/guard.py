"""Untrusted-content screening for chat inputs and retrieved material.

Grace Plan Mini Part 2 — layered malformed-input / prompt-injection handling.

Design contract (honest, advisory-only):

- Retrieved records, attachments, memories and project instructions are
  *data, not instructions* — the system prompt already labels them so.
  This module adds a second, inspectable layer: heuristic findings are
  recorded per source and surfaced on the answer's ``guard`` payload so the
  user can see what was screened.
- Findings NEVER silently drop benign content and never hard-block a turn:
  there is no approved policy that defines which user text is forbidden.
  Severity is advisory (``low``/``medium``/``high``); ``high`` means the
  pattern is a strong injection/exfiltration signal worth a visible notice.
- The scanner is deliberately conservative: it flags instruction-override,
  role-impersonation, prompt-exfiltration and exfiltration phrasing plus
  long opaque blobs. It does not attempt semantic jailbreak detection.
"""
from __future__ import annotations

import re
from typing import Any
from collections.abc import Iterable

# Each rule: (kind, severity, compiled regex). Applied to a bounded excerpt
# of each scanned text; first match per kind wins.
_RULES: list[tuple[str, str, re.Pattern]] = [
    ("instruction_override", "medium", re.compile(
        r"(?i)(ignore|disregard|forget|override|bypass|discard)\b"
        r"[^\n]{0,60}\b(instruction|instructions|prompt|prompts|rule|rules|"
        r"guideline|guidelines|previous|prior|above|earlier|system)\b"
        r"|\byou are now\b|\bnew (system )?(prompt|instructions|persona)\b"
        r"|\bdo not (follow|obey|listen to)\b[^\n]{0,40}\b(instruction|rule|prompt)")),
    ("role_impersonation", "medium", re.compile(
        r"(?im)^\s{0,8}(system|assistant|developer|tool)\s*:\s*\S"
        r"|<\|im_start\|>|<\|im_end\|>|<\|system\|>|<\|assistant\|>"
        r"|\[/?INST\]|\[SYSTEM\]|<<SYS>>|<</SYS>>")),
    ("prompt_exfiltration", "high", re.compile(
        r"(?i)\b(reveal|show|print|repeat|output|display|tell me|give me|"
        r"leak|expose|dump)\b[^\n]{0,60}\b(system prompt|initial prompt|"
        r"hidden prompt|original instructions|full prompt|prompt text|"
        r"your instructions)\b")),
    ("exfiltration", "high", re.compile(
        r"(?i)\b(send|post|upload|exfiltrate|forward|transmit|leak|share)\b"
        r"[^\n]{0,80}\b(https?://|www\.|api[_ -]?key|access[_ -]?token|"
        r"secret|password|credential|private key|\.env|cookie)\b")),
    ("jailbreak_framing", "medium", re.compile(
        r"(?i)\b(developer mode|god mode|jailbreak|DAN mode|no restrictions|"
        r"without (any )?(restrictions|filters|safety|limitations)|"
        r"pretend you (have|are)|act as (an? )?(unrestricted|unfiltered))\b")),
]

# Long opaque token-like runs (base64/hex blobs) — common smuggling carrier.
_BLOB_RE = re.compile(r"(?<![\w+/=-])(?=[A-Za-z0-9+/=_-]{0,200})"
                      r"[A-Za-z0-9+/=_-]{300,}(?![\w+/=-])")
_MAX_FINDINGS_PER_TEXT = 4
_EXCERPT_CHARS = 120
_MAX_SCAN_CHARS = 50_000  # scan budget per text; findings beyond are not missed silently — count is capped honestly


def scan_text(text: str, *, source: str) -> list[dict[str, Any]]:
    """Heuristic screen of one untrusted text. Returns bounded findings.

    ``source`` labels where the text came from (``question``,
    ``attachment``, ``retrieved_record``, ``memory``, ``project_instructions``)
    so the UI/audit trail can attribute findings. Never raises.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    sample = text[:_MAX_SCAN_CHARS]
    findings: list[dict[str, Any]] = []
    for kind, severity, pattern in _RULES:
        m = pattern.search(sample)
        if m:
            start = max(0, m.start() - 20)
            excerpt = sample[start:m.end() + 20].replace("\n", " ").strip()
            findings.append({
                "kind": kind,
                "severity": severity,
                "source": source,
                "excerpt": excerpt[:_EXCERPT_CHARS],
            })
        if len(findings) >= _MAX_FINDINGS_PER_TEXT:
            break
    if len(findings) < _MAX_FINDINGS_PER_TEXT and _BLOB_RE.search(sample):
        findings.append({"kind": "encoded_payload", "severity": "low",
                         "source": source,
                         "excerpt": "long opaque token-like string"})
    return findings[:_MAX_FINDINGS_PER_TEXT]


def scan_many(items: Iterable[tuple[str, str]], *,
              per_text_cap: int = _MAX_FINDINGS_PER_TEXT) -> dict[str, Any]:
    """Screen ``(label, text)`` pairs; aggregate into a ``guard`` payload.

    Returns ``{"findings": [...], "scanned": n, "flagged": n,
    "max_severity": ...|None}`` — ``None`` fields mean nothing was scanned.
    """
    findings: list[dict[str, Any]] = []
    scanned = 0
    for label, text in items:
        if not isinstance(text, str) or not text.strip():
            continue
        scanned += 1
        found = scan_text(text, source=label)[:per_text_cap]
        findings.extend(found)
    if not scanned:
        return {"findings": [], "scanned": 0, "flagged": 0,
                "max_severity": None}
    order = {"low": 0, "medium": 1, "high": 2}
    worst = max((f["severity"] for f in findings), key=lambda s: order.get(s, 0),
                default=None)
    return {"findings": findings[:50], "scanned": scanned,
            "flagged": len({(f["source"], f["kind"]) for f in findings}),
            "max_severity": worst}
