"""Environment and path configuration for Rama Launchpad."""
from __future__ import annotations
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

from rama_launchpad_core.config import discover_project_root
from rama_launchpad_core.core.deps import venv_executable
from rama_launchpad_core.ui.constants import BACKEND_URL
from rama_launchpad_core.ui.utils import _find_executable


# ── paths ─────────────────────────────────────────────────────────────────────
ROOT = discover_project_root(__file__)
for _p in (
    ROOT,
    ROOT / "rama-engine",
    ROOT / "one_wireframe",
    ROOT / "archive" / "rama-intelligence" / "rms",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
os.environ["PYTHONPATH"] = os.pathsep.join(
    p for p in (str(ROOT / "rama-engine"), os.environ.get("PYTHONPATH", "")) if p)

VENV_PY = venv_executable(ROOT / ".venv", "python")
if VENV_PY.is_file():
    PY = str(VENV_PY)
elif getattr(sys, "frozen", False):
    _system_python = _find_executable("python")
    if _system_python == "python":
        _system_python = _find_executable("python3")
    PY = _system_python
else:
    PY = str(Path(sys.executable))

# The runtime daemon and backend share the platform environment. Do not fall
# back to the controller's Python: a daemon without llama_cpp can leave a live
# but unusable socket and confuse the backend's recovery logic.
_PLATFORM_VENV = ROOT / "rama-platform" / ".venv"
ENGINE_PY_PATH = venv_executable(_PLATFORM_VENV, "python")
ENGINE_PY = str(ENGINE_PY_PATH)
PLATFORM_SERVER = venv_executable(_PLATFORM_VENV, "rama-server")
try:
    _runtime_python = subprocess.run(
        [ENGINE_PY, "-c", "import llama_cpp"],
        capture_output=True, text=True, timeout=8, check=False)
    ENGINE_PY_READY = ENGINE_PY_PATH.is_file() and _runtime_python.returncode == 0
except (OSError, subprocess.TimeoutExpired):
    ENGINE_PY_READY = False
ENGINE_PY_PROBLEM = (
    None if ENGINE_PY_READY else
    "rama-platform/.venv is missing llama_cpp or its Python runtime; install the backend "
    "environment and run: "
    + f'"{ENGINE_PY}" -m pip install -e "rama-platform[gguf]"'
)

GUI_PY_CANDIDATES = [
    Path("/opt/anaconda3/bin/python3"),
    Path(PY),
]
if not getattr(sys, "frozen", False):
    GUI_PY_CANDIDATES.append(Path(sys.executable))
elif ENGINE_PY_PATH.is_file():
    GUI_PY_CANDIDATES.append(ENGINE_PY_PATH)
GUI_PY = str(next((p for p in GUI_PY_CANDIDATES if p.is_file()), Path(PY)))

NPM = _find_executable("npm")
NODE = _find_executable("node")


def _frontend_env() -> dict[str, str]:
    """Build environment variables for the frontend development server."""
    path_entries = [
        parent for executable in (NPM, NODE)
        if (parent := _executable_parent(executable)) is not None
    ]
    path_entries.extend(os.environ.get("PATH", "").split(os.pathsep))
    return {
        "VITE_API_PROXY_TARGET": BACKEND_URL,
        "PATH": os.pathsep.join(dict.fromkeys(path for path in path_entries if path)),
    }


def _executable_parent(executable: str) -> str | None:
    """Return an executable's directory while accepting POSIX or Windows paths."""
    if not executable or executable == Path(executable).name:
        return None
    # A POSIX path can appear in tests or an imported configuration on Windows.
    if "/" in executable and "\\" not in executable:
        return executable.rsplit("/", 1)[0] or "/"
    return str(Path(executable).parent)


def _runtime_env(root: Path = ROOT) -> dict[str, str]:
    """Build environment variables for the runtime backend."""
    root = root.expanduser().resolve()
    config = Path(os.environ.get("RAMA_CONFIG") or root / "config" / "config.json").expanduser()
    if not config.is_absolute():
        config = root / config
    llama_server = _find_executable("llama-server")
    llama_server_dir = _executable_parent(llama_server)
    runtime_path = ([llama_server_dir] if llama_server_dir else []) + os.environ.get("PATH", "").split(os.pathsep)
    return {
        "RAMA_CONFIG": str(config.resolve()),
        "RAMA_PROJECT_ROOT": str(root),
        "RAMA_GENERATION_CONCURRENCY": os.environ.get("RAMA_GENERATION_CONCURRENCY", "2"),
        "PATH": os.pathsep.join(dict.fromkeys(path for path in runtime_path if path)),
    }


def _vision_config(root: Path = ROOT) -> dict[str, object] | None:
    """Return effective local-vision settings using the backend's config loader."""
    backend = root / "rama-platform" / "backend"
    if not (backend / "rama_server" / "settings.py").is_file():
        return None
    backend_path = str(backend)
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)

    from rama_server.settings import load_settings

    settings = load_settings(project_root=root)
    if not settings.vision_enabled:
        return None
    if urlparse(settings.vision_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        return None

    problem = None
    if _find_executable("llama-server") == "llama-server":
        problem = "llama-server not found; install llama.cpp and ensure it is on PATH"
    elif not settings.vision_model_path or not settings.vision_model_path.is_file():
        problem = f"vision model not found: {settings.vision_model_path}"
    elif not settings.vision_projector_path or not settings.vision_projector_path.is_file():
        problem = f"vision projector not found: {settings.vision_projector_path}"

    return {
        "url": settings.vision_url,
        "port": settings.vision_port,
        "setup_problem": problem,
    }
