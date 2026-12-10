"""Usage quotas (Phase 4): per-user daily token budgets.

Config-driven and OFF by default. Set ``server.quotas.daily_token_budget``
in ``config.json`` to an integer token budget per user per rolling 24-hour
window; absent/null means unlimited. ``RAMA_QUOTAS_DAILY_TOKEN_BUDGET``
overrides the config value (empty/unset = no override).

Usage is read from the observability ``TokenLedger`` via
``observability.usage_for_user(user_id, period_days=1)`` — the ledger's
``_recent`` deque already carries per-row timestamps, so the daily window
needs no separate counter. Caveat inherited from the ledger: ``_recent``
is bounded (200 rows), so extremely high-volume users may undercount.

``reset_at`` is ``now + 86400``: the window is rolling, so tokens expire
continuously rather than at a single midnight boundary.
"""
from __future__ import annotations

import os
import time
from typing import Any

from . import observability

_WINDOW_SECONDS = 86400


def _server_section(settings: Any) -> dict[str, Any]:
    section = getattr(settings, "section", None)
    if callable(section):
        try:
            server = section("server")
            if isinstance(server, dict):
                return server
        except Exception:  # noqa: BLE001 - quota reads must never break requests
            pass
    raw = getattr(settings, "raw", None)
    if isinstance(raw, dict):
        server = raw.get("server")
        if isinstance(server, dict):
            return dict(server)
    return {}


def daily_token_budget(settings: Any) -> int | None:
    """Configured per-user daily token budget, or None when unlimited."""
    return _quota_value(settings)


def _quota_value(settings: Any) -> int | None:
    env = os.environ.get("RAMA_QUOTAS_DAILY_TOKEN_BUDGET")
    if env not in (None, ""):
        raw: Any = env
    else:
        server = _server_section(settings)
        quotas = server.get("quotas")
        raw = quotas.get("daily_token_budget") if isinstance(quotas, dict) else None
    if raw is None:
        return None
    try:
        budget = int(raw)
    except (TypeError, ValueError):
        return None
    return budget if budget >= 0 else None


def quota_check(settings: Any, user_id: str | None, *,
                now: float | None = None) -> dict[str, Any]:
    """Return the caller's daily quota status.

    ``{"allowed": bool, "used": int, "budget": int|None, "reset_at": int}``.
    ``allowed`` is True whenever no budget is configured (unlimited default)
    or today's usage is below the budget. Admins get no bypass — the budget
    applies to every authenticated user equally.
    """
    ts = time.time() if now is None else now
    budget = _quota_value(settings)
    usage = observability.usage_for_user(user_id, period_days=1, now=ts)
    used = int((usage.get("tokens") or {}).get("total") or 0)
    return {
        "allowed": budget is None or used < budget,
        "used": used,
        "budget": budget,
        "reset_at": int(ts + _WINDOW_SECONDS),
    }
