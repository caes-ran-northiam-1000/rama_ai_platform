# Agent document tools

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Scoped read/propose/approved write.

## Rama integration review
Reuse canonical AgentRuntime, ToolGateway, document API and durable jobs. No bypass of approvals, owner scope or revisions. Test denied access, injection, expired approval and audit.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
9. Document tools for the agent loop

These give run_agent the ability to read and edit a document safely. Reading and proposing are low-risk. Direct writes require human approval. Everything the tools return goes through run_agent's untrusted fence.

python
# rama_server/agent/doc_tools.py
from __future__ import annotations
import asyncio
from pydantic import BaseModel, Field
from ..db import tx
from ..v5.docs.coauthor import DocWriter
from ..v5.docs.model import Replace
from ..v5.docs.service import BLOCKS, load, store_suggestion
from .loop import Tool

class NoArgs(BaseModel): pass
class BlockArg(BaseModel):
    block_id: str = Field(max_length=64)
class ProposeArgs(BaseModel):
    block_id: str = Field(max_length=64)
    new_text: str = Field(max_length=20_000)
    rationale: str = Field(default="", max_length=300)
class AppendArgs(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    heading: str = Field(max_length=200)
    paragraphs: list[str] = Field(min_length=1, max_length=20)

def make_doc_tools(doc_id: str, owner: str) -> dict[str, Tool]:
    def blocks():
        with tx() as db:
            return BLOCKS.validate_json(load(db, doc_id, owner)["blocks"])

    async def outline(_: NoArgs) -> str:
        bs = await asyncio.to_thread(blocks)
        return "\n".join(f"{b.id} [{b.type}] {b.text[:80]!r}" for b in bs) or "(empty document)"

    async def read_block(a: BlockArg) -> str:
        b = next((b for b in await asyncio.to_thread(blocks) if b.id == a.block_id), None)
        return b.text[:6000] if b else "No such block."

    async def propose(a: ProposeArgs) -> str:
        b = next((b for b in await asyncio.to_thread(blocks) if b.id == a.block_id), None)
        if not b:
            return "No such block."
        op = Replace(op="replace", id=b.id, text=a.new_text, base_rev=b.rev)      # rev read now, so it goes stale if the user edits
        sid = await asyncio.to_thread(store_suggestion, doc_id, owner, [op], author="rama", rationale=a.rationale)
        return f"Suggestion {sid} created. The user will review it."

    writer = DocWriter(doc_id, owner)
    async def append(a: AppendArgs) -> str:
        v = await writer.append_section(f"agent-{a.key}", a.heading, a.paragraphs)
        return f"Appended as version {v}."

    tools = [
        Tool("outline", "List block ids with a short preview.", NoArgs, outline),
        Tool("read_block", "Read the text of one block by id.", BlockArg, read_block),
        Tool("propose_replace", "Suggest new text for one block. The user must accept it.", ProposeArgs, propose),
        Tool("append_section", "Append a heading and paragraphs to the end of the document.", AppendArgs, append, needs_approval=True),
    ]
    return {t.name: t for t in tools}

Wire it like this: run_agent(llm, make_doc_tools(doc_id, user.id), goal, emit=job.emit, approve=ask_user). The approve callback becomes an SSE event and a confirm dialog in the panel, as before. If an append_section key collides with existing block ids, the tool fails and the agent sees "Tool error: AppError". Tell the agent in the goal prompt to use a fresh key.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
