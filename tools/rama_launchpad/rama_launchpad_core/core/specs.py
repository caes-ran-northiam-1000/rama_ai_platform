"""Validation for app specs. Pure data checks; never executes anything."""
from __future__ import annotations

KINDS = {"app", "web", "service", "terminal", "daemonload", "link"}
REQUIRED = ("key", "name", "kind")
NEEDS_CMD_LIST = {"app", "web", "service"}


def validate_spec(entry: object) -> list[str]:
    """Return a list of human-readable problems; empty means the spec is usable."""
    if not isinstance(entry, dict):
        return ["spec must be an object"]
    problems = [f"missing '{f}'" for f in REQUIRED if not entry.get(f)]
    kind = entry.get("kind")
    if kind and kind not in KINDS:
        problems.append(f"unknown kind '{kind}'")
    if kind in NEEDS_CMD_LIST and not isinstance(entry.get("cmd"), list):
        problems.append("cmd must be a list")
    if "port" in entry:
        port = entry["port"]
        if not (isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535):
            problems.append("port must be an integer 1-65535")
    deps = entry.get("depends_on", [])
    if not (isinstance(deps, list) and all(isinstance(d, str) for d in deps)):
        problems.append("depends_on must be a list of app keys")
    return problems
