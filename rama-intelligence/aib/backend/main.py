"""Serve Rama Platform with the AIB dashboard as its web application."""
from __future__ import annotations

import sys
from pathlib import Path

AIB_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = AIB_ROOT.parents[1]
PLATFORM_BACKEND = REPO_ROOT / "rama-platform" / "backend"
sys.path.insert(0, str(PLATFORM_BACKEND))

from rama_server.app import create_app  # noqa: E402
from rama_server.settings import load_settings  # noqa: E402

settings = load_settings(project_root=REPO_ROOT)
# AIB observes the existing RAG store; it must not trigger a corpus re-import
# whenever the dashboard service is restarted.
app = create_app(settings, import_corpus=False, frontend_dist=AIB_ROOT / "frontend" / "dist")
