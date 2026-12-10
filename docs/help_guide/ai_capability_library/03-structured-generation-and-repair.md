# Structured generation and repair

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Typed model output validation with bounded repair.

## Rama integration review
Server validation remains authoritative. Bound attempts/tokens; repair must not relax safety, permissions or schema. Test malformed, incomplete, repeated-invalid, timeout and budget cases.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
3. Structured output with a repair loop

Every agent, router and extractor needs reliable JSON. This extracts the first balanced object, validates it with Pydantic, and on failure sends the exact validation errors back to the model. Temperature is 0 by default, so attempts differ only through that feedback.

python
# rama_server/llm/structured.py
from __future__ import annotations
import json
from typing import Protocol, TypeVar
from pydantic import TypeAdapter, ValidationError

T = TypeVar("T")
Message = dict[str, str]                       # {"role": "...", "content": "..."}

class LLM(Protocol):
    async def complete(self, messages: list[Message], *, temperature: float = 0.0) -> str: ...

class StructuredOutputError(Exception):
    def __init__(self, attempts: list[str]):
        super().__init__(f"No valid output after {len(attempts)} attempts")
        self.attempts = attempts

def extract_json(text: str) -> str | None:
    """First balanced {...} or [...], ignoring braces inside strings. Handles prose and code fences around it."""
    start = next((i for i, c in enumerate(text) if c in "{["), None)
    if start is None:
        return None
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            esc = (c == "\\" and not esc)
            if c == '"' and not esc:
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in "{[":
            depth += 1
        elif c in "}]":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None

async def generate(llm: LLM, adapter: TypeAdapter[T], messages: list[Message],
                   *, attempts: int = 3, temperature: float = 0.0) -> T:
    convo, raw_outputs = list(messages), []
    for _ in range(attempts):
        raw = await llm.complete(convo, temperature=temperature)
        raw_outputs.append(raw)
        blob = extract_json(raw)
        if blob is None:
            problem = "No JSON object found. Reply with only a JSON object."
        else:
            try:
                return adapter.validate_json(blob)
            except ValidationError as e:
                errs = e.errors(include_url=False, include_input=False)[:8]
                problem = "Your JSON failed validation:\n" + json.dumps(errs, default=str)
        convo += [{"role": "assistant", "content": raw},
                  {"role": "user", "content": problem + "\nReturn corrected JSON only."}]
    raise StructuredOutputError(raw_outputs)
python
# usage
from pydantic import BaseModel, Field
class Plan(BaseModel):
    steps: list[str] = Field(min_length=1, max_length=8)
plan = await generate(llm, TypeAdapter(Plan), [{"role": "user", "content": "Plan: ..."}])

If your provider offers native JSON-schema or tool-calling modes, use them as the first line and keep this as the fallback. Log StructuredOutputError.attempts somewhere access-controlled, since it can contain user content.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
