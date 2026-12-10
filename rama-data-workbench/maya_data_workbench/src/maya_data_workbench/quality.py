"""Quality validation and analysis for records."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from statistics import median
from typing import Any, Iterable


class QualityEngine:
    """Deterministic, explainable data-quality checks; scores are heuristics."""

    def validate(self, records: Iterable[Any], *, schema0: bool = False) -> dict:
        """Validate records and return quality report."""
        rows = list(records)
        issues = []
        ids = Counter()
        fingerprints = Counter()
        lengths = []
        types = Counter()
        languages = Counter()
        topics = Counter()
        missing = Counter()

        for i, r in enumerate(rows):
            if not isinstance(r, dict):
                issues.append({
                    'index': i,
                    'severity': 'error',
                    'code': 'not_object',
                    'message': 'Record is not an object'
                })
                continue

            rid = str(r.get('record_id') or '').strip()
            if not rid:
                missing['record_id'] += 1
            else:
                ids[rid] += 1

            text = ' '.join(str(r.get(k) or '') for k in ('question', 'answer', 'context', 'text'))
            if isinstance(r.get('messages'), list):
                text += ' ' + ' '.join(
                    str(m.get('content') or '') for m in r['messages'] if isinstance(m, dict)
                )

            if not text.strip():
                issues.append({
                    'index': i,
                    'record_id': rid,
                    'severity': 'error',
                    'code': 'empty_content',
                    'message': 'No usable text content'
                })

            lengths.append(len(text.split()))
            types[str(r.get('record_type') or 'unknown')] += 1
            languages[str(r.get('language') or 'unspecified')] += 1
            topics[str(r.get('topic') or 'unspecified')] += 1

            for field in ('question', 'answer'):
                if field in r and not str(r.get(field) or '').strip():
                    missing[field] += 1

            fp = hashlib.sha256(
                re.sub(r'\s+', ' ', text).strip().casefold().encode()
            ).hexdigest()
            fingerprints[fp] += 1

            if schema0:
                # Schema 0 validation would go here
                pass

        duplicate_ids = {k: v for k, v in ids.items() if v > 1}
        duplicate_content = sum(v - 1 for v in fingerprints.values() if v > 1)

        split_groups = defaultdict(set)
        for r in rows:
            if isinstance(r, dict) and r.get('record_id') and r.get('split'):
                split_groups[str(r['record_id'])].add(str(r['split']).casefold())

        leakage = {k: sorted(v) for k, v in split_groups.items() if len(v) > 1}

        n = max(1, len(rows))
        completeness = max(0, 100 - 100 * sum(missing.values()) / (n * 2))
        uniqueness = max(0, 100 - 100 * (
            sum(v - 1 for v in duplicate_ids.values()) + duplicate_content
        ) / n)
        structural = max(0, 100 - 100 * sum(x['severity'] == 'error' for x in issues) / n)
        schema_score = max(0, 100 - 100 * len(
            [x for x in issues if x['code'] == 'schema0']
        ) / n)
        content = max(0, 100 - 100 * sum(not x for x in lengths) / n)
        consistency = max(0, 100 - 100 * len(leakage) / n)

        weights = {
            'structural_validity': .20,
            'completeness': .15,
            'uniqueness': .15,
            'language_quality': .10,
            'content_consistency': .15,
            'schema_consistency': .10,
            'information_quality': .15
        }

        dims = {
            'structural_validity': structural,
            'completeness': completeness,
            'uniqueness': uniqueness,
            'language_quality': 100 if len(languages) <= 1 else max(50, 100 - 5 * (len(languages) - 1)),
            'content_consistency': consistency,
            'schema_consistency': schema_score,
            'information_quality': content
        }

        score = round(sum(dims[k] * v for k, v in weights.items()), 1)

        return {
            'records': len(rows),
            'score': score,
            'dimensions': {k: round(v, 1) for k, v in dims.items()},
            'weights': weights,
            'issues': issues,
            'duplicate_ids': duplicate_ids,
            'duplicate_content_count': duplicate_content,
            'split_leakage': leakage,
            'missing_fields': dict(missing),
            'record_types': dict(types),
            'languages': dict(languages),
            'topics': dict(topics),
            'word_count': sum(lengths),
            'lengths': {
                'min': min(lengths, default=0),
                'median': median(lengths) if lengths else 0,
                'max': max(lengths, default=0)
            },
            'score_note': 'Heuristic quality indicator; it does not establish factual accuracy.'
        }

    def exact_duplicates(self, records):
        """Find groups of exact duplicate records."""
        groups = defaultdict(list)
        for i, r in enumerate(records):
            text = json.dumps(r, sort_keys=True, ensure_ascii=False, default=str)
            groups[hashlib.sha256(text.encode()).hexdigest()].append(i)
        return [v for v in groups.values() if len(v) > 1]

    def near_duplicates(self, records, threshold=0.92, field='answer', limit=5000):
        """Find near-duplicate records based on field similarity."""
        if not 0 < threshold <= 1:
            raise ValueError('threshold must be in (0,1]')

        rows = list(records)
        if len(rows) > limit:
            raise ValueError(f'Near-duplicate scan limited to {limit} records')

        texts = [
            re.sub(r'\s+', ' ', str(r.get(field, '') if isinstance(r, dict) else '')).strip().casefold()
            for r in rows
        ]

        found = []
        for i, a in enumerate(texts):
            if not a:
                continue
            for j in range(i + 1, len(texts)):
                b = texts[j]
                if b and SequenceMatcher(None, a, b).ratio() >= threshold:
                    found.append({
                        'left': i,
                        'right': j,
                        'similarity': round(SequenceMatcher(None, a, b).ratio(), 4)
                    })
        return found

    def contradiction_candidates(self, records):
        """Flag repeated/near-identical prompts with different answers for human review."""
        buckets = defaultdict(list)
        for i, r in enumerate(records):
            if not isinstance(r, dict):
                continue
            q = re.sub(r"\s+", " ", str(r.get("question") or "")).strip().casefold()
            a = re.sub(r"\s+", " ", str(r.get("answer") or "")).strip().casefold()
            if q and a:
                buckets[q].append((i, a, r.get("record_id")))

        return [
            {
                "question": q,
                "records": [
                    {"index": i, "record_id": rid, "answer": answer}
                    for i, answer, rid in entries
                ],
                "reason": "same normalized question has different answers"
            }
            for q, entries in buckets.items()
            if len({a for _, a, _ in entries}) > 1
        ]

    def coverage_report(self, records, expected_topics):
        """Generate coverage report for expected topics."""
        rows = list(records)
        observed = Counter(
            str(r.get("topic") or "unspecified").casefold()
            for r in rows if isinstance(r, dict)
        )
        expected = [str(x) for x in expected_topics]

        return {
            "expected": expected,
            "observed": dict(observed),
            "missing": [x for x in expected if observed.get(x.casefold(), 0) == 0],
            "underrepresented": [
                {"topic": x, "count": observed.get(x.casefold(), 0)}
                for x in expected if 0 < observed.get(x.casefold(), 0) < 3
            ]
        }

    def training_readiness(self, records, *, required_fields=("record_type",), max_tokens=None):
        """Check if records are ready for training."""
        rows = list(records)
        issues = []

        for i, r in enumerate(rows):
            if not isinstance(r, dict):
                issues.append({"index": i, "issue": "not_object"})
                continue

            for field in required_fields:
                if not r.get(field):
                    issues.append({"index": i, "issue": "missing_field", "field": field})

            if r.get("record_type") == "knowledge.qa":
                if not str(r.get("question") or "").strip():
                    issues.append({"index": i, "issue": "missing_question"})
                if not str(r.get("answer") or "").strip():
                    issues.append({"index": i, "issue": "missing_answer"})

            if r.get("record_type") == "conversation.sft":
                msgs = r.get("messages")
                roles = [m.get("role") for m in msgs if isinstance(m, dict)] if isinstance(msgs, list) else []
                if "user" not in roles or "assistant" not in roles:
                    issues.append({"index": i, "issue": "invalid_conversation_roles"})
                text = " ".join(str(m.get("content") or "") for m in msgs if isinstance(m, dict)) if isinstance(msgs, list) else ""
            else:
                text = " ".join(str(r.get(k) or "") for k in ("question", "answer", "context"))

            estimate = max(1, (len(text) + 3) // 4)
            if max_tokens and estimate > max_tokens:
                issues.append({
                    "index": i,
                    "issue": "context_length_exceeded",
                    "estimated_tokens": estimate
                })

        return {
            "records": len(rows),
            "ready": not issues,
            "issue_count": len(issues),
            "issues": issues,
            "profile": "supervised-finetuning"
        }

    def normalize(self, text, *, unicode_form='NFC', collapse_whitespace=True, strip=True):
        """Normalize text."""
        value = unicodedata.normalize(unicode_form, str(text))
        if collapse_whitespace:
            value = re.sub(r'\s+', ' ', value)
        return value.strip() if strip else value
