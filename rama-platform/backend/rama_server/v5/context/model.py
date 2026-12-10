"""V5 personal-context model — Phase 8 (WP-20).

Implements the blueprint's personal-context contract
(``docs/v5/RAMA_V5_PHASE_8_LEARNING_PERSONALIZATION_IDEA_DISCOVERY_BLUEPRINT.md``):

- Four mandatory scopes: ``session`` < ``conversation`` < ``project`` < ``user``
  (narrowest scope that satisfies the task wins at retrieval time).
- Four kinds: ``explicit_preference`` | ``inferred_pattern`` | ``fact`` |
  ``commitment``.
- Epistemic status is SEPARATE from lifecycle status: an item can be
  ``system_inferred`` forever — user confirmation changes ``status`` and
  ``last_confirmed_at``, never the fact that it *is* an inference
  (blueprint §3.3: "Do not present an inferred or stale item as a direct
  user statement").
- Authority order for retrieval (§2.3): explicit user-stated material
  outranks everything; inferred patterns carry the lowest authority and
  are always labelled.

Storage rows are plain dicts (same convention as ``v4/memory/service.py``);
this module holds only the typed vocabulary + ranking/prompt helpers.
"""
from __future__ import annotations

from enum import Enum
from typing import Any
from collections.abc import Iterable, Mapping

SCHEMA_VERSION = "v5.context/1"


class ContextScope(str, Enum):
    SESSION = "session"
    CONVERSATION = "conversation"
    PROJECT = "project"
    USER = "user"


class ContextKind(str, Enum):
    EXPLICIT_PREFERENCE = "explicit_preference"
    INFERRED_PATTERN = "inferred_pattern"
    FACT = "fact"
    COMMITMENT = "commitment"


class ContextSource(str, Enum):
    """How the item was captured (provenance of the *write*, §3.2)."""
    USER_STATEMENT = "user_statement"      # user said it
    USER_ACTION = "user_action"            # observed user behaviour they did
    SYSTEM_OBSERVATION = "system_observation"  # system observed, not inferred
    SYSTEM_INFERENCE = "system_inference"  # model/system inferred
    IMPORT = "import"                      # bulk/user import
    LEGACY = "legacy"                      # migrated from an older store


class EpistemicStatus(str, Enum):
    """Blueprint §3.3 labels — origin/standing, NOT lifecycle."""
    USER_STATED = "user_stated"
    USER_CONFIRMED = "user_confirmed"
    SYSTEM_OBSERVED = "system_observed"
    SYSTEM_INFERRED = "system_inferred"
    USER_CORRECTED = "user_corrected"
    DISPUTED = "disputed"


class ItemStatus(str, Enum):
    """Lifecycle state."""
    ACTIVE = "active"            # retrievable, authoritative per its kind
    PROPOSED = "proposed"        # awaiting user confirmation (inference gate)
    SUPERSEDED = "superseded"    # replaced by a newer item (kept for audit)
    REJECTED = "rejected"        # user declined the proposal
    EXPIRED = "expired"          # past expires_at
    DELETED = "deleted"          # soft-delete marker (row normally removed)


#: Sources that may create an ACTIVE item directly — anything else lands
#: PROPOSED so untrusted/inferred material can never silently become
#: durable instruction (blueprint §4.1/§4.5, "no silent belief formation").
DIRECT_ACTIVE_SOURCES = frozenset({
    ContextSource.USER_STATEMENT, ContextSource.USER_ACTION,
})

#: Sources that always require user confirmation before retrieval.
PROPOSAL_SOURCES = frozenset({
    ContextSource.SYSTEM_OBSERVATION, ContextSource.SYSTEM_INFERENCE,
    ContextSource.IMPORT, ContextSource.LEGACY,
})

#: Authority rank — higher wins when scopes tie (blueprint §2.3, adapted to
#: the four WP-20 kinds; recent-interaction context is handled by callers
#: passing transient items through a separate channel, not this store).
KIND_AUTHORITY: dict[ContextKind, int] = {
    ContextKind.EXPLICIT_PREFERENCE: 40,
    ContextKind.COMMITMENT: 30,
    ContextKind.FACT: 30,
    ContextKind.INFERRED_PATTERN: 10,
}

#: Scope specificity — narrower scope ranks above broader when both apply
#: (blueprint §2.4: "use the narrowest scope that satisfies the current task").
SCOPE_SPECIFICITY: dict[ContextScope, int] = {
    ContextScope.SESSION: 40,
    ContextScope.CONVERSATION: 30,
    ContextScope.PROJECT: 20,
    ContextScope.USER: 10,
}

#: Inferred patterns decay: without an explicit expires_at they get this
#: default TTL so stale observations lose influence (§3.5).
DEFAULT_INFERRED_TTL_SECONDS = 30 * 24 * 3600  # 30 days

#: Epistemic forced by source class when the caller does not override.
SOURCE_TO_EPISTEMIC: dict[ContextSource, EpistemicStatus] = {
    ContextSource.USER_STATEMENT: EpistemicStatus.USER_STATED,
    ContextSource.USER_ACTION: EpistemicStatus.USER_STATED,
    ContextSource.SYSTEM_OBSERVATION: EpistemicStatus.SYSTEM_OBSERVED,
    ContextSource.SYSTEM_INFERENCE: EpistemicStatus.SYSTEM_INFERRED,
    ContextSource.IMPORT: EpistemicStatus.SYSTEM_OBSERVED,
    ContextSource.LEGACY: EpistemicStatus.SYSTEM_OBSERVED,
}


def authority_of(item: Mapping[str, Any]) -> int:
    """Authority score for ranking (kind rank; inferred never outranks
    explicit regardless of confidence — §3.4 confidence ≠ authority)."""
    try:
        kind = ContextKind(item.get("kind"))
    except ValueError:
        kind = ContextKind.INFERRED_PATTERN
    return KIND_AUTHORITY[kind]


def scope_specificity(scope: str) -> int:
    try:
        return SCOPE_SPECIFICITY[ContextScope(scope)]
    except ValueError:
        return 0


def is_retrievable(item: Mapping[str, Any], *,
                   include_proposed: bool = False,
                   include_disputed: bool = False,
                   now_iso: str | None = None) -> bool:
    """Single-item gate used by ``retrieve`` and ``prompt_lines``.

    Excludes superseded/rejected/expired/deleted always; proposed items
    only when explicitly requested; disputed only when requested.
    """
    status = item.get("status")
    if status in (ItemStatus.SUPERSEDED.value, ItemStatus.REJECTED.value,
                  ItemStatus.EXPIRED.value, ItemStatus.DELETED.value):
        return False
    if status == ItemStatus.PROPOSED.value and not include_proposed:
        return False
    if item.get("epistemic") == EpistemicStatus.DISPUTED.value \
            and not include_disputed:
        return False
    expires = item.get("expires_at")
    if expires and now_iso and expires <= now_iso:
        return False
    return True


def rank_key(item: Mapping[str, Any]) -> tuple:
    """Ranking tuple for ``sorted(..., reverse=True)``: kind authority desc,
    scope specificity desc, freshness desc (ISO timestamps sort
    lexicographically), confidence desc, id desc (stable tiebreak)."""
    conf = item.get("confidence")
    return (
        authority_of(item),
        scope_specificity(str(item.get("scope") or "")),
        str(item.get("updated_at") or ""),
        float(conf) if isinstance(conf, (int, float)) else -1.0,
        str(item.get("context_id") or item.get("id") or ""),
    )


def _label(item: Mapping[str, Any]) -> str:
    """Human/LLM-facing epistemic label — inferred material is ALWAYS
    labelled so it can never be mistaken for a user statement (§3.3)."""
    kind = str(item.get("kind") or "")
    epistemic = str(item.get("epistemic") or "")
    status = str(item.get("status") or "")
    scope = str(item.get("scope") or "")
    if kind == ContextKind.INFERRED_PATTERN.value:
        conf = item.get("confidence")
        conf_txt = f", confidence {conf:.2f}" if isinstance(conf, (int, float)) else ""
        if status == ItemStatus.PROPOSED.value:
            return (f"[UNCONFIRMED INFERENCE{conf_txt} — user has not "
                    f"confirmed; do not treat as instruction or fact]")
        return f"[inferred pattern{conf_txt} — observed, not user-stated]"
    if epistemic == EpistemicStatus.USER_CORRECTED.value:
        return "[user-corrected]"
    if epistemic == EpistemicStatus.DISPUTED.value:
        return "[DISPUTED by user]"
    if kind == ContextKind.EXPLICIT_PREFERENCE.value:
        return f"[explicit user preference, scope={scope}]"
    if kind == ContextKind.COMMITMENT.value:
        return f"[user commitment, scope={scope}]"
    return f"[user-stated fact, scope={scope}]"


def prompt_lines(items: Iterable[Mapping[str, Any]], *,
                 max_chars: int = 500) -> list[str]:
    """Render retrievable context items as labelled prompt lines.

    This is the minimality + labelling seam (§5.2 steps 7–8): callers pass
    ONLY the output of ``ContextService.retrieve``; every line carries its
    epistemic label so inferred material can never silently become an
    instruction.
    """
    lines: list[str] = []
    for it in items:
        content = str(it.get("content") or "").strip()
        if not content:
            continue
        label = _label(it)
        lines.append(f"- {label} {content[:max_chars]}")
    return lines
