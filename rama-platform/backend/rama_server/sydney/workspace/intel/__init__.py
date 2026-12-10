"""Sydney Workspace research-intelligence overlay (Phase 3).

Compare / timeline / contradictions / findings endpoints. Heuristic-first:
only ``compare`` calls the LLM (via the shared ``WorkspaceRuntime._generate``
-> ``ModelManager.complete`` path); the rest are deterministic scans over
parsed documents, indexed chunks, and the project canvas.
"""
from .service import IntelService

__all__ = ["IntelService"]
