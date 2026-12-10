"""V5 personal-context package — Phase 8 (WP-20).

Scoped memory/context with explicit-vs-inferred authority, mandatory
scope, confirmation gating and supersession — see ``model.py`` for the
contract and ``service.py`` for the store. Blueprint:
``docs/v5/RAMA_V5_PHASE_8_LEARNING_PERSONALIZATION_IDEA_DISCOVERY_BLUEPRINT.md``.
"""
from .model import (SCHEMA_VERSION, ContextKind, ContextScope, ContextSource,
                    EpistemicStatus, ItemStatus, authority_of, is_retrievable,
                    prompt_lines, rank_key, scope_specificity)
from .orchestration import ContextOrchestrator, estimate_tokens
from .service import (ContextAccessError, ContextNotFoundError,
                      ContextService)

__all__ = [
    "SCHEMA_VERSION",
    "ContextAccessError", "ContextKind", "ContextNotFoundError",
    "ContextOrchestrator", "ContextScope", "ContextService",
    "ContextSource", "EpistemicStatus", "ItemStatus", "authority_of",
    "estimate_tokens", "is_retrievable", "prompt_lines", "rank_key",
    "scope_specificity",
]
