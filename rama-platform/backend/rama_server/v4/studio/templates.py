"""Report templates for the v4 studio, keyed to the MISSION_TEMPLATE
evidence standards (``docs/v4/packages/master_v4/14_TEMPLATES/
MISSION_TEMPLATE.md`` and ``08_RESEARCH_AND_ANALYSIS/
MISSIONS_AND_RESEARCH_STUDIO.md``).

A template declares:

- ``kind``: ``"mission"`` or ``"research"`` — which subject the report binds to.
- ``sections``: ordered ``(key, title)`` pairs rendered top-to-bottom.
- ``evidence``: the evidence-standard preset applied when the subject does
  not carry its own ``evidence_standard`` value.

Evidence-standard presets (``EVIDENCE_STANDARDS``) translate the template's
free-text "Evidence standard:" / "Required sources:" fields into checkable
requirements the report renderer turns into an evidence-compliance summary
and uncertainty/gap notes — never silently dropped.
"""
from __future__ import annotations

from typing import Any

#: Ordered section keys shared by every report. ``claims``/``sources`` are
#: always rendered when evidence exists; the template decides whether the
#: conflicts/uncertainty sections are mandatory.
SECTION_TITLES: dict[str, str] = {
    "goal": "Goal",
    "context": "Context & scope",
    "plan": "Plan",
    "evidence_summary": "Evidence summary",
    "claims": "Claims & citations",
    "findings": "Findings",
    "conflicts": "Conflicts & contradictions",
    "uncertainty": "Uncertainty & gaps",
    "sources": "Sources appendix",
    "methods": "Methods",
    "deliverables": "Deliverables",
    "open_questions": "Open questions",
    "metadata": "Report metadata",
}

#: Evidence-standard presets. ``min_cited_claims`` counts claims that carry
#: at least one evidence link; ``require_*`` flags become explicit
#: compliance notes in the report's uncertainty section.
EVIDENCE_STANDARDS: dict[str, dict[str, Any]] = {
    "preliminary": {
        "label": "Preliminary",
        "min_cited_claims": 0,
        "require_conflicts_section": False,
        "require_uncertainty_section": False,
        "require_sources_appendix": False,
        "max_unvalidated_ratio": 1.0,
    },
    "standard": {
        "label": "Standard",
        "min_cited_claims": 1,
        "require_conflicts_section": True,
        "require_uncertainty_section": True,
        "require_sources_appendix": True,
        "max_unvalidated_ratio": 0.5,
    },
    "strict": {
        "label": "Strict",
        "min_cited_claims": 3,
        "require_conflicts_section": True,
        "require_uncertainty_section": True,
        "require_sources_appendix": True,
        "max_unvalidated_ratio": 0.25,
    },
}
DEFAULT_EVIDENCE_STANDARD = "standard"

REPORT_TEMPLATES: dict[str, dict[str, Any]] = {
    "mission_report": {
        "label": "Mission report",
        "kind": "mission",
        "description": (
            "Full mission report per MISSION_TEMPLATE: goal, plan, evidence "
            "summary, cited claims, conflicts, uncertainty and a sources "
            "appendix."
        ),
        "sections": [
            "goal",
            "context",
            "plan",
            "evidence_summary",
            "claims",
            "findings",
            "conflicts",
            "uncertainty",
            "deliverables",
            "open_questions",
            "sources",
            "metadata",
        ],
        "default_evidence_standard": "standard",
    },
    "research_report": {
        "label": "Research report",
        "kind": "research",
        "description": (
            "Research-studio report for a saved search / research brief: "
            "question, method, evidence, claims, conflicts, uncertainty and "
            "sources."
        ),
        "sections": [
            "goal",
            "context",
            "plan",
            "evidence_summary",
            "claims",
            "findings",
            "conflicts",
            "uncertainty",
            "sources",
            "metadata",
        ],
        "default_evidence_standard": "standard",
    },
    "executive_brief": {
        "label": "Executive brief",
        "kind": "mission",
        "description": (
            "Short decision-oriented brief: goal, headline findings, key "
            "claims, conflicts, uncertainty and sources."
        ),
        "sections": [
            "goal",
            "evidence_summary",
            "claims",
            "findings",
            "conflicts",
            "uncertainty",
            "sources",
            "metadata",
        ],
        "default_evidence_standard": "preliminary",
    },
}


def get_template(name: str | None) -> dict[str, Any]:
    """Resolve a template by name; ``None`` picks the mission default."""
    key = (name or "mission_report").strip()
    if key not in REPORT_TEMPLATES:
        raise KeyError(f"unknown report template: {name!r}")
    return REPORT_TEMPLATES[key]


def list_templates() -> list[dict[str, Any]]:
    return [
        {"name": name, **{k: v for k, v in tpl.items()}}
        for name, tpl in REPORT_TEMPLATES.items()
    ]


def evidence_standard_for(subject: dict[str, Any] | None,
                          template: dict[str, Any]) -> dict[str, Any]:
    """Pick the evidence-standard preset for a subject + template.

    Mission ``evidence_standard`` is free text per MISSION_TEMPLATE; we map
    it onto a preset by keyword (``strict``/``preliminary`` win, otherwise
    the template default).
    """
    raw = str((subject or {}).get("evidence_standard") or "").strip().lower()
    if "strict" in raw or "high" in raw or "rigor" in raw:
        return EVIDENCE_STANDARDS["strict"]
    if "prelim" in raw or "draft" in raw or "low" in raw:
        return EVIDENCE_STANDARDS["preliminary"]
    default_key = template.get("default_evidence_standard") or DEFAULT_EVIDENCE_STANDARD
    return EVIDENCE_STANDARDS.get(default_key, EVIDENCE_STANDARDS["standard"])


__all__ = [
    "REPORT_TEMPLATES",
    "EVIDENCE_STANDARDS",
    "SECTION_TITLES",
    "DEFAULT_EVIDENCE_STANDARD",
    "get_template",
    "list_templates",
    "evidence_standard_for",
]
