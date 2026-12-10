"""AgentEvaluator — post-run evaluation hooks for v4 agent runs (v1).

Implements the evaluation side of ``07_INTELLIGENCE_AND_AGENTS/
APPROVAL_AND_EVALUATION.md`` ("Evaluation": golden datasets, permission
isolation tests, agent task suites) and execution-protocol steps 6–7
("Validate structured output", "Apply evidence and policy checks").

Checks performed on a finished run (all non-raising — each produces an
:class:`EvalCheck` so partial failures stay auditable):

1. ``status`` — run reached ``completed`` (or the caller's expected status).
2. ``output_schema`` — ``outputs`` validated against the manifest's
   ``output_schema`` (minimal JSON-schema subset: ``type``, ``required``,
   ``properties``, ``items``, ``enum``; ``additionalProperties`` ignored).
3. ``policy_audit`` — every entry in ``tools_called`` has a matching
   ``policy_decisions`` record with ``decision ∈ {allow, deny}`` and a
   non-empty ``reason``; denied tool calls must appear as ``deny``.
4. ``budget`` — ``duration_ms`` within ``max_runtime_seconds``;
   ``len(tools_called) <= max_tool_calls``; ``tokens_used``/``steps`` checked
   when the caller supplies them (``AgentRunResult`` does not carry them —
   pass the ``AgentRun``/store record when available).
5. ``golden`` — optional regression cases: ``{name, inputs, expect}``
   re-executed via an injected ``run_fn(manifest, inputs) -> result`` and
   compared on ``status`` + ``outputs_contains``/``outputs_equals``.

Persistence: reports are written to ``v4_agent_runs.eval_json`` — a column
added idempotently (``PRAGMA table_info`` guard + ``ALTER TABLE``) by
:func:`ensure_eval_column`, matching the additive-migration convention used
by the rest of v4. When the run store is in-memory (no ``.path``), reports
are kept on ``run_store.eval_reports[run_id]`` instead.

Integration note for ``runtime.py`` (not wired yet — runtime.py is owned by
another workstream): after ``runner.run(...)`` returns, call
``AgentEvaluator().evaluate_and_persist(runner.run_store, result.run_id,
manifest=m, result=result)``. ``AgentRunResult`` is duck-typed; the
manifest is re-resolved via ``runner._resolve_manifest`` or passed in.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from collections.abc import Callable, Iterable, Mapping

from ... import dbutil
from ._contracts import utcnow


# ---------------------------------------------------------------------------
# Report types
# ---------------------------------------------------------------------------

@dataclass
class EvalCheck:
    """One named evaluation check."""
    name: str
    passed: bool
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "passed": self.passed,
                "detail": self.detail}


@dataclass
class EvalReport:
    """Full evaluation outcome for one agent run."""
    run_id: str
    agent_id: str
    agent_version: str
    status: str            # "passed" | "failed" | "error"
    checks: list[EvalCheck] = field(default_factory=list)
    run_status: str = ""   # the agent run's own status
    generated_at: str = ""
    evaluator_version: str = "1.0"

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    @property
    def failures(self) -> list[EvalCheck]:
        return [c for c in self.checks if not c.passed]

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "agent_id": self.agent_id,
            "agent_version": self.agent_version, "status": self.status,
            "passed": self.passed, "run_status": self.run_status,
            "checks": [c.to_dict() for c in self.checks],
            "generated_at": self.generated_at,
            "evaluator_version": self.evaluator_version,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> EvalReport:
        checks = [EvalCheck(**{k: c.get(k, "") for k in ("name", "passed", "detail")})
                  if isinstance(c, Mapping) else EvalCheck(str(c), False, "malformed")
                  for c in raw.get("checks") or []]
        return cls(
            run_id=str(raw.get("run_id") or ""),
            agent_id=str(raw.get("agent_id") or ""),
            agent_version=str(raw.get("agent_version") or ""),
            status=str(raw.get("status") or ("passed" if raw.get("passed") else "failed")),
            checks=checks,
            run_status=str(raw.get("run_status") or ""),
            generated_at=str(raw.get("generated_at") or ""),
            evaluator_version=str(raw.get("evaluator_version") or "1.0"),
        )


# ---------------------------------------------------------------------------
# Minimal output-schema validation (JSON-schema subset — no external dep)
# ---------------------------------------------------------------------------

_TYPE_MAP = {
    "object": dict, "array": list, "string": str,
    "number": (int, float), "integer": int,
    "boolean": bool, "null": type(None),
}


def validate_output_schema(schema: Mapping[str, Any], value: Any,
                            *, path: str = "$") -> list[str]:
    """Return a list of schema violations (empty = valid).

    Supported keywords: ``type`` (single name or list), ``required``,
    ``properties``, ``items``, ``enum``. Unknown keywords are ignored so
    manifests can carry richer JSON-schema drafts for other tooling.
    """
    errors: list[str] = []
    if not isinstance(schema, Mapping) or not schema:
        return errors

    want = schema.get("type")
    if want is not None:
        names = [want] if isinstance(want, str) else list(want)
        ok = False
        for name in names:
            py = _TYPE_MAP.get(str(name))
            if py is None:
                continue
            # bool is a subclass of int — keep "integer" honest.
            if name == "integer" and isinstance(value, bool):
                continue
            if name == "number" and isinstance(value, bool):
                continue
            if isinstance(value, py):
                ok = True
                break
        if not ok:
            errors.append(f"{path}: expected type {names}, got {type(value).__name__}")
            return errors  # deeper checks are meaningless on wrong type

    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in enum {schema['enum']!r}")

    if isinstance(value, dict):
        for req in schema.get("required") or ():
            if req not in value:
                errors.append(f"{path}: missing required property {req!r}")
        props = schema.get("properties") or {}
        if isinstance(props, Mapping):
            for key, sub in props.items():
                if key in value:
                    errors.extend(validate_output_schema(
                        sub, value[key], path=f"{path}.{key}"))
    if isinstance(value, list) and isinstance(schema.get("items"), Mapping):
        for i, item in enumerate(value):
            errors.extend(validate_output_schema(
                schema["items"], item, path=f"{path}[{i}]"))
    return errors


# ---------------------------------------------------------------------------
# Persistence — v4_agent_runs.eval_json
# ---------------------------------------------------------------------------

def ensure_eval_column(db_path: str | Path) -> None:
    """Idempotently add ``eval_json`` to ``v4_agent_runs``.

    Mirrors the additive-migration convention: ``PRAGMA table_info`` guard +
    ``ALTER TABLE … ADD COLUMN``. Safe to call repeatedly and before the
    table exists (no-op then — the column lands on first real use).
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = dbutil.connect(path, timeout=10, wal=True)
    try:
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(v4_agent_runs)").fetchall()}
        if cols and "eval_json" not in cols:
            conn.execute("ALTER TABLE v4_agent_runs ADD COLUMN eval_json TEXT")
            conn.commit()
    finally:
        conn.close()


def _store_lock(store: Any) -> threading.Lock:
    lock = getattr(store, "_lock", None)
    if lock is None:
        lock = threading.Lock()
        try:
            store._lock = lock  # noqa: SLF001 - same-package store helper
        except Exception:  # noqa: BLE001
            pass
    return lock


def write_eval(store: Any, run_id: str, report: EvalReport | Mapping[str, Any]
               ) -> None:
    """Persist an eval report for ``run_id``.

    - SQLite-backed ``AgentRunStore`` (has ``.path``): writes
      ``v4_agent_runs.eval_json`` (column ensured idempotently).
    - In-memory store: keeps ``store.eval_reports[run_id]``.
    Persistence failures are swallowed with a warning-style no-op — eval must
    never break the run path (same convention as ``runtime._persist``).
    """
    payload = json.dumps(
        report.to_dict() if isinstance(report, EvalReport) else dict(report),
        sort_keys=True, default=str)
    db_path = getattr(store, "path", None)
    if db_path is not None:
        try:
            ensure_eval_column(db_path)
            conn = dbutil.connect(str(db_path), timeout=10, wal=True)
            try:
                with _store_lock(store):
                    conn.execute(
                        "UPDATE v4_agent_runs SET eval_json=? WHERE run_id=?",
                        (payload, run_id))
                    conn.commit()
            finally:
                conn.close()
            return
        except Exception:  # noqa: BLE001 - eval persistence is best-effort
            pass
    reports = getattr(store, "eval_reports", None)
    if reports is None:
        reports = {}
        try:
            store.eval_reports = reports  # noqa: SLF001
        except Exception:  # noqa: BLE001
            pass
    with _store_lock(store):
        reports[run_id] = json.loads(payload)


def read_eval(store: Any, run_id: str) -> dict[str, Any] | None:
    """Read back a persisted eval report (dict or None)."""
    db_path = getattr(store, "path", None)
    if db_path is not None:
        try:
            conn = dbutil.connect(str(db_path), timeout=10)
            try:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT eval_json FROM v4_agent_runs WHERE run_id=?",
                    (run_id,)).fetchone()
            finally:
                conn.close()
            if row and row["eval_json"]:
                return json.loads(row["eval_json"])
        except Exception:  # noqa: BLE001
            pass
    reports = getattr(store, "eval_reports", None) or {}
    return reports.get(run_id)


# ---------------------------------------------------------------------------
# Evaluator
# ---------------------------------------------------------------------------

RunLike = Any  # AgentRunResult | AgentRun | store record dict — duck-typed


def _get(obj: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(obj, Mapping) and name in obj:
            return obj[name]
        if hasattr(obj, name):
            return getattr(obj, name)
    return default


class AgentEvaluator:
    """Runs the post-run evaluation suite and produces :class:`EvalReport`s.

    Parameters
    ----------
    golden_cases:
        Optional regression suite: ``[{"name": ..., "inputs": {...},
        "expect": {"status": "completed", "outputs_contains": {...},
        "outputs_equals": ...}}]``. Cases are executed through ``run_fn``.
    run_fn:
        ``Callable[[manifest, inputs], result]`` used for golden re-runs —
        typically ``functools.partial(runner.run, manifest_obj)`` or a stub.
        Required only when golden cases are supplied to
        :meth:`evaluate_golden`.
    """

    def __init__(self, *, golden_cases: Iterable[Mapping[str, Any]] | None = None,
                 run_fn: Callable[[Any, dict[str, Any]], Any] | None = None):
        self.golden_cases = [dict(c) for c in (golden_cases or ())]
        self.run_fn = run_fn

    # -- individual checks ------------------------------------------------------
    def _check_status(self, result: RunLike,
                      expected: str) -> EvalCheck:
        status = str(_get(result, "status", default=""))
        ok = status == expected
        return EvalCheck("status", ok,
                         f"run status {status!r} (expected {expected!r})")

    def _check_output_schema(self, manifest: Any,
                             result: RunLike) -> EvalCheck:
        schema = _get(manifest, "output_schema", default={}) or {}
        if not schema:
            return EvalCheck("output_schema", True,
                             "manifest declares no output_schema — skipped")
        outputs = _get(result, "outputs", default=None)
        errors = validate_output_schema(schema, outputs)
        return EvalCheck("output_schema", not errors,
                         "; ".join(errors[:5]) if errors
                         else "outputs conform to output_schema")

    def _check_policy_audit(self, result: RunLike) -> EvalCheck:
        tools_called = _get(result, "tools_called", default=[]) or []
        decisions = _get(result, "policy_decisions", default=[]) or []
        problems: list[str] = []
        dec_by_tool: dict[str, list[Mapping[str, Any]]] = {}
        for d in decisions:
            if isinstance(d, Mapping):
                dec_by_tool.setdefault(str(d.get("tool_id") or ""), []).append(d)
        for call in tools_called:
            if not isinstance(call, Mapping):
                problems.append("malformed tools_called entry")
                continue
            tid = str(call.get("tool_id") or "")
            cands = dec_by_tool.get(tid) or []
            matched = [d for d in cands
                       if d.get("scope") in (None, "", call.get("scope"))]
            if not matched:
                problems.append(f"tool call {tid!r} has no policy decision")
                continue
            d = matched[-1]
            if d.get("decision") not in ("allow", "deny"):
                problems.append(f"tool {tid!r} decision malformed: "
                                f"{d.get('decision')!r}")
            if not str(d.get("reason") or "").strip():
                problems.append(f"tool {tid!r} decision missing reason")
            # a failed call that policy allowed is fine (handler error), but a
            # denied policy decision must not have ok=True
            if d.get("decision") == "deny" and call.get("ok"):
                problems.append(f"tool {tid!r} denied by policy yet recorded ok")
        return EvalCheck("policy_audit", not problems,
                         "; ".join(problems[:5]) if problems
                         else f"{len(tools_called)} tool call(s), "
                              f"{len(decisions)} decision(s) — audit complete")

    def _check_budget(self, manifest: Any, result: RunLike) -> EvalCheck:
        problems: list[str] = []
        max_rt = float(_get(manifest, "max_runtime_seconds", default=0) or 0)
        duration_ms = _get(result, "duration_ms", default=None)
        if duration_ms is not None and max_rt > 0 \
                and float(duration_ms) > max_rt * 1000:
            problems.append(
                f"duration {duration_ms}ms exceeds budget {max_rt * 1000:.0f}ms")
        max_calls = int(_get(manifest, "max_tool_calls", default=0) or 0)
        n_calls = len(_get(result, "tools_called", default=[]) or [])
        if max_calls and n_calls > max_calls:
            problems.append(f"{n_calls} tool calls > budget {max_calls}")
        # tokens/steps live on AgentRun, not AgentRunResult — check when present
        tokens = _get(result, "tokens_used", "tokens", default=None)
        max_tokens = int(_get(manifest, "max_tokens", default=0) or 0)
        if tokens is not None and max_tokens and int(tokens) > max_tokens:
            problems.append(f"tokens {tokens} > budget {max_tokens}")
        steps = _get(result, "steps", default=None)
        max_steps = int(_get(manifest, "max_steps", default=0) or 0)
        if steps is not None and max_steps and int(steps) > max_steps:
            problems.append(f"steps {steps} > budget {max_steps}")
        skipped = []
        if tokens is None:
            skipped.append("tokens_used")
        if steps is None:
            skipped.append("steps")
        detail = "; ".join(problems) if problems else "within budgets"
        if skipped:
            detail += f" (not recorded on result: {', '.join(skipped)})"
        return EvalCheck("budget", not problems, detail)

    # -- golden regression -------------------------------------------------------
    def _outputs_match(self, outputs: Any, expect: Mapping[str, Any]) -> str | None:
        """Return None when outputs satisfy ``expect``, else a reason."""
        if "outputs_equals" in expect and outputs != expect["outputs_equals"]:
            return f"outputs != expected: {outputs!r}"
        contains = expect.get("outputs_contains")
        if contains is not None:
            if isinstance(outputs, Mapping) and isinstance(contains, Mapping):
                for k, v in contains.items():
                    if outputs.get(k) != v:
                        return f"outputs[{k!r}]={outputs.get(k)!r} != {v!r}"
            elif isinstance(outputs, (list, tuple)) and isinstance(contains, list):
                for item in contains:
                    if item not in outputs:
                        return f"{item!r} not in outputs"
            elif outputs != contains:
                return f"outputs {outputs!r} does not contain {contains!r}"
        return None

    def evaluate_golden(self, manifest: Any,
                        cases: Iterable[Mapping[str, Any]] | None = None
                        ) -> EvalCheck:
        """Re-run golden cases through ``run_fn`` and compare outcomes."""
        cases = list(cases if cases is not None else self.golden_cases)
        if not cases:
            return EvalCheck("golden", True, "no golden cases configured")
        if self.run_fn is None:
            return EvalCheck("golden", False,
                             "golden cases configured but no run_fn supplied")
        failures: list[str] = []
        for case in cases:
            name = str(case.get("name") or case.get("id") or "?")
            expect = case.get("expect") or {}
            inputs = dict(case.get("inputs") or {})
            try:
                res = self.run_fn(manifest, inputs)
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{name}: run_fn raised {type(exc).__name__}: {exc}")
                continue
            want_status = str(expect.get("status") or "completed")
            got_status = str(_get(res, "status", default=""))
            if got_status != want_status:
                failures.append(f"{name}: status {got_status!r} != {want_status!r}")
                continue
            if "outputs_equals" in expect or "outputs_contains" in expect:
                reason = self._outputs_match(_get(res, "outputs"), expect)
                if reason:
                    failures.append(f"{name}: {reason}")
        return EvalCheck("golden", not failures,
                         "; ".join(failures[:5]) if failures
                         else f"{len(cases)} golden case(s) passed")

    # -- top-level ---------------------------------------------------------------
    def evaluate(self, manifest: Any, result: RunLike, *,
                 expected_status: str = "completed",
                 include_golden: bool = False,
                 golden_cases: Iterable[Mapping[str, Any]] | None = None
                 ) -> EvalReport:
        """Evaluate one finished run. Never raises for check failures."""
        checks = [
            self._check_status(result, expected_status),
            self._check_output_schema(manifest, result),
            self._check_policy_audit(result),
            self._check_budget(manifest, result),
        ]
        if include_golden or golden_cases is not None or self.golden_cases:
            checks.append(self.evaluate_golden(manifest, golden_cases))
        failed = [c for c in checks if not c.passed]
        report = EvalReport(
            run_id=str(_get(result, "run_id", default="") or ""),
            agent_id=str(_get(result, "agent_id", default="")
                         or _get(manifest, "agent_id", default="") or ""),
            agent_version=str(_get(result, "agent_version", default="")
                              or _get(manifest, "version", default="") or ""),
            status="passed" if not failed else "failed",
            checks=checks,
            run_status=str(_get(result, "status", default="") or ""),
            generated_at=utcnow().isoformat(),
        )
        return report

    def evaluate_and_persist(self, store: Any, manifest: Any,
                             result: RunLike, **kwargs: Any) -> EvalReport:
        """Evaluate then persist to ``v4_agent_runs.eval_json``."""
        report = self.evaluate(manifest, result, **kwargs)
        run_id = report.run_id or str(_get(result, "run_id", default="") or "")
        if run_id:
            write_eval(store, run_id, report)
        return report

    def evaluate_run_id(self, store: Any, manifest: Any, run_id: str,
                        **kwargs: Any) -> EvalReport | None:
        """Load a run record from the store, evaluate, persist."""
        get = getattr(store, "get_run", None)
        if get is None:
            return None
        record = get(run_id)
        if record is None:
            return None
        # store records are dicts with JSON-encoded lists — decode for checks
        decoded = dict(record)
        for key in ("tools_called", "events", "policy_decisions"):
            raw = decoded.get(key)
            if isinstance(raw, str):
                try:
                    decoded[key] = json.loads(raw)
                except (TypeError, ValueError):
                    decoded[key] = []
        if "outputs_json" in decoded:
            try:
                decoded["outputs"] = json.loads(decoded.pop("outputs_json") or "null")
            except (TypeError, ValueError):
                decoded["outputs"] = None
        duration = decoded.get("duration_ms")
        if duration is not None:
            decoded["duration_ms"] = float(duration)
        report = self.evaluate(manifest, decoded, **kwargs)
        write_eval(store, run_id, report)
        return report


__all__ = [
    "AgentEvaluator", "EvalCheck", "EvalReport",
    "validate_output_schema",
    "ensure_eval_column", "write_eval", "read_eval",
]
