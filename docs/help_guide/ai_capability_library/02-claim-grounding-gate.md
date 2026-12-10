# Claim-level grounding gate

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Low-cost lexical triage followed by a model/NLI support judge.

## Rama integration review
Lexical overlap is not proof of entailment. Calibrate and measure false positives/negatives. Tie claims to exact passages and source revisions; citation resolution is not support.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
2. Grounding gate: claim-level verification with a cost cascade

Your pipeline's verify() checks that cited IDs exist. This block checks that the cited text actually supports each sentence. Cheap lexical and number checks decide the easy cases. The LLM judge is called only for the ambiguous middle, which keeps cost down.

python
# rama_server/v5/grounding.py
from __future__ import annotations
import re
from dataclasses import dataclass
from enum import Enum
from typing import Awaitable, Callable

class Verdict(str, Enum):
    SUPPORTED = "supported"
    WEAK = "weak"
    UNSUPPORTED = "unsupported"
    UNCITED = "uncited"

# judge(claim, passages) -> 0..1 support score. Plug in an LLM or NLI model.
Judge = Callable[[str, list[str]], Awaitable[float]]

STOP = frozenset("the a an of to and or in on for with is are was were be by as at it this that from has have had".split())
WORD = re.compile(r"[\w\u0900-\u097F]+", re.UNICODE)       # Latin + Devanagari
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
CITE = re.compile(r"\[(\d+)\]")

@dataclass(slots=True)
class ClaimCheck:
    text: str
    cites: list[int]
    verdict: Verdict
    score: float

def _words(s: str) -> set[str]:
    return {w.lower() for w in WORD.findall(s) if len(w) > 2 and w.lower() not in STOP}

def _nums(s: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in NUM.findall(s)}

def lexical_support(claim: str, passages: list[str]) -> float:
    """Share of the claim's content words found in the evidence. Any number absent from the evidence caps the score."""
    evidence = " ".join(passages)
    cw = _words(CITE.sub("", claim))
    if not cw:
        return 1.0
    if not _nums(CITE.sub("", claim)) <= _nums(evidence):
        return 0.0
    return len(cw & _words(evidence)) / len(cw)

def split_claims(answer: str) -> list[str]:
    out = []
    for block in re.split(r"\n{2,}", answer):
        if block.lstrip().startswith(("```", "#", "|")):
            continue                                         # code, headings, tables are not claims
        out += [s.strip() for s in re.split(r"(?<=[.!?])\s+", block) if len(s.split()) >= 4]
    return out

async def check_answer(answer: str, passages: dict[int, str], judge: Judge | None = None,
                       *, hi: float = 0.8, lo: float = 0.25) -> list[ClaimCheck]:
    results: list[ClaimCheck] = []
    for claim in split_claims(answer):
        cites = [int(c) for c in CITE.findall(claim)]
        valid = [c for c in cites if c in passages]
        if not valid:
            results.append(ClaimCheck(claim, cites, Verdict.UNCITED, 0.0)); continue
        ev = [passages[c] for c in valid]
        s = lexical_support(claim, ev)
        if s >= hi:
            v = Verdict.SUPPORTED
        elif s < lo and not judge:
            v = Verdict.UNSUPPORTED
        elif judge:                                           # ambiguous band or very low: ask the judge
            s = await judge(CITE.sub("", claim), ev)
            v = Verdict.SUPPORTED if s >= 0.7 else Verdict.WEAK if s >= 0.4 else Verdict.UNSUPPORTED
        else:
            v = Verdict.WEAK
        results.append(ClaimCheck(claim, cites, v, round(s, 3)))
    return results
python
# tests/test_grounding.py
import pytest
from rama_server.v5.grounding import check_answer, Verdict

@pytest.mark.asyncio
async def test_number_mismatch_is_unsupported():
    r = await check_answer("The device weighs 12 kilograms in total [1].", {1: "The device weighs 15 kilograms in total."})
    assert r[0].verdict is Verdict.UNSUPPORTED

@pytest.mark.asyncio
async def test_uncited_claim_is_flagged():
    r = await check_answer("This sentence makes a claim without any source.", {})
    assert r[0].verdict is Verdict.UNCITED

Send the ClaimCheck list to the client as a block field. The UI renders the verified, weak, unsupported and uncited badges from it. Never let the UI compute these itself.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
