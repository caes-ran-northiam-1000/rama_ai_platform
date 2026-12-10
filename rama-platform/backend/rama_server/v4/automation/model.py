"""Workflow definition model for v4 automation.

Implements the versioned trigger-condition-action shape from
``docs/v4/packages/master_v4/14_TEMPLATES/WORKFLOW_TEMPLATE.yaml`` and
``10_AUTOMATION_AND_EXTENSIBILITY/WORKFLOWS_SCHEDULES.md``:

- triggers: ``schedule`` (interval / daily / cron-lite), ``event`` (domain
  event type subscription), ``webhook`` (placeholder — HTTP ingress is owned
  by the composition layer) and ``manual``;
- conditions: typed predicates evaluated against a bounded context —
  never arbitrary expressions;
- actions: typed tool calls ``{type, input, permission_scope, approval}``
  resolved against the v4 agent ``ToolRegistry`` at run time — never
  arbitrary code;
- limits/retry/failure_policy/enabled per the template.

Everything is plain dataclasses + dict (de)serialization so definitions can
be stored as JSON in sqlite and authored as YAML/JSON templates.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

_ONE_SECOND = timedelta(seconds=1)
_ONE_DAY = timedelta(days=1)

TRIGGER_TYPES = frozenset({"schedule", "event", "webhook", "manual"})
SCHEDULE_KINDS = frozenset({"interval", "daily", "cron"})
FAILURE_POLICIES = frozenset({"stop", "stop_and_notify", "continue"})
CONDITION_TYPES = frozenset({
    "always", "never", "equals", "eq", "not_equals", "ne",
    "contains", "exists", "missing", "matches", "gt", "gte", "lt", "lte",
})

_MAX_CONDITION_VALUE = 4096


class WorkflowDefinitionError(ValueError):
    """Raised when a workflow definition fails validation."""


def _parse_iso(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# ---------------------------------------------------------------------------
# conditions
# ---------------------------------------------------------------------------

def _resolve_path(context: dict[str, Any], path: str) -> Any:
    """Resolve a dotted path (``event.payload.x.y``) into ``context``."""
    node: Any = context
    for part in str(path).split("."):
        if not part:
            continue
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, (list, tuple)) and part.isdigit():
            idx = int(part)
            node = node[idx] if 0 <= idx < len(node) else None
        else:
            return None
    return node


@dataclass(frozen=True)
class Condition:
    """One typed predicate. ``field`` is a dotted path into the run context
    (``trigger``, ``event``, ``now``, ``workflow``); empty means the context
    root."""

    type: str
    field: str = ""
    value: Any = None

    def evaluate(self, context: dict[str, Any]) -> bool:
        t = self.type
        if t == "always":
            return True
        if t == "never":
            return False
        resolved = _resolve_path(context, self.field) if self.field else context
        if t == "exists":
            return resolved is not None
        if t == "missing":
            return resolved is None
        if resolved is None:
            return False
        if t in ("equals", "eq"):
            return resolved == self.value or str(resolved) == str(self.value)
        if t in ("not_equals", "ne"):
            return not (resolved == self.value or str(resolved) == str(self.value))
        if t == "contains":
            if isinstance(resolved, (list, tuple, set)):
                return self.value in resolved
            if isinstance(resolved, dict):
                return self.value in resolved
            return str(self.value) in str(resolved)
        if t == "matches":
            text = str(resolved)
            pattern = str(self.value)
            if pattern.startswith("re:"):
                try:
                    return re.search(pattern[3:], text) is not None
                except re.error:
                    return False
            return fnmatch.fnmatchcase(text, pattern)
        if t in ("gt", "gte", "lt", "lte"):
            try:
                left, right = float(resolved), float(self.value)
            except (TypeError, ValueError):
                return False
            return {"gt": left > right, "gte": left >= right,
                    "lt": left < right, "lte": left <= right}[t]
        return False  # unknown types deny-by-default

    @classmethod
    def from_dict(cls, raw: Any) -> "Condition":
        if isinstance(raw, str):
            raw = {"type": raw}
        if not isinstance(raw, dict):
            raise WorkflowDefinitionError(f"invalid condition: {raw!r}")
        ctype = str(raw.get("type") or raw.get("op") or "").strip()
        if not ctype:
            raise WorkflowDefinitionError("condition requires 'type'")
        field_name = str(raw.get("field") or raw.get("path") or "")
        value = raw.get("value", raw.get("equals"))
        if isinstance(value, str) and len(value) > _MAX_CONDITION_VALUE:
            raise WorkflowDefinitionError("condition value too large")
        return cls(type=ctype, field=field_name, value=value)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "field": self.field, "value": self.value}


# ---------------------------------------------------------------------------
# trigger
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Trigger:
    """Workflow trigger. ``kind`` in {schedule,event,webhook,manual}."""

    kind: str = "manual"
    # schedule
    schedule_kind: str = ""        # interval | daily | cron
    every_seconds: int | None = None
    at: str = ""                   # "HH:MM" for daily
    tz: str = "UTC"
    expr: str = ""                 # cron-lite 5-field expression
    # event
    event_type: str = ""
    # webhook
    webhook_token: str = ""        # placeholder; ingress owned elsewhere

    @classmethod
    def from_dict(cls, raw: Any) -> "Trigger":
        if raw is None:
            return cls(kind="manual")
        if isinstance(raw, str):
            raw = {"type": raw}
        if not isinstance(raw, dict):
            raise WorkflowDefinitionError(f"invalid trigger: {raw!r}")
        kind = str(raw.get("type") or raw.get("kind") or "manual").strip().lower()
        if kind not in TRIGGER_TYPES:
            raise WorkflowDefinitionError(
                f"unknown trigger type {kind!r}; expected one of {sorted(TRIGGER_TYPES)}")

        trig = cls(kind=kind)
        if kind == "schedule":
            sched = raw.get("schedule")
            if isinstance(sched, str):
                sched = _parse_schedule_shorthand(sched)
            elif not isinstance(sched, dict):
                sched = raw  # flat form: {type:schedule, every_seconds:...}
            trig = cls(
                kind="schedule",
                schedule_kind=str(sched.get("kind") or "").strip().lower(),
                every_seconds=_opt_int(sched.get("every_seconds")
                                       or sched.get("interval_seconds")),
                at=str(sched.get("at") or "").strip(),
                tz=str(sched.get("tz") or "UTC").strip() or "UTC",
                expr=str(sched.get("expr") or sched.get("cron") or "").strip(),
            )
            trig.validate_schedule()
        elif kind == "event":
            event_type = str(raw.get("event_type") or raw.get("event") or "").strip()
            if not event_type:
                raise WorkflowDefinitionError("event trigger requires 'event_type'")
            trig = cls(kind="event", event_type=event_type)
        elif kind == "webhook":
            trig = cls(kind="webhook",
                       webhook_token=str(raw.get("token") or "").strip())
        return trig

    def validate_schedule(self) -> None:
        if self.kind != "schedule":
            return
        if self.schedule_kind == "interval":
            if not self.every_seconds or self.every_seconds < 1:
                raise WorkflowDefinitionError(
                    "interval schedule requires every_seconds >= 1")
        elif self.schedule_kind == "daily":
            if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", self.at):
                raise WorkflowDefinitionError(
                    "daily schedule requires 'at' as HH:MM")
        elif self.schedule_kind == "cron":
            parse_cron(self.expr)  # raises on malformed
        else:
            raise WorkflowDefinitionError(
                f"unknown schedule kind {self.schedule_kind!r}; "
                f"expected one of {sorted(SCHEDULE_KINDS)}")

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "schedule":
            return {"type": "schedule", "schedule": {
                "kind": self.schedule_kind,
                "every_seconds": self.every_seconds,
                "at": self.at or None,
                "tz": self.tz,
                "expr": self.expr or None,
            }}
        if self.kind == "event":
            return {"type": "event", "event_type": self.event_type}
        if self.kind == "webhook":
            return {"type": "webhook",
                    **({"token": self.webhook_token} if self.webhook_token else {})}
        return {"type": self.kind}


def _opt_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _parse_schedule_shorthand(text: str) -> dict[str, Any]:
    """``"interval:300"`` / ``"daily:09:00"`` / ``"cron:0 9 * * 1"``."""
    text = str(text).strip()
    head, _, rest = text.partition(":")
    head = head.strip().lower()
    rest = rest.strip()
    if head == "interval":
        return {"kind": "interval", "every_seconds": _opt_int(rest)}
    if head == "daily":
        return {"kind": "daily", "at": rest}
    if head == "cron":
        return {"kind": "cron", "expr": rest}
    # bare 5-field cron expression
    if len(text.split()) == 5:
        return {"kind": "cron", "expr": text}
    return {"kind": head, "expr": rest or text}


# ---------------------------------------------------------------------------
# cron-lite (5 fields: min hour dom month dow)
# ---------------------------------------------------------------------------

_MONTH_NAMES = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_DOW_NAMES = {d: i for i, d in enumerate(
    ["sun", "mon", "tue", "wed", "thu", "fri", "sat"])}


def _cron_field(text: str, lo: int, hi: int,
                names: dict[str, int] | None = None) -> frozenset[int]:
    """Parse one cron field -> set of allowed ints. Supports ``*``, ``*/n``,
    ``a``, ``a-b``, ``a-b/n``, comma lists and 3-letter names."""
    out: set[int] = set()
    names = names or {}
    for part in str(text).strip().split(","):
        part = part.strip().lower()
        if not part:
            continue
        step = 1
        if "/" in part:
            part, _, step_s = part.partition("/")
            try:
                step = int(step_s)
            except ValueError:
                raise WorkflowDefinitionError(f"bad cron step in {text!r}") from None
            if step < 1:
                raise WorkflowDefinitionError(f"bad cron step in {text!r}")
        if part in ("*", ""):
            lo_v, hi_v = lo, hi
        elif "-" in part:
            a, _, b = part.partition("-")
            lo_v, hi_v = _cron_num(a, lo, hi, names), _cron_num(b, lo, hi, names)
        else:
            lo_v = hi_v = _cron_num(part, lo, hi, names)
        if lo_v > hi_v:
            raise WorkflowDefinitionError(f"bad cron range in {text!r}")
        out.update(range(lo_v, hi_v + 1, step))
    if not out:
        raise WorkflowDefinitionError(f"empty cron field {text!r}")
    return frozenset(out)


def _cron_num(token: str, lo: int, hi: int,
              names: dict[str, int] | None = None) -> int:
    token = token.strip().lower()
    if names and token in names:
        return names[token]
    try:
        value = int(token)
    except ValueError:
        raise WorkflowDefinitionError(f"bad cron value {token!r}") from None
    if value < lo or value > hi:
        raise WorkflowDefinitionError(
            f"cron value {value} out of range {lo}-{hi}")
    return value


@dataclass(frozen=True)
class CronSpec:
    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]


def parse_cron(expr: str) -> CronSpec:
    """Parse a cron-lite expression: ``min hour dom month dow``.

    Standard cron semantics: when both dom and dow are restricted (not ``*``)
    a day matches if EITHER matches.
    """
    fields = str(expr).split()
    if len(fields) != 5:
        raise WorkflowDefinitionError(
            "cron schedule requires 5 fields: 'min hour dom month dow'")
    spec = CronSpec(
        minutes=_cron_field(fields[0], 0, 59),
        hours=_cron_field(fields[1], 0, 23),
        days_of_month=_cron_field(fields[2], 1, 31),
        months=_cron_field(fields[3], 1, 12, _MONTH_NAMES),
        days_of_week=_cron_field(fields[4], 0, 7, _DOW_NAMES),
    )
    # normalize dow 7 -> 0 (Sunday)
    if 7 in spec.days_of_week:
        spec = CronSpec(spec.minutes, spec.hours, spec.days_of_month,
                        spec.months, frozenset(
                            0 if d == 7 else d for d in spec.days_of_week))
    return spec


def cron_matches(spec: CronSpec, dt: datetime) -> bool:
    """Does cron ``spec`` fire at local time ``dt``?"""
    if dt.minute not in spec.minutes or dt.hour not in spec.hours:
        return False
    if dt.month not in spec.months:
        return False
    dom_match = dt.day in spec.days_of_month
    # python weekday(): Mon=0..Sun=6 -> cron dow: Sun=0..Sat=6
    cron_dow = (dt.weekday() + 1) % 7
    dow_match = cron_dow in spec.days_of_week
    dom_star = spec.days_of_month == frozenset(range(1, 32))
    dow_star = spec.days_of_week == frozenset(range(7))
    if dom_star and dow_star:
        return True
    if dom_star:
        return dow_match
    if dow_star:
        return dom_match
    return dom_match or dow_match  # standard cron OR semantics


def next_cron_after(spec: CronSpec, after: datetime, *,
                    tz: timezone | Any = timezone.utc,
                    max_days: int = 366 * 4) -> datetime | None:
    """Next UTC instant the cron fires strictly after ``after``.

    Iterates days then picks the earliest matching hour/minute — O(days).
    """
    try:
        from zoneinfo import ZoneInfo
        tzinfo = ZoneInfo(str(tz)) if not isinstance(tz, timezone) else tz
    except Exception:  # noqa: BLE001 - bad/missing tz -> UTC
        tzinfo = timezone.utc
    local = after.astimezone(tzinfo) + _ONE_SECOND
    day = local.date()
    # NOTE: the 'star' flags below mean "field unrestricted" (parsed as the
    # full range); cron OR-semantics apply only when BOTH dom and dow are
    # restricted.
    for _ in range(max_days):
        dt = datetime.combine(day, datetime.min.time(), tzinfo=tzinfo)
        if dt.month in spec.months:
            # candidate times today
            times = sorted(
                (h, m) for h in spec.hours for m in spec.minutes)
            dow = (dt.weekday() + 1) % 7
            dom_match = dt.day in spec.days_of_month
            dow_match = dow in spec.days_of_week
            dom_star = spec.days_of_month == frozenset(range(1, 32))
            dow_star = spec.days_of_week == frozenset(range(7))
            day_ok = True
            if dom_star and dow_star:
                day_ok = True
            elif dom_star:
                day_ok = dow_match
            elif dow_star:
                day_ok = dom_match
            else:
                day_ok = dom_match or dow_match
            if day_ok:
                for hour, minute in times:
                    cand = dt.replace(hour=hour, minute=minute,
                                      second=0, microsecond=0)
                    if cand.astimezone(timezone.utc) > after:
                        return cand.astimezone(timezone.utc)
        day += _ONE_DAY
    return None


def next_schedule_after(trigger: Trigger, after: datetime) -> datetime | None:
    """Next fire time (UTC) for a schedule trigger strictly after ``after``."""
    if trigger.kind != "schedule":
        return None
    if trigger.schedule_kind == "interval":
        return after + timedelta(seconds=int(trigger.every_seconds or 0))
    if trigger.schedule_kind == "daily":
        try:
            from zoneinfo import ZoneInfo
            tzinfo = ZoneInfo(trigger.tz or "UTC")
        except Exception:  # noqa: BLE001
            tzinfo = timezone.utc
        local = after.astimezone(tzinfo)
        hh, mm = (int(p) for p in trigger.at.split(":"))
        cand = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cand.astimezone(timezone.utc) <= after:
            cand = cand + _ONE_DAY
        return cand.astimezone(timezone.utc)
    if trigger.schedule_kind == "cron":
        return next_cron_after(parse_cron(trigger.expr), after, tz=trigger.tz)
    return None


# ---------------------------------------------------------------------------
# action + workflow definition
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ActionSpec:
    """One typed action: a registered tool call, never arbitrary code."""

    type: str                     # tool_id in the agent ToolRegistry
    input: dict[str, Any] = field(default_factory=dict)
    permission_scope: tuple[str, ...] = ()
    approval: bool = False

    @classmethod
    def from_dict(cls, raw: Any) -> "ActionSpec":
        if not isinstance(raw, dict):
            raise WorkflowDefinitionError(f"invalid action: {raw!r}")
        atype = str(raw.get("type") or raw.get("tool") or raw.get("tool_id")
                    or "").strip()
        if not atype:
            raise WorkflowDefinitionError("action requires 'type' (tool id)")
        args = raw.get("input", raw.get("arguments", raw.get("args")))
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise WorkflowDefinitionError(
                f"action {atype!r} input must be a dict")
        scopes_raw = raw.get("permission_scope",
                             raw.get("scopes", raw.get("data_scopes")))
        if scopes_raw is None:
            scopes = ()
        elif isinstance(scopes_raw, str):
            scopes = (scopes_raw,)
        else:
            scopes = tuple(str(s) for s in scopes_raw)
        return cls(
            type=atype,
            input=dict(args),
            permission_scope=scopes,
            approval=bool(raw.get("approval", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "input": dict(self.input),
            "permission_scope": list(self.permission_scope),
            "approval": self.approval,
        }


@dataclass(frozen=True)
class WorkflowLimits:
    max_runs: int | None = None
    max_actions: int = 25
    max_runtime_seconds: int = 900
    max_cost: float | None = None

    @classmethod
    def from_dict(cls, raw: Any) -> "WorkflowLimits":
        raw = raw or {}
        if not isinstance(raw, dict):
            raise WorkflowDefinitionError("limits must be a dict")
        return cls(
            max_runs=_opt_int(raw.get("max_runs")),
            max_actions=_opt_int(raw.get("max_actions")) or 25,
            max_runtime_seconds=_opt_int(raw.get("max_runtime_seconds")) or 900,
            max_cost=(float(raw["max_cost"]) if raw.get("max_cost") is not None
                      else None),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"max_runs": self.max_runs, "max_actions": self.max_actions,
                "max_runtime_seconds": self.max_runtime_seconds,
                "max_cost": self.max_cost}


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 1
    backoff_seconds: int = 0

    @classmethod
    def from_dict(cls, raw: Any) -> "RetryPolicy":
        raw = raw or {}
        if not isinstance(raw, dict):
            raise WorkflowDefinitionError("retry must be a dict")
        attempts = _opt_int(raw.get("max_attempts")) or 1
        return cls(max_attempts=max(1, attempts),
                   backoff_seconds=max(0, _opt_int(raw.get("backoff_seconds")) or 0))

    def to_dict(self) -> dict[str, Any]:
        return {"max_attempts": self.max_attempts,
                "backoff_seconds": self.backoff_seconds}


@dataclass(frozen=True)
class WorkflowDefinition:
    """Full workflow definition (template-shaped)."""

    workflow_id: str
    version: str = "1.0.0"
    name: str = ""
    trigger: Trigger = field(default_factory=Trigger)
    conditions: tuple[Condition, ...] = ()
    actions: tuple[ActionSpec, ...] = ()
    limits: WorkflowLimits = field(default_factory=WorkflowLimits)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    failure_policy: str = "stop_and_notify"
    enabled: bool = False          # default OFF per template

    # -- (de)serialization ----------------------------------------------------

    @classmethod
    def from_dict(cls, raw: Any) -> "WorkflowDefinition":
        if not isinstance(raw, dict):
            raise WorkflowDefinitionError("workflow definition must be a dict")
        wf_id = str(raw.get("workflow_id") or raw.get("id") or "").strip()
        if not wf_id:
            raise WorkflowDefinitionError("workflow_id is required")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", wf_id):
            raise WorkflowDefinitionError(f"invalid workflow_id {wf_id!r}")

        conditions_raw = raw.get("conditions") or []
        if isinstance(conditions_raw, dict):
            conditions_raw = [conditions_raw]
        actions_raw = raw.get("actions") or []
        if not isinstance(actions_raw, list):
            raise WorkflowDefinitionError("actions must be a list")

        failure = str(raw.get("failure_policy") or "stop_and_notify").strip()
        if failure not in FAILURE_POLICIES:
            raise WorkflowDefinitionError(
                f"unknown failure_policy {failure!r}; "
                f"expected one of {sorted(FAILURE_POLICIES)}")

        definition = cls(
            workflow_id=wf_id,
            version=str(raw.get("version") or "1.0.0"),
            name=str(raw.get("name") or wf_id),
            trigger=Trigger.from_dict(raw.get("trigger")),
            conditions=tuple(Condition.from_dict(c) for c in conditions_raw),
            actions=tuple(ActionSpec.from_dict(a) for a in actions_raw),
            limits=WorkflowLimits.from_dict(raw.get("limits")),
            retry=RetryPolicy.from_dict(raw.get("retry")),
            failure_policy=failure,
            enabled=bool(raw.get("enabled", False)),
        )
        definition.validate()
        return definition

    @classmethod
    def from_yaml(cls, text: str) -> "WorkflowDefinition":
        """Load a definition from YAML (falls back to JSON)."""
        try:
            import yaml  # type: ignore
            return cls.from_dict(yaml.safe_load(text))
        except ImportError:
            import json
            return cls.from_dict(json.loads(text))

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "version": self.version,
            "name": self.name,
            "trigger": self.trigger.to_dict(),
            "conditions": [c.to_dict() for c in self.conditions],
            "actions": [a.to_dict() for a in self.actions],
            "limits": self.limits.to_dict(),
            "retry": self.retry.to_dict(),
            "failure_policy": self.failure_policy,
            "enabled": self.enabled,
        }

    def validate(self) -> None:
        if self.trigger.kind == "schedule":
            self.trigger.validate_schedule()
        if not self.actions:
            raise WorkflowDefinitionError(
                f"workflow {self.workflow_id!r} requires at least one action")
        if len(self.actions) > self.limits.max_actions:
            raise WorkflowDefinitionError(
                f"workflow {self.workflow_id!r} declares "
                f"{len(self.actions)} actions > limits.max_actions "
                f"({self.limits.max_actions})")
        if self.limits.max_runs is not None and self.limits.max_runs < 0:
            raise WorkflowDefinitionError("limits.max_runs must be >= 0")

    # -- evaluation helpers ----------------------------------------------------

    def conditions_pass(self, context: dict[str, Any]) -> tuple[bool, str | None]:
        """All conditions must pass. Returns (ok, failed_condition_repr)."""
        for cond in self.conditions:
            try:
                ok = cond.evaluate(context)
            except Exception as exc:  # noqa: BLE001 - bounded eval must not crash
                return False, f"{cond.type}@{cond.field} error: {exc}"
            if not ok:
                return False, f"{cond.type}@{cond.field or '*'}"
        return True, None


__all__ = [
    "ActionSpec",
    "Condition",
    "CronSpec",
    "FAILURE_POLICIES",
    "RetryPolicy",
    "SCHEDULE_KINDS",
    "TRIGGER_TYPES",
    "Trigger",
    "WorkflowDefinition",
    "WorkflowDefinitionError",
    "WorkflowLimits",
    "cron_matches",
    "next_cron_after",
    "next_schedule_after",
    "parse_cron",
]
