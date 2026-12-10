"""V5 eng — read-only repository intelligence.

``analyze_repo(path)`` produces a bounded snapshot of a repository:

- ``file_tree`` — flat sorted list of ``{path, bytes, language}`` entries
  (directories are implied by path prefixes; the list is capped).
- ``language_stats`` — per-language ``{files, bytes}``.
- ``entry_points`` — heuristic map of likely entry points per ecosystem
  (Python ``__main__``/conventional names, package.json fields,
  Cargo.toml/go.mod/pom.xml/build.gradle anchors, etc.).
- ``head_commit`` / ``branch`` / ``dirty`` — from read-only ``git`` calls.

Guarantees:
- READ-ONLY: only ``git rev-parse``/``git status`` are invoked; the repo
  is never written. Git failures degrade to ``None``/``False``.
- BOUNDED: directory walk skips VCS/dep/build dirs and caps file count,
  tree entries and per-file content reads.
- CACHED: ``IntelCache`` memoizes results per resolved path with a TTL;
  ``refresh=True`` bypasses. Cache is process-local — no shared state.
"""
from __future__ import annotations

import json
import logging
import os
import stat
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import worktrees

log = logging.getLogger("rama.v5.eng.repo_intel")

GIT_TIMEOUT_S = 10
DEFAULT_MAX_FILES = 20_000
DEFAULT_MAX_TREE = 2_000
DEFAULT_MAX_CONTENT = 256 * 1024          # per-file bytes scanned for markers
DEFAULT_CACHE_TTL_S = 300.0

#: Directory names never descended into (VCS, deps, build output, caches).
SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "bower_components",
    ".venv", "venv", "env", ".env", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".tox", ".nox",
    "dist", "build", "out", ".next", ".nuxt", ".turbo", ".cache",
    "target", "vendor", ".idea", ".vscode", "coverage", ".gradle",
    ".dart_tool", "Pods", ".terraform",
})

#: Binaries/archives we record but never content-scan.
NO_SCAN_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip",
    ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".so", ".dylib",
    ".dll", ".exe", ".bin", ".o", ".a", ".class", ".jar", ".war",
    ".pyc", ".pyo", ".wasm", ".mp3", ".mp4", ".mov", ".woff", ".woff2",
    ".ttf", ".otf", ".eot", ".parquet", ".arrow", ".npy", ".npz",
    ".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".h5", ".sqlite",
    ".sqlite3", ".db",
})

LANGUAGE_BY_EXT: dict[str, str] = {
    ".py": "python", ".pyi": "python",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".mts": "typescript", ".cts": "typescript",
    ".json": "json", ".jsonc": "json", ".json5": "json",
    ".toml": "toml", ".yaml": "yaml", ".yml": "yaml",
    ".md": "markdown", ".mdx": "markdown", ".rst": "markdown",
    ".txt": "text", ".csv": "csv", ".tsv": "csv",
    ".html": "html", ".htm": "html", ".css": "css", ".scss": "css",
    ".less": "css", ".svg": "svg",
    ".go": "go", ".rs": "rust", ".c": "c", ".h": "c", ".cc": "cpp",
    ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp",
    ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".scala": "scala",
    ".rb": "ruby", ".php": "php", ".swift": "swift", ".m": "objc",
    ".mm": "objc", ".cs": "csharp", ".fs": "fsharp", ".vb": "vb",
    ".sh": "shell", ".bash": "shell", ".zsh": "shell",
    ".sql": "sql", ".graphql": "graphql", ".gql": "graphql",
    ".proto": "protobuf", ".tf": "hcl", ".hcl": "hcl",
    ".dockerfile": "dockerfile", ".lua": "lua", ".r": "r", ".jl": "julia",
    ".ex": "elixir", ".exs": "elixir", ".erl": "erlang", ".hrl": "erlang",
    ".clj": "clojure", ".cljs": "clojure", ".hs": "haskell",
    ".ml": "ocaml", ".mli": "ocaml", ".dart": "dart", ".nim": "nim",
    ".zig": "zig", ".v": "v", ".cr": "crystal", ".pl": "perl",
    ".pm": "perl", ".ps1": "powershell", ".bat": "batch", ".cmd": "batch",
    ".cmake": "cmake", ".mk": "make", ".gradle": "gradle",
    ".ipynb": "jupyter", ".vue": "vue", ".svelte": "svelte",
    ".astro": "astro", ".prisma": "prisma", ".sol": "solidity",
    ".env": "env", ".ini": "ini", ".cfg": "ini", ".conf": "ini",
    ".lock": "lockfile", ".sum": "lockfile",
}

#: Filename → language overrides (extension-less or misleading names).
LANGUAGE_BY_NAME = {
    "dockerfile": "dockerfile", "makefile": "make", "gnumakefile": "make",
    "cmakelists.txt": "cmake", "rakefile": "ruby", "gemfile": "ruby",
    "procfile": "text", "brewfile": "ruby", "justfile": "just",
    "vagrantfile": "ruby", "jenkinsfile": "groovy", "fastfile": "ruby",
    "podfile": "ruby", "appfile": "ruby", "matchfile": "ruby",
    "license": "text", "licence": "text", "copying": "text",
    "notice": "text", "authors": "text", "contributors": "text",
    "changelog": "markdown", "changelog.md": "markdown",
    "codeowners": "text", "code_of_conduct.md": "markdown",
    "contributing.md": "markdown", "security.md": "markdown",
}

#: Conventional entry-point basenames per language/ecosystem.
_PY_ENTRY_NAMES = {
    "main.py", "app.py", "server.py", "manage.py", "wsgi.py", "asgi.py",
    "run.py", "cli.py", "__main__.py", "entrypoint.py", "entry.py",
    "__init__.py",  # package root — weak signal, only at depth<=2
}
_JS_ENTRY_NAMES = {
    "index.js", "index.mjs", "index.cjs", "main.js", "app.js", "server.js",
    "cli.js", "bin.js", "index.ts", "main.ts", "app.ts", "server.ts",
    "index.tsx", "main.tsx", "app.tsx",
}


def language_of(rel_path: str) -> str:
    """Classify a repo-relative path → language label."""
    name = Path(rel_path).name.lower()
    if name in LANGUAGE_BY_NAME:
        return LANGUAGE_BY_NAME[name]
    # Dockerfile variants: "Dockerfile", "Dockerfile.dev", "dockerfile.prod"
    if name.startswith("dockerfile"):
        return "dockerfile"
    ext = Path(name).suffix
    if ext:
        return LANGUAGE_BY_EXT.get(ext, "other")
    return LANGUAGE_BY_NAME.get(name, "other")


def _git(repo: Path, *args: str) -> str | None:
    """Read-only git invocation; None on any failure.

    WP-22: delegates to ``worktrees.git_out`` so repo-intel git calls run
    with the same scrubbed environment (no inherited secrets, no hooks,
    no user/system git config) as isolated-execution calls — a hostile
    repo's ``.git/config`` must not execute code on plain ``git status``.
    """
    return worktrees.git_out(repo, *args, timeout=GIT_TIMEOUT_S)


def _read_head(repo: Path) -> dict[str, Any]:
    head = _git(repo, "rev-parse", "HEAD")
    branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    porcelain = _git(repo, "status", "--porcelain")
    return {
        "is_git": head is not None,
        "head_commit": head,
        "branch": None if branch in (None, "HEAD") else branch,
        "dirty": bool(porcelain),
    }


def _safe_regular_file(root: Path, rel: str) -> Path | None:
    """Return the canonical path for ``rel`` iff it is a real regular file
    whose resolved location stays inside ``root`` (which must already be
    resolved). Returns ``None`` for symlinks, non-regular files, missing
    paths, or any resolution escaping the repo root — a symlinked file
    must never cause reads outside the analysed tree."""
    candidate = root / rel
    try:
        st = os.lstat(candidate)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None  # symlink, fifo, socket, device — never follow
    try:
        real = candidate.resolve()
    except OSError:
        return None
    if real != root and root not in real.parents:
        return None  # resolved path escapes the repo root
    return real


def _read_file(root: Path, rel: str) -> bytes | None:
    """Bounded, symlink-safe file read for entry-point scanning."""
    real = _safe_regular_file(root, rel)
    if real is None:
        return None
    try:
        return real.read_bytes()
    except OSError:
        return None


def _content_has(rel: str, data: bytes, needles: tuple[bytes, ...]) -> list[str]:
    """Return which marker needles appear in the (already size-capped) file."""
    hits = []
    for n in needles:
        if n in data:
            hits.append(n.decode("utf-8", "replace"))
    return hits


def _scan_entry_points(repo: Path, rel: str, size: int,
                       findings: dict[str, list[dict[str, str]]],
                       max_content: int) -> None:
    """Add heuristic entry-point evidence for one file (bounded reads)."""
    name = Path(rel).name.lower()
    lang = language_of(rel)
    depth = rel.count("/")

    def add(kind: str, evidence: str) -> None:
        findings.setdefault(lang, []).append(
            {"path": rel, "kind": kind, "evidence": evidence})

    # --- package-manager manifests (cheap, high-signal) -------------------
    if name == "package.json" and size <= max_content:
        raw = _read_file(repo, rel)
        try:
            pkg = json.loads(raw.decode("utf-8", "replace")) if raw else None
        except ValueError:
            pkg = None
        if isinstance(pkg, dict):
            for field in ("main", "module", "bin", "exports"):
                if pkg.get(field):
                    add("package_manifest", f"package.json:{field}")
            scripts = pkg.get("scripts")
            if isinstance(scripts, dict) and any(
                    k in scripts for k in ("start", "dev", "serve")):
                add("package_script", "package.json:scripts.start|dev|serve")
        return
    if name == "cargo.toml" and size <= max_content:
        raw = _read_file(repo, rel)
        text = raw.decode("utf-8", "replace") if raw else ""
        if "[[bin]]" in text or "[package]" in text:
            add("cargo_manifest", "Cargo.toml [[bin]]/[package]")
        return
    if name == "go.mod":
        add("go_module", "go.mod")
        return
    if name in ("pom.xml", "build.gradle", "build.gradle.kts"):
        add("build_manifest", name)
        return
    if name in ("pyproject.toml", "setup.py", "setup.cfg"):
        if name == "pyproject.toml" and size <= max_content:
            raw = _read_file(repo, rel)
            text = raw.decode("utf-8", "replace") if raw else ""
            if "[project.scripts]" in text or "[tool.poetry.scripts]" in text:
                add("python_entry_points", "pyproject scripts table")
                return
        add("python_manifest", name)
        return

    # --- conventional basenames -------------------------------------------
    if lang == "python" and name in _PY_ENTRY_NAMES and depth <= 3:
        add("conventional", f"{name} at depth {depth}")
    if lang in ("javascript", "typescript") and name in _JS_ENTRY_NAMES \
            and depth <= 3:
        add("conventional", f"{name} at depth {depth}")
    if lang == "rust" and rel in ("src/main.rs", "src/lib.rs"):
        add("conventional", rel)
    if lang == "go" and name == "main.go":
        add("conventional", rel)
    if name.startswith("entrypoint") or name.startswith("entry_point"):
        add("conventional", name)

    # --- content markers (bounded, symlink-safe) ---------------------------
    if size > max_content or Path(rel).suffix.lower() in NO_SCAN_SUFFIXES:
        return
    data = _read_file(repo, rel)
    if data is None:
        return
    if lang == "python":
        hits = _content_has(rel, data, (b"if __name__ ==", b"__main__"))
        if hits:
            add("python_main_guard", hits[0])
        elif b"def main(" in data and (b"argparse" in data
                                      or b"click." in data
                                      or b"typer." in data):
            add("python_cli", "def main( + argparse/click/typer")
    elif lang in ("javascript", "typescript"):
        if b"require.main" in data or b"import.meta.main" in data \
                or b"process.argv[1]" in data:
            add("script_entry", "argv/main-module marker")


def analyze_repo(repo_path: str | os.PathLike,
                 *, max_files: int = DEFAULT_MAX_FILES,
                 max_tree: int = DEFAULT_MAX_TREE,
                 max_content: int = DEFAULT_MAX_CONTENT) -> dict[str, Any]:
    """Analyse a repository directory. Read-only; never raises for a bad
    path — returns ``{"error": ...}`` instead so callers can surface it."""
    root = Path(repo_path).expanduser()
    try:
        root = root.resolve()
    except OSError:
        return {"error": f"cannot resolve path: {repo_path}"}
    if not root.is_dir():
        return {"error": f"not a directory: {repo_path}"}

    tree: list[dict[str, Any]] = []
    lang_stats: dict[str, dict[str, int]] = {}
    entry_findings: dict[str, list[dict[str, str]]] = {}
    files_seen = 0
    dirs_skipped = 0
    walk_capped = False

    for dirpath, dirnames, filenames in os.walk(root):
        # prune in-place (os.walk top-down). Symlinked directories are
        # dropped explicitly: os.walk(followlinks=False) already refuses
        # to descend into them, and removing them here keeps the prune
        # list honest so a swapped symlink can never widen the walk.
        keep = []
        for d in dirnames:
            if d in SKIP_DIRS or d.startswith(".git") \
                    or os.path.islink(Path(dirpath) / d):
                dirs_skipped += 1
            else:
                keep.append(d)
        dirnames[:] = sorted(keep)
        rel_dir = Path(dirpath).relative_to(root)
        for fn in sorted(filenames):
            if files_seen >= max_files:
                walk_capped = True
                break
            rel = (rel_dir / fn).as_posix() if str(rel_dir) != "." else fn
            fpath = Path(dirpath) / fn
            try:
                # lstat — NEVER follow symlinks: a symlinked file may
                # point outside the repo and must not be recorded or
                # content-scanned.
                st = os.lstat(fpath)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue  # symlink, fifo, socket, device — record nothing
            # resolved path must stay inside the repo root
            try:
                real = fpath.resolve()
            except OSError:
                continue
            if real != root and root not in real.parents:
                continue
            files_seen += 1
            size = int(st.st_size)
            lang = language_of(rel)
            tree.append({"path": rel, "bytes": size, "language": lang})
            slot = lang_stats.setdefault(lang, {"files": 0, "bytes": 0})
            slot["files"] += 1
            slot["bytes"] += size
            _scan_entry_points(root, rel, size, entry_findings, max_content)
        if walk_capped:
            break

    tree_truncated = len(tree) > max_tree
    if tree_truncated:
        tree = tree[:max_tree]

    entry_points = [
        {"path": f["path"], "language": lang, "kind": f["kind"],
         "evidence": f["evidence"]}
        for lang, items in sorted(entry_findings.items()) for f in items
    ]

    return {
        "root": str(root),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **_read_head(root),
        "files_scanned": files_seen,
        "dirs_skipped": dirs_skipped,
        "walk_capped": walk_capped,
        "tree_truncated": tree_truncated,
        "file_tree": tree,
        "language_stats": dict(sorted(
            lang_stats.items(), key=lambda kv: -kv[1]["files"])),
        "entry_points": entry_points,
    }


class IntelCache:
    """Process-local TTL cache for ``analyze_repo`` results.

    Keyed by resolved repo path. ``get`` returns ``(result, meta)`` where
    meta carries ``cached``/``age_seconds``/``generated_at`` for callers
    that want freshness transparency.
    """

    def __init__(self, ttl_s: float = DEFAULT_CACHE_TTL_S,
                 max_entries: int = 64):
        self.ttl_s = ttl_s
        self.max_entries = max_entries
        self._store: OrderedDict[str, tuple[float, dict[str, Any]]] = \
            OrderedDict()

    @staticmethod
    def _key(path: str | os.PathLike) -> str:
        try:
            return str(Path(path).expanduser().resolve())
        except OSError:
            return str(path)

    def get(self, path: str | os.PathLike, *,
            refresh: bool = False, **kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        key = self._key(path)
        now = time.monotonic()
        hit = self._store.get(key)
        if hit is not None and not refresh and (now - hit[0]) < self.ttl_s:
            self._store.move_to_end(key)
            result = dict(hit[1])
            age = now - hit[0]
            meta = {"cached": True, "age_seconds": round(age, 3),
                    "generated_at": result.get("generated_at")}
            return result, meta
        result = analyze_repo(path, **kwargs)
        if "error" not in result:
            self._store[key] = (now, result)
            self._store.move_to_end(key)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)
        meta = {"cached": False, "age_seconds": 0.0,
                "generated_at": result.get("generated_at")}
        return result, meta

    def clear(self) -> None:
        self._store.clear()


#: Module-level shared cache — services should hold their own instance in
#: production (per-app-state), this is the convenience default for scripts.
default_cache = IntelCache()
