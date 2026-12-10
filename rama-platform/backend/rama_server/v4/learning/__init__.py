"""v4 learning environments: curriculum paths, domain packs, study sessions.

Slice of the "Personal Knowledge Curriculum / Learning Studio" addition
(``docs/v4/packages/master_v4/16_ROADMAP/ADDITION_REGISTER.md``, V4.x) plus
domain-pack support per ``additional_resources/06_RESEARCH_DOMAIN_PACKS``.

Public API:

- :class:`CurriculumService` — build learning paths from knowledge
  collections + web sources (topic→prereq graph → sequenced read/doc/
  exercise/checkpoint modules) with per-user progress tracking.
- :class:`DomainPackService` — validate/register/resolve domain-pack
  manifests (collection filters + module templates + eval hints); ships
  three blueprint-derived built-ins.
- :class:`StudySession` — spaced-repetition-lite flashcard decks generated
  from claims/evidence, SM-2-lite review scheduling and mastery metrics.

All services are actor-first and share ``data/v4_learning.sqlite3``
(disjoint table prefixes ``lc_*`` / ``lp_*`` / ``ls_*``).
"""
from ._common import LearningService, actor_id, new_id, utcnow
from .curriculum import (
    CurriculumAccessError,
    CurriculumError,
    CurriculumService,
    PathNotFoundError,
)
from .domainpacks import (
    DomainPackError,
    DomainPackService,
    PackNotFoundError,
    PackValidationError,
    builtin_pack_specs,
)
from .study import (
    CardNotFoundError,
    DeckNotFoundError,
    StudyError,
    StudySession,
)

__all__ = [
    "CardNotFoundError",
    "CurriculumAccessError",
    "CurriculumError",
    "CurriculumService",
    "DeckNotFoundError",
    "DomainPackError",
    "DomainPackService",
    "LearningService",
    "PackNotFoundError",
    "PackValidationError",
    "PathNotFoundError",
    "StudyError",
    "StudySession",
    "actor_id",
    "builtin_pack_specs",
    "new_id",
    "utcnow",
]
