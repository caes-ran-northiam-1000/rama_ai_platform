"""Bundle verification — ``verify_bundle``.

Recomputes every integrity check an importer relies on and returns a
structured report (never raises for content problems; raises only
``BundleError`` when the input is not a mapping at all)::

    {
      "ok": bool,
      "format": ..., "format_version": ...,
      "content_hash": "...", "content_hash_ok": bool,
      "sections": {name: {"count", "checksum_ok", "pk_ok", "errors": []}},
      "reference_warnings": [...],
      "errors": [...], "warnings": [...],
    }
"""
from __future__ import annotations

import json
from typing import Any
from collections.abc import Mapping

from . import _common as C

__all__ = ["verify_bundle", "VerifyReport"]

REQUIRED_TOP_KEYS = ("format", "format_version", "source", "sections",
                     "manifest", "content_hash")


def verify_bundle(bundle: Mapping[str, Any] | str) -> dict[str, Any]:
    """Verify a bundle dict (or JSON string) and return a report."""
    errors: list[str] = []
    warnings: list[str] = []

    if isinstance(bundle, str):
        bundle = json.loads(bundle)
    if not isinstance(bundle, Mapping):
        return {"ok": False, "errors": ["bundle is not a JSON object"],
                "warnings": [], "sections": {}}

    # -- envelope -------------------------------------------------------------
    for key in REQUIRED_TOP_KEYS:
        if key not in bundle:
            errors.append(f"missing top-level key: {key}")
    if bundle.get("format") != C.FORMAT:
        errors.append(f"unexpected format: {bundle.get('format')!r}")
    if bundle.get("format_version") != C.FORMAT_VERSION:
        errors.append(f"unsupported format_version: "
                      f"{bundle.get('format_version')!r}")

    source = bundle.get("source") or {}
    if not isinstance(source, Mapping) or not source.get("tenant_id") \
            or not source.get("workspace_id"):
        warnings.append("source.tenant_id/workspace_id missing or incomplete")

    # -- content hash ---------------------------------------------------------
    content_hash_ok = False
    expected_hash = bundle.get("content_hash")
    if expected_hash:
        actual = C.bundle_content_hash(bundle)
        content_hash_ok = actual == expected_hash
        if not content_hash_ok:
            errors.append("content_hash mismatch: bundle was modified after "
                          "export or is corrupt")
    else:
        errors.append("content_hash missing")

    # -- sections --------------------------------------------------------------
    sections = bundle.get("sections")
    manifest = bundle.get("manifest") or {}
    manifest_sections = manifest.get("sections") or {}
    section_reports: dict[str, Any] = {}

    if not isinstance(sections, Mapping):
        errors.append("sections is not an object")
        sections = {}

    for name, sec in sections.items():
        sec_errors: list[str] = []
        if not isinstance(sec, Mapping):
            sec_errors.append("section is not an object")
            section_reports[name] = {"count": 0, "checksum_ok": False,
                                     "pk_ok": False, "errors": sec_errors}
            continue
        rows = sec.get("rows")
        pk = tuple(sec.get("pk") or manifest_sections.get(name, {})
                   .get("pk") or ())
        table = sec.get("table")

        if not isinstance(rows, list):
            sec_errors.append("rows is not a list")
            rows = []
        if not table:
            sec_errors.append("table missing")

        # checksum vs manifest
        checksum_ok = False
        expected = manifest_sections.get(name, {}).get("checksum")
        if expected is None:
            sec_errors.append("no manifest checksum for section")
        else:
            checksum_ok = C.section_checksum(rows) == expected
            if not checksum_ok:
                sec_errors.append("section checksum mismatch")

        # pk presence / uniqueness / determinism
        pk_ok = True
        seen: set[tuple] = set()
        for i, row in enumerate(rows):
            if not isinstance(row, Mapping):
                sec_errors.append(f"row {i} is not an object")
                pk_ok = False
                continue
            vals = tuple(row.get(c) for c in pk)
            if any(v is None for v in vals):
                sec_errors.append(f"row {i} missing pk value(s) {pk}")
                pk_ok = False
            if vals in seen:
                sec_errors.append(f"row {i} duplicates pk {vals}")
                pk_ok = False
            seen.add(vals)

        # manifest count agreement
        declared = manifest_sections.get(name, {}).get("count")
        if declared is not None and declared != len(rows):
            sec_errors.append(f"manifest count {declared} != {len(rows)}")

        # sorted-by-pk determinism check
        keys = [tuple(str(r.get(c)) for c in pk) for r in rows
                if isinstance(r, Mapping)]
        if keys != sorted(keys):
            warnings.append(f"section {name!r} rows not sorted by pk")

        section_reports[name] = {
            "count": len(rows),
            "checksum_ok": checksum_ok,
            "pk_ok": pk_ok,
            "errors": sec_errors,
        }
        errors.extend(f"{name}: {e}" for e in sec_errors)

    # sections declared in manifest but absent from payload
    for name in manifest_sections:
        if name not in sections:
            warnings.append(f"manifest section {name!r} has no payload")

    # -- reference integrity (informational) -----------------------------------
    id_registry = bundle.get("id_registry") or {}
    ref_warnings: list[str] = []
    for ref in bundle.get("references") or []:
        from_sec = ref.get("from_section")
        to_sec = ref.get("to_section")
        if from_sec not in sections or to_sec not in sections:
            continue
        to_pk = tuple((sections.get(to_sec) or {}).get("pk")
                      or manifest_sections.get(to_sec, {}).get("pk") or ())
        to_cols = tuple(ref.get("to_columns") or to_pk)
        if len(to_cols) != len(to_pk):
            ref_warnings.append(
                f"reference {from_sec}->{to_sec}: to_columns/to pk length "
                "mismatch; skipped")
            continue
        known: set[tuple] = set()
        for tup in id_registry.get(to_sec) or []:
            if isinstance(tup, (list, tuple)):
                known.add(tuple(tup))
        for row in sections[from_sec].get("rows") or []:
            if not isinstance(row, Mapping):
                continue
            key = tuple(row.get(c) for c in ref.get("from_columns") or [])
            if any(v is None for v in key):
                continue
            if key not in known:
                # External link (target outside the bundle) — allowed, but
                # worth surfacing for review.
                ref_warnings.append(
                    f"{from_sec}.{ref.get('from_columns')} -> "
                    f"{to_sec}: unresolved reference {key}")
    warnings.extend(ref_warnings)

    ok = not errors and content_hash_ok
    return {
        "ok": ok,
        "format": bundle.get("format"),
        "format_version": bundle.get("format_version"),
        "content_hash": expected_hash,
        "content_hash_ok": content_hash_ok,
        "exported_at": bundle.get("exported_at"),
        "source": dict(source) if isinstance(source, Mapping) else source,
        "sections": section_reports,
        "section_count": len(section_reports),
        "row_count": sum(r.get("count", 0) for r in section_reports.values()),
        "errors": errors,
        "warnings": warnings,
    }
