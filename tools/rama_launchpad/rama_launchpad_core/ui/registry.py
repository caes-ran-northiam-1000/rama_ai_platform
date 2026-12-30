"""Application registry for Rama Launchpad.

This module defines the app specifications for all launchable applications.
The get_apps() function takes dependencies (paths, URLs, env functions) to allow
for testing and flexibility.
"""
from __future__ import annotations
import os
import re
import shlex
from pathlib import Path
from typing import Callable

# kind: "app" (GUI subprocess) | "web" (app + browser) | "service" |
#       "terminal" | "daemonload" (model load/unload) | "link" (open only)


def get_apps(
    root: Path,
    py: str,
    engine_py: str,
    gui_py: str,
    platform_server: str,
    npm: str,
    backend_url: str,
    v5_frontend_url: str,
    v4_legacy_url: str,
    runtime_env: Callable[[], dict[str, str]],
    frontend_env: Callable[[], dict[str, str]],
    engine_python_problem: str | None = None,
    vision_config: dict[str, object] | None = None,
) -> list[dict]:
    """Build the app registry with injected dependencies.

    Args:
        root: Project root path
        py: Python executable path
        engine_py: Engine Python executable path
        gui_py: GUI Python executable path
        platform_server: Platform server executable path
        npm: npm executable path
        backend_url: Backend API URL
        v5_frontend_url: V5 frontend URL
        v4_legacy_url: V4 legacy URL
        runtime_env: Function that returns runtime environment variables
        frontend_env: Function that returns frontend environment variables

    Returns:
        List of app specification dictionaries
    """
    desktop = Path.home() / "Desktop" / "mariana"
    d = lambda name: str(desktop / name)                     # noqa: E731
    first_existing = lambda *c: next((str(p) for p in map(Path, c) if p.exists()), gui_py)  # noqa: E731
    apps = [
        # -- core runtime ---------------------------------------------------------
        {
            "key": "daemon", "name": "Runtime Daemon", "glyph": "●",
            "desc": "Shared rama-runtime daemon — owns the loaded model for "
                    "every client over the unix socket. Background service.",
            "kind": "service", "section": "Core Runtime",
            "cmd": [engine_py, "-m", "rama_slm.runtime_daemon"],
            "setup_problem": engine_python_problem,
            "external_stop": True,
        },
        {
            "key": "loadmodel", "name": "Model", "glyph": "◉",
            "desc": "Load or unload config.json's model "
                    "(default_model/default.gguf); local embeddings use "
                    "default_embedding_model/default.gguf.",
            "kind": "daemonload", "section": "Core Runtime",
        },
        *([{
            "key": "vision", "name": "Vision Model", "glyph": "◎",
            "desc": "Local image-understanding model. Starts before the backend "
                    "when enabled in config.",
            "kind": "service", "section": "Core Runtime",
            "cmd": [str(platform_server), "--root", str(root), "vision-serve"],
            "cwd": "rama-platform/backend",
            "env": {**runtime_env()},
            "probe": f"{str(vision_config['url']).rstrip('/')}/health",
            "process_pattern": (
                rf"llama-server.*--port(?:\s+|=){int(vision_config['port'])}\b"
            ),
            "setup_problem": vision_config.get("setup_problem"),
        }] if vision_config else []),
        {
            "key": "platform", "name": "Rama V5 Backend", "glyph": "◆",
            "desc": "Primary V5 API and services on :8798. The V5 frontend "
                    "connects here; launches from this checkout when not already up.",
            "kind": "service", "section": "Core Runtime",
            "cmd": [str(platform_server), "--root", str(root), "serve",
                    "--host", "127.0.0.1", "--port", "8798"],
            "cwd": "rama-platform/backend",
            "env": {**runtime_env()},
            "probe": f"{backend_url}/api/ready",
            "port": 8798,
            "depends_on": ["loadmodel"],
            "process_pattern": r"rama[-_]server.*serve.*--port(?:\s+|=)8798",
            "external_stop": True,
        },
        {
            "key": "frontend", "name": "Rama V5", "glyph": "◈",
            "desc": "Primary Rama web app on :5173. Its API requests go to the "
                    "V5 backend on :8798.",
            "kind": "web", "section": "Core Runtime",
            "cmd": [npm, "run", "dev", "--", "--host", "127.0.0.1",
                    "--port", "5173", "--strictPort"],
            "cwd": "rama-platform/frontend",
            "env": frontend_env(),
            "url": v5_frontend_url,
            "probe": v5_frontend_url,
            "port": 5173,
            "depends_on": ["platform"],
            "process_pattern": re.escape("frontend/node_modules/.bin/vite"),
            "external_stop": True,
        },
        {
            "key": "aib", "name": "AI Information Workbench", "glyph": "◎",
            "desc": "Live Rama RAG control plane — ingestion, schema, embeddings, "
                    "SQLite search, model health and request traces. Opens on :8799.",
            "kind": "web", "section": "Core Runtime",
            "cmd": [str(root / "rama-platform" / ".venv" / "bin" / "uvicorn"),
                    "backend.main:app", "--app-dir",
                    str(root / "archive" / "rama-intelligence" / "aib"), "--host", "127.0.0.1",
                    "--port", "8799"],
            "env": {**runtime_env(), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"},
            "url": "http://127.0.0.1:8799/",
            "port": 8799,
            "probe": "http://127.0.0.1:8799/api/health",
            "process_pattern": "backend.main:app.*--port 8799",
        },
        # -- applications ---------------------------------------------------------
        {
            "key": "rcs", "name": "Rama Coffee Shop", "glyph": "☕",
            "desc": "Desktop chat app (PySide6) — attaches to the shared daemon, "
                    "knowledge grounding, presets and schedules.",
            "kind": "app", "section": "Applications",
            "cmd": [py, "-m", "rama_coffee_shop.rcs"],
        },
        {
            "key": "monitor", "name": "Backend Manager", "glyph": "◫",
            "desc": "Platform console — live model/queue state, sessions, API "
                    "keys, requests, activity feed, kick/revoke, daemon control.",
            "kind": "app", "section": "Monitoring",
            "cmd": [py, "archive/legacy-rama/rama_backend_monitor/rama_backend_monitor.py"],
        },
        {
            "key": "masterlog", "name": "Master Log", "glyph": "≣",
            "desc": "Full-system log terminal — frontend (:5173) and backend "
                    "(:8798) live tails side by side; pause, export, clear, filter.",
            "kind": "app", "section": "Monitoring",
            "cmd": [py, "-m", "master_log_gui"],
            "cwd": "tools/master_log_gui",
            "probe": f"{backend_url}/api/health",
        },
        {
            "key": "rbsm", "name": "RBSM", "glyph": "▤",
            "desc": "Rama Backend Stats & Manager — unified admin console: "
                    "overview, requests+trace, sessions, keys, cost, quality, "
                    "alerts, deploy, audit.",
            "kind": "app", "section": "Monitoring",
            "cmd": [py, "-m", "rbsm"],
            "cwd": "tools/rbsm",
            "probe": f"{backend_url}/api/health",
        },
        {
            "key": "workbench", "name": "Data Workbench", "glyph": "▦",
            "desc": "Corpus curation studio — library, records, combine, "
                    "publish into the knowledge store.",
            "kind": "app", "section": "Applications",
            "cmd": [py, "-m", "rama_data_analysis.studio"],
            "cwd": "rama-data/rama_data_workbench",
            "env": {"PYTHONPATH": os.pathsep.join((str(root / "rama-engine"), str(root / "one_wireframe")))},
        },
        {
            "key": "tfcc", "name": "TFCC Studio", "glyph": "¶",
            "desc": "Text collection & cleaning studio (PySide6, Rashell "
                    "frame) — fetch YouTube/web/files, clean, cite, library, "
                    "batch, research desk and automation workspaces.",
            "kind": "app", "section": "Desktop",
            "cmd": [first_existing("/Library/Frameworks/Python.framework/Versions/3.15/bin/python3"),
                    "studio.py"],
            "cwd": d("TFCC"),
            "process_pattern": re.escape("studio.py"),
        },
        # -- desktop apps ---------------------------------------------------------
        {
            "key": "manas", "name": "Manas Notes 2026", "glyph": "✎",
            "desc": "Local-first notes/tasks/docs PWA — PySide6 launcher "
                    "(server :8787 + Vite :5180) with AI providers, wiki links "
                    "and task boards.",
            "kind": "app", "section": "Desktop",
            "cmd": [npm, "run", "launcher"],
            "cwd": d("manas_notes_web_platform"),
        },
        {
            "key": "b2ran", "name": "B2ran", "glyph": "∑",
            "desc": "Local-first Markdown notes workspace with an integrated "
                    "searchable, sortable note drawer and offline KaTeX preview.",
            "kind": "app", "section": "Desktop",
            "cmd": [gui_py, "notes_manas_gui.py"],
            "cwd": d("B2ran"),
            "process_pattern": re.escape("notes_manas_gui.py"),
        },
        {
            "key": "note-side-panel", "name": "NoteSidePanel Demo", "glyph": "▤",
            "desc": "Explore the modular PySide6 note drawer, including search, "
                    "filters, sorting, saved searches, drag-and-drop and undo.",
            "kind": "app", "section": "Desktop",
            "cmd": [first_existing(d("NoteSidePanel/.venv/bin/python")), "demo.py"],
            "cwd": d("NoteSidePanel"),
            "process_pattern": re.escape("NoteSidePanel/demo.py"),
        },
        {
            "key": "b2md", "name": "Books to Markdown", "glyph": "▤",
            "desc": "Desktop book conversion workspace for EPUB and PDF extraction.",
            "kind": "app", "section": "Desktop",
            "cmd": [gui_py, "books_to_md_gui.py"],
            "cwd": d("B2md"),
            "process_pattern": re.escape("books_to_md_gui.py"),
        },
        {
            "key": "conversation-kb", "name": "Conversation Knowledge", "glyph": "☷",
            "desc": "Conversation knowledge workbench for building searchable corpora.",
            "kind": "app", "section": "Desktop",
            "cmd": [gui_py, "conversation_knowledge_gui.py"],
            "cwd": d("c2m"),
            "process_pattern": re.escape("conversation_knowledge_gui.py"),
        },
        {
            "key": "book-to-markdown", "name": "Book to Markdown", "glyph": "▧",
            "desc": "EPUB/PDF to structured Markdown conversion project.",
            "kind": "app", "section": "Desktop",
            "cmd": [gui_py, "-m", "book_to_markdown.app.gui"],
            "cwd": d("book-to-markdown"),
            "env": {"PYTHONPATH": d("book-to-markdown/src")},
            "process_pattern": re.escape("book_to_markdown.app.gui"),
        },
        {
            "key": "icon-studio", "name": "Icon Studio", "glyph": "✦",
            "desc": "PySide6 icon design and export studio.",
            "kind": "app", "section": "Desktop",
            "cmd": [gui_py, "-m", "icon_studio"],
            "cwd": d("icon_studio"),
            "env": {"PYTHONPATH": d("icon_studio/src")},
            "process_pattern": re.escape("icon_studio"),
        },
        {
            "key": "sentiment", "name": "Sentiment Classifier", "glyph": "◐",
            "desc": "Rama AI sentiment GUI — contextual three-class analysis "
                    "with confidence, calibration and feature contributions.",
            "kind": "app", "section": "Applications",
            "cmd": [gui_py, "rama_sentiment_classifier.py", "--gui"],
            "cwd": "archive/legacy-rama/sentiment_classifier",
            "env": {"PYTHONPATH": os.pathsep.join((str(root / "archive" / "legacy-rama"), str(root / "one_wireframe")))},
        },
        # -- tools ----------------------------------------------------------------
        {
            "key": "rms", "name": "RMS", "glyph": "⌕",
            "desc": "RAG Management System (PySide6) — sign in to the shared "
                    "backend on :8798 for collections, ingestion, hybrid search and chat.",
            "kind": "app", "section": "Applications",
            "cmd": [gui_py, str(root / "archive" / "rama-intelligence" / "rms" / "main.py")],
            "cwd": "archive/rama-intelligence/rms",
            "probe": f"{backend_url}/api/health",
            "process_pattern": re.escape("archive/rama-intelligence/rms/main.py"),
        },
        {
            "key": "vector-gui", "name": "Vector Store Manager", "glyph": "⟁",
            "desc": "Manage embedding models and vector stores — sync indexed chunks, "
                    "generate vectors and activate a model for Rama.",
            "kind": "app", "section": "Tools",
            "cmd": [gui_py, str(root / "archive" / "vector-me" / "__main__.py")],
            "process_pattern": re.escape("archive/vector-me/__main__.py"),
        },
        {
            "key": "data-room", "name": "Rama Data Room", "glyph": "▦",
            "desc": "Rashell corpus workbench — browse and review canonical records, "
                    "inspect sources and graphs, run validation, migration, and indexing.",
            "kind": "app", "section": "Applications",
            "cmd": [gui_py, "-m", "rag_gui"],
            "cwd": "rama_data_room",
            "env": {"PYTHONPATH": os.pathsep.join((
                str(root / "rama_data_room" / "tools"),
                str(root / "one_wireframe" / "rashell" / "src"),
                os.environ.get("PYTHONPATH", ""),
            ))},
            "process_pattern": re.escape("rag_gui"),
        },
        {
            "key": "maya-data-workbench", "name": "Maya Data Workbench", "glyph": "▤",
            "desc": "Browse and edit dataset records. Select a record for the right-panel "
                    "editor or double-click it to view and amend its full contents.",
            "kind": "app", "section": "Tools",
            "cmd": [
                first_existing(root / "archive" / "rama-data-workbench" / "maya_data_workbench" /
                               ".venv" / "bin" / "python"),
                "-m", "maya_data_workbench.app",
            ],
            "cwd": "archive/rama-data-workbench/maya_data_workbench",
            "env": {"PYTHONPATH": os.pathsep.join((
                "src",
                "../rashell/src",
                os.environ.get("PYTHONPATH", ""),
            ))},
        },
        {
            "key": "finetuner", "name": "Fine Tuner", "glyph": "ƒ",
            "desc": "SFT + LoRA experiment workspace — datasets, hyper-parameters, "
                    "training runs and evaluation.",
            "kind": "app", "section": "Tools",
            "cmd": [py, "-m", "rama_finetuner"],
            "env": {"PYTHONPATH": os.pathsep.join((str(root / "rama-engine"), str(root / "one_wireframe"), str(root / "archive" / "legacy-rama")))},
        },
        {
            "key": "textedit", "name": "Text Editor", "glyph": "✎",
            "desc": "Legacy Rama text editor (PySide6) on Rashell.",
            "kind": "app", "section": "Applications",
            "cmd": [py, "-m", "text_editor"],
            "cwd": "archive/legacy-rama",
            "env": {"PYTHONPATH": os.pathsep.join((str(root / "one_wireframe"), str(root / "archive" / "legacy-rama")))},
        },
        {
            "key": "slm", "name": "Rama SLM", "glyph": "◍",
            "desc": "Small language model tooling.",
            "kind": "app", "section": "Tools",
            "cmd": [engine_py, "-m", "rama_slm"],
        },
        {
            "key": "cli", "name": "Terminal — repo shell", "glyph": "›",
            "desc": "Opens Terminal at the repo root: `python main.py status`, "
                    "`python main.py ask \"...\"`, dataset and training tools.",
            "kind": "terminal", "section": "Tools",
            "cmd": (f"cd {shlex.quote(str(root))} && {shlex.quote(py)} main.py status; exec zsh -l"),
        },
        # -- legacy frontends -----------------------------------------------------
        {
            "key": "v4legacy", "name": "Rama V4 — Legacy", "glyph": "◇",
            "desc": "Open the retained V4 design at :8798. Open-only: this card "
                    "never starts or restarts a server.",
            "kind": "link", "section": "Old Frontends",
            "url": v4_legacy_url,
            "probe": v4_legacy_url,
            "stop": False,
        },
    ]
    return apps
