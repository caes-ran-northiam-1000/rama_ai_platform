"""Shared helpers for the V4 contract test suite.

The V4 modules under ``rama_server.v4`` are built in parallel. These helpers
make every test skip cleanly until the module it targets actually lands on
disk, and probe a small set of plausible symbol names (taken from
``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS`` and the ADRs in
``docs/v4/IMPLEMENTATION_PLAN.md``) so the tests activate with little or no
edits as implementations converge on the scaffold naming.

Import discipline:

- ``import_v4`` returns ``None`` when the module file does not exist, or when
  the only thing missing is another ``rama_server.v4.*`` sibling (a partially
  landed package). Once a module exists, unrelated import errors propagate so
  a broken implementation fails loudly.
- ``import_v4_sub`` imports ``rama_server.v4.<pkg>.<sub>`` even when the
  package ``__init__`` eagerly imports a sibling that has not landed yet —
  it pre-seeds a stub package module so the real ``__init__`` is bypassed.
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import sys
import types
from pathlib import Path

import pytest

V4_PREFIX = "rama_server.v4"


def _v4_dotted(name: str) -> str:
    return f"{V4_PREFIX}.{name}"


def _missing_inside_v4(exc: BaseException) -> bool:
    name = getattr(exc, "name", None) or ""
    return name == V4_PREFIX or name.startswith(V4_PREFIX + ".")


def import_v4(name: str):
    """Import ``rama_server.v4.<name>`` (dotted names allowed).

    Returns ``None`` when the module (or a v4 sibling it needs) does not
    exist yet. Raises whatever the module itself raises once present.
    """
    dotted = _v4_dotted(name)
    try:
        spec = importlib.util.find_spec(dotted)
    except (ImportError, AttributeError, ValueError):
        return None
    if spec is None:
        return None
    try:
        return importlib.import_module(dotted)
    except ModuleNotFoundError as exc:
        if _missing_inside_v4(exc):
            return None
        raise


def require_v4(name: str):
    """Import a v4 module or skip the calling test."""
    mod = import_v4(name)
    if mod is None:
        pytest.skip(f"{_v4_dotted(name)} is not implemented yet")
    return mod


def _stub_v4_package(name: str):
    """Register a path-only package module for ``v4.<name>``.

    Lets ``import rama_server.v4.<name>.<sub>`` resolve submodules without
    executing a partially-landed ``__init__.py``.
    """
    dotted = _v4_dotted(name)
    existing = sys.modules.get(dotted)
    if existing is not None and hasattr(existing, "__path__"):
        return existing
    try:
        import rama_server.v4 as v4pkg  # noqa: F401 - ensure parent loaded
        base = Path(v4pkg.__file__).resolve().parent / name
    except Exception:  # noqa: BLE001
        return None
    if not base.is_dir() or not (base / "__init__.py").exists():
        return None
    pkg = types.ModuleType(dotted)
    pkg.__path__ = [str(base)]
    pkg.__package__ = dotted
    sys.modules[dotted] = pkg
    return pkg


def import_v4_sub(pkg_name: str, sub: str):
    """Import ``rama_server.v4.<pkg_name>.<sub>`` tolerating a broken
    package ``__init__`` (eager imports of not-yet-landed siblings)."""
    dotted_pkg = _v4_dotted(pkg_name)
    try:
        importlib.import_module(dotted_pkg)
    except ImportError:
        if _stub_v4_package(pkg_name) is None:
            return None
    dotted = f"{dotted_pkg}.{sub}"
    try:
        spec = importlib.util.find_spec(dotted)
    except (ImportError, AttributeError, ValueError):
        return None
    if spec is None:
        return None
    try:
        return importlib.import_module(dotted)
    except ModuleNotFoundError as exc:
        if _missing_inside_v4(exc):
            return None
        raise


def require_v4_sub(pkg_name: str, sub: str):
    mod = import_v4_sub(pkg_name, sub)
    if mod is None:
        pytest.skip(f"{_v4_dotted(pkg_name)}.{sub} is not implemented yet")
    return mod


def first_symbol(module, *names):
    """Return the first present attribute among ``names`` (or None)."""
    for n in names:
        obj = getattr(module, n, None)
        if obj is not None:
            return obj
    return None


def require_symbol(module, *names):
    """Return the first present attribute or skip the calling test."""
    obj = first_symbol(module, *names)
    if obj is None:
        pytest.skip(
            f"{getattr(module, '__name__', module)!r} exposes none of {names}"
        )
    return obj


def call_compatible(fn, *args, **kwargs):
    """Call ``fn`` dropping kwargs its signature does not declare.

    Keeps positional args and ``**kwargs``-accepting callables untouched.
    """
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kwargs)
    accepted = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **accepted)


def field(obj, *names, default=None):
    """First non-None attribute among ``names`` (snake/camel tolerant)."""
    for n in names:
        v = getattr(obj, n, None)
        if v is not None:
            return v
    return default


def enum_values(cls) -> set[str]:
    """Lowercased member values of an Enum/StrEnum class."""
    import enum as _enum

    members = getattr(cls, "__members__", None)
    if members:
        vals = [getattr(m, "value", m.name) for m in members.values()]
    else:
        vals = [getattr(cls, n) for n in dir(cls) if n.isupper()]
    out = set()
    for v in vals:
        if isinstance(v, _enum.Enum):
            v = v.value
        out.add(str(v).lower().replace("-", "_").replace(" ", "_"))
    return out


def tmp_sqlite_path(tmp_path: Path, name: str = "v4_test.sqlite3") -> Path:
    return tmp_path / name
