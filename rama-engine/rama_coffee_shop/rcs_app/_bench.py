"""rcs_app benchmark — TTFT/tok-s on stream_raw (report_900 Batch 5)."""
from __future__ import annotations

import time
from dataclasses import dataclass

PROMPTS = ["What is 2+2?", "Explain photosynthesis briefly.", "Name three colors."]


@dataclass
class BenchResult:
    prompt: str
    ttft_ms: float
    elapsed_ms: float
    tokens: int
    tok_s: float


def bench_stream_raw(backend, prompts=PROMPTS, max_tokens=64) -> list[BenchResult]:
    """Time stream_raw on a loaded CoffeeBackend."""
    out = []
    for p in prompts:
        prompt = f"User: {p}\nRama:"
        t0 = time.perf_counter(); ttft = None; ntok = 0
        for ev in backend.stream_raw(prompt):
            if getattr(ev, "elapsed", None) is not None and ev.role == "assistant":
                break  # ChatTurn final
            if getattr(ev, "text", None):
                if ttft is None:
                    ttft = time.perf_counter() - t0
                ntok += 1
        el = time.perf_counter() - t0
        out.append(BenchResult(p[:40], round((ttft or el) * 1000), round(el * 1000),
                              ntok, round(ntok / max(el, 1e-6), 1)))
    return out
