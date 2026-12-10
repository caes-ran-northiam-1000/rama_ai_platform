#!/usr/bin/env python3
"""Shared corpus I/O + validation library for Rama data-room records.

Used by inject_corpus_records.py, build_store.py, corpus sharding, and RDMW.

Layout contract:
  knowledge_source/default/  — canonical, human-managed corpus (any mix of
                               .jsonl/.txt files; every file is a record source)
  knowledge_store/default/   — derived retrieval corpus, rebuilt by
                               build_store.py from the source folder.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

RECORD_SUFFIXES = {".jsonl", ".ndjson", ".txt", ".json"}

# Directory names that never contain active corpus data: hidden dirs (any
# name starting with ".") plus legacy/artifact dirs holding backups,
# staging output, or migration reports. Recursive scanners must skip them.
NON_ACTIVE_DIR_NAMES = {
    ".backup", ".backups", "old_backup_files", "_backups",
    "_staging", "_reports",
}
BACKUP_DIR_NAME = ".backup"

CANON_TOPICS = {
    "academic_research_methods",
    "accounting_auditing",
    "aesthetics_cultural_philosophy",
    "agricultural_science",
    "anatomy_physiology",
    "anthropology",
    "applied_mathematics",
    "architecture_interior_design",
    "artificial_intelligence",
    "astronomy_space_science",
    "banking_financial_systems",
    "behavioral_neuroscience",
    "biology",
    "biomedical_engineering",
    "business_management",
    "business_strategy",
    "career_professional_development",
    "chemical_engineering",
    "chemistry",
    "civil_criminal_law",
    "civil_structural_engineering",
    "climate_change_sustainability",
    "clinical_medicine",
    "clinical_psychology",
    "cloud_computing",
    "cognitive_psychology",
    "commercial_corporate_law",
    "communication_media",
    "computational_science",
    "computer_science",
    "constitutional_law",
    "consumer_products_services",
    "corporate_finance_risk",
    "cybersecurity",
    "data_science_analytics",
    "databases_data_engineering",
    "demography_migration",
    "development_studies",
    "developmental_psychology",
    "devops_sre",
    "disaster_risk_management",
    "discrete_mathematics",
    "earth_sciences",
    "education_pedagogy",
    "electrical_engineering",
    "energy_power_systems",
    "entrepreneurship_startups",
    "environmental_science",
    "ethics_moral_philosophy",
    "fashion_beauty_personal_care",
    "film_theatre_performing_arts",
    "fitness_sports_exercise",
    "food_culinary_science",
    "gaming_interactive_media",
    "general_knowledge",
    "genetics_biotechnology",
    "geopolitics_international_relations",
    "government_civic_services",
    "graphic_design_illustration",
    "hardware_electronics",
    "history_of_science_technology",
    "home_living_household",
    "human_development_wellbeing",
    "human_geography",
    "human_resources",
    "human_rights_justice",
    "industrial_manufacturing",
    "intellectual_property",
    "international_economics",
    "international_law",
    "international_relations",
    "investment_finance",
    "it_support_administration",
    "learning_study_skills",
    "linguistics_languages",
    "literature_writing",
    "llm_generative_ai",
    "logic_philosophy_of_science",
    "logic_reasoning",
    "macroeconomics",
    "marketing_branding",
    "mechanical_engineering",
    "medical_research_diagnostics",
    "medical_specialties",
    "metaphysics_epistemology",
    "microeconomics",
    "miscellaneous_unclassified",
    "mobile_desktop_development",
    "music",
    "mythology_folklore",
    "networking_telecommunications",
    "nursing_allied_health",
    "nutrition_dietetics",
    "operations_supply_chain",
    "personal_finance",
    "personality_individual_differences",
    "pharmacology_medicines",
    "physical_geography",
    "physics",
    "political_military_history",
    "political_science",
    "political_social_philosophy",
    "practical_life_skills",
    "product_project_management",
    "psychiatry",
    "public_administration_policy",
    "public_health_epidemiology",
    "pure_mathematics",
    "reference_definitions",
    "regional_national_history",
    "relationships_family_parenting",
    "religious_studies",
    "robotics_automation",
    "sales_customer_success",
    "scholarship_academic_disciplines",
    "sleep_lifestyle_health",
    "social_psychology",
    "sociology",
    "software_engineering",
    "statistics_probability",
    "surgery_procedures",
    "systems_architecture",
    "technical_writing_documentation",
    "technology_privacy_law",
    "travel_tourism_hospitality",
    "urban_planning_transport",
    "visual_arts",
    "water_resources_sanitation",
    "web_development",
    "world_history",
}

REQUIRED_FIELDS = ("record_id", "record_type", "question", "answer")


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def source_dir(root: Path | None = None) -> Path:
    return (root or project_root()) / "rama_data_room" / "knowledge_source" / "default"


def store_dir(root: Path | None = None) -> Path:
    return (root or project_root()) / "rama_data_room" / "knowledge_store" / "default"


def iter_source_files(directory: Path | None = None) -> list[Path]:
    d = directory or source_dir()
    return sorted(
        p for p in d.iterdir()
        if p.is_file() and p.suffix.casefold() in RECORD_SUFFIXES
        and ".bak" not in p.name and not p.name.startswith(".")
    )


def _active_dir(name: str) -> bool:
    return not name.startswith(".") and name not in NON_ACTIVE_DIR_NAMES


def iter_data_files(root: str | Path) -> list[Path]:
    """Recursively list files under ``root``, skipping hidden and
    backup/staging/report directories so only active data folders are read."""
    root = Path(root)
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if _active_dir(d))
        for name in sorted(filenames):
            if name.startswith(".") or ".bak" in name:
                continue
            files.append(Path(dirpath) / name)
    return files


def read_records_file(path: Path) -> tuple[list[dict], list[str]]:
    """Parse one corpus file. Returns (records, errors)."""
    records: list[dict] = []
    errors: list[str] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return [], [f"{path.name}: unreadable: {e}"]
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return [], []
    first = lines[0].lstrip()
    if first.startswith("{") or first.startswith("["):
        for i, line in enumerate(lines, 1):
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                # whole-file JSON array on one line
                try:
                    arr = json.loads(text)
                    if isinstance(arr, list):
                        return [r for r in arr if isinstance(r, dict)], []
                except Exception:
                    pass
                errors.append(f"{path.name}:{i}: bad JSON")
                continue
            if isinstance(obj, dict):
                records.append(obj)
            else:
                errors.append(f"{path.name}:{i}: non-object JSON")
    else:
        errors.append(f"{path.name}: not JSONL content (first line not JSON)")
    return records, errors


def load_corpus(directory: Path | None = None) -> tuple[list[dict], list[str], dict[str, int]]:
    """Load all record files in a corpus dir.

    Returns (records, errors, per_file_counts). First occurrence of a
    record_id wins; later duplicates are reported as errors.
    """
    records: list[dict] = []
    errors: list[str] = []
    counts: dict[str, int] = {}
    seen: set[str] = set()
    for path in iter_source_files(directory):
        recs, errs = read_records_file(path)
        errors.extend(errs)
        counts[path.name] = len(recs)
        for r in recs:
            rid = str(r.get("record_id") or "")
            if rid and rid in seen:
                errors.append(f"{path.name}: duplicate record_id {rid}")
                continue
            if rid:
                seen.add(rid)
            records.append(r)
    return records, errors, counts


def word_count(text: str | None) -> int:
    return len(re.findall(r"\S+", text or ""))


def validate_record(r: dict) -> list[str]:
    """Return list of problems for one record (empty = clean)."""
    problems = []
    rid = str(r.get("record_id") or "")
    if not rid:
        problems.append("missing record_id")
    elif not re.fullmatch(r"[a-z][a-z0-9_]*_\d+", rid):
        problems.append(f"nonstandard record_id {rid!r}")
    for f in REQUIRED_FIELDS:
        if f not in r:
            problems.append(f"missing field {f}")
    if not str(r.get("question") or "").strip():
        problems.append("empty question")
    ans = str(r.get("answer") or "")
    if not ans.strip():
        problems.append("empty answer")
    elif word_count(ans) < 200:
        problems.append(f"answer only {word_count(ans)}w (<200)")
    topic = str(r.get("topic") or "")
    if not topic.strip():
        problems.append("empty topic")
    elif topic not in CANON_TOPICS:
        problems.append(f"non-canonical topic {topic!r}")
    if r.get("record_type") not in (None, "", "knowledge.qa"):
        problems.append(f"unexpected record_type {r.get('record_type')!r}")
    return problems


def audit_corpus(directory: Path | None = None) -> dict:
    """Full audit of a corpus directory -> stats dict for RDMW/reports."""
    records, errors, counts = load_corpus(directory)
    per_record = {}
    topic_hist: dict[str, int] = {}
    wc_hist = {"<200": 0, "200-399": 0, "400-599": 0, "600-899": 0, "900+": 0}
    prefix_hist: dict[str, int] = {}
    problem_records = []
    for r in records:
        rid = str(r.get("record_id") or "?")
        probs = validate_record(r)
        per_record[rid] = probs
        if probs:
            problem_records.append({"record_id": rid, "problems": probs})
        topic = str(r.get("topic") or "(none)")
        topic_hist[topic] = topic_hist.get(topic, 0) + 1
        wc = word_count(str(r.get("answer") or ""))
        bucket = "<200" if wc < 200 else "200-399" if wc < 400 else "400-599" if wc < 600 else "600-899" if wc < 900 else "900+"
        wc_hist[bucket] += 1
        prefix = re.match(r"[a-z]+", rid)
        if prefix:
            prefix_hist[prefix.group(0)] = prefix_hist.get(prefix.group(0), 0) + 1
    wcs = [word_count(str(r.get("answer") or "")) for r in records]
    return {
        "directory": str(directory or source_dir()),
        "file_counts": counts,
        "total_records": len(records),
        "total_files": len(counts),
        "parse_errors": errors,
        "duplicate_or_load_errors": [e for e in errors if "duplicate" in e],
        "answer_words": {
            "min": min(wcs) if wcs else 0,
            "median": sorted(wcs)[len(wcs) // 2] if wcs else 0,
            "max": max(wcs) if wcs else 0,
            "histogram": wc_hist,
        },
        "topics": dict(sorted(topic_hist.items(), key=lambda kv: -kv[1])),
        "id_prefixes": dict(sorted(prefix_hist.items(), key=lambda kv: -kv[1])),
        "problem_count": len(problem_records),
        "problem_records": problem_records,
    }


def write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8",
    )


def backup(path: Path) -> Path:
    bak_dir = path.parent / BACKUP_DIR_NAME
    bak_dir.mkdir(parents=True, exist_ok=True)
    bak = bak_dir / (path.name + ".bak")
    if path.exists():
        bak.write_bytes(path.read_bytes())
    return bak
