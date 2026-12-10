"""V5 tool/action gateway contracts (Part-6).

``ToolSpec`` is the *declaration* half of the tool boundary: what a tool is
called, which schema refs describe its IO, which capability a caller must
hold, the data-class ceiling it may touch, its side-effect class, and
whether destructive/approval-gated invocation is required. It carries NO
authority — authorization is enforced at dispatch time by the gateway.

Registry + policy only: no real tool implementations live here. The
gateway (``v5.tools.gateway``) evaluates policy and delegates execution to
an injected executor, keeping this layer pure and testable.
"""
from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, Field, field_validator

from ..contracts import DataClass

SCHEMA_VERSION = "v5.tools.contracts/1"

# Tool ids are dotted identifiers ("kb.search", "agent.spawn") — no spaces,
# no path separators, no leading dot. Version is carried separately so the
# id stays stable across spec revisions.
_TOOL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")


class SideEffectClass(str, Enum):
    """Blast-radius classification enforced by the gateway.

    READ — pure observation; never mutates state.
    WRITE — mutates state but is recoverable/non-destructive.
    DESTRUCTIVE — may delete/overwrite/irreversibly change state; always
      requires an approval token validated by the injected approval hook.
    """

    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"


# Data-class ordering for ceiling checks: a caller's data class must be
# AT OR BELOW the spec's ceiling (RESTRICTED is the strictest, PUBLIC the
# loosest — a tool with ceiling PUBLIC may only ever see public data).
DATA_CLASS_RANK: dict[DataClass, int] = {
    DataClass.PUBLIC: 0,
    DataClass.INTERNAL: 1,
    DataClass.CONFIDENTIAL: 2,
    DataClass.RESTRICTED: 3,
}


class ToolSpec(BaseModel):
    """Static declaration of one invocable tool/action.

    Fields
    ------
    id:
        Stable dotted identifier, unique within a gateway registry.
    version:
        Spec revision (semver-ish string); recorded on every audit event.
    input_schema_ref / output_schema_ref:
        Opaque schema references (e.g. "v5.tools.schemas/kb.search.in/1").
        The gateway does not resolve them — payload validation is the
        executor's job; refs exist so registries/audits can pin shapes.
    capability:
        Capability name the caller must hold. Interpretation is delegated
        to the injected ``capability_check`` callback (which may also gate
        on deployment-level availability, not just caller grants).
    data_class_ceiling:
        Highest-sensitivity data class this tool may process. A caller
        whose ``data_class`` ranks above the ceiling is denied.
    side_effect:
        READ / WRITE / DESTRUCTIVE. DESTRUCTIVE always requires approval,
        regardless of ``approval_required``.
    approval_required:
        Explicit approval gate for non-destructive tools (e.g. WRITE ops
        with external blast radius).
    idempotent:
        Whether safe retry produces the same effect — recorded for the
        caller/scheduler, not enforced here.
    """

    id: str
    version: str = "1"
    input_schema_ref: str | None = None
    output_schema_ref: str | None = None
    capability: str
    data_class_ceiling: DataClass = DataClass.INTERNAL
    side_effect: SideEffectClass = SideEffectClass.READ
    approval_required: bool = False
    idempotent: bool = False

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        v = (v or "").strip()
        if not _TOOL_ID_RE.match(v):
            raise ValueError(
                f"invalid tool id {v!r}: must match {_TOOL_ID_RE.pattern}"
            )
        return v

    @field_validator("capability")
    @classmethod
    def _check_capability(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("capability must be a non-empty string")
        return v

    @field_validator("version")
    @classmethod
    def _check_version(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("version must be a non-empty string")
        return v

    @property
    def requires_approval(self) -> bool:
        """Derived gate: destructive ops always need approval."""
        return self.approval_required or self.side_effect is SideEffectClass.DESTRUCTIVE


__all__ = [
    "DATA_CLASS_RANK",
    "SCHEMA_VERSION",
    "SideEffectClass",
    "ToolSpec",
]
