# Token-budgeted context assembly

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Pinned instructions, recent turns, rolling summaries and bounded context.

## Rama integration review
Use canonical context/runtime and explicit scope. Do not dump history or silently inject private notes. Summaries are lossy aids, not source of truth. Test budget, truncation, refresh and scope isolation.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
5. Token-budgeted context assembler with a rolling summary

Long chats fail quietly when context overflows. This keeps pinned instructions, the recent turns and the highest-priority evidence. Older turns are compressed into a rolling summary. It also returns a report of what was included and what was dropped.

python
# rama_server/agent/context.py
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Awaitable, Callable

@dataclass(frozen=True)
class Section:
    name: str
    text: str
    priority: int = 0            # higher = kept first
    pinned: bool = False         # always included

@dataclass(frozen=True)
class Turn:
    role: str                    # "user" | "assistant"
    content: str

@dataclass
class Assembled:
    messages: list[dict]
    summary: str
    report: dict = field(default_factory=dict)

async def assemble(
    *, system: str, sections: list[Section], history: list[Turn], query: str,
    budget: int, count: Callable[[str], int],
    summarize: Callable[[list[Turn], str], Awaitable[str]],
    prior_summary: str = "", reserve_output: int = 1024,
    keep_recent: int = 6, summary_cap: int = 600,
) -> Assembled:
    free = budget - reserve_output - count(system) - count(query)
    kept_secs: list[Section] = []
    dropped: list[str] = []

    for s in (s for s in sections if s.pinned):
        kept_secs.append(s); free -= count(s.text)

    recent = history[-keep_recent:]
    older = history[:-keep_recent] if len(history) > keep_recent else []
    free -= sum(count(t.content) for t in recent)

    summary = prior_summary
    if older:
        summary = (await summarize(older, prior_summary))[: summary_cap * 6]   # rough char cap
    free -= count(summary) if summary else 0

    for s in sorted((s for s in sections if not s.pinned), key=lambda s: -s.priority):
        n = count(s.text)
        if n <= free:
            kept_secs.append(s); free -= n
        else:
            dropped.append(s.name)

    sys_text = system + "".join(f"\n\n## {s.name}\n{s.text}" for s in kept_secs)
    if summary:
        sys_text += f"\n\n## Earlier conversation (summary)\n{summary}"
    msgs = [{"role": "system", "content": sys_text},
            *({"role": t.role, "content": t.content} for t in recent),
            {"role": "user", "content": query}]
    return Assembled(msgs, summary, {
        "included": [s.name for s in kept_secs],
        "dropped": dropped,
        "summarized_turns": len(older),
        "tokens_free": free,
    })

Store summary per conversation (backend-owned and account-scoped) and pass it back as prior_summary, so each turn summarizes only the newly aged-out turns. If tokens_free goes negative, the pinned sections plus recent turns alone exceed the budget. Treat that as a bug to fix, not something to trim silently.

How they stitch together
query ─► #1 retrieve/fuse/pack ─► sections ─► #5 assemble ─► #4 agent loop (uses #3 for every step)
                                                                   │
answer + passages ──────────────────────────────► #2 grounding gate ─► badges in the block payload

I can add a retrieval-eval harness (golden set, per-change regression report) or a semantic cache with safe invalidation next. I can also take any one block and match it to your chat.py and v5/research code if you paste those.

now are you aware of claude's webapp right panel and all of its features?
if not search for them, it allows editing docs, side by side communication with chatbot, allowing both user and chatbot to edit together. It allows viewing attachment files, create new files as well and fill them up as research or conversation follows, etc etc etc.

Yes, I know it in outline, and the search filled in the current details. Anthropic calls it the artifact panel, and as of September 2026 it also hosts Claude Docs.

What the panel does

Side-by-side layout: The artifact appears in a dedicated window to the right of the main chat. You can edit it, come back to it, and share it with others. 
anthropic
claude
Three ways to edit: You can edit on the canvas, leave a comment for Claude, or ask in the conversation. For Markdown documents you can highlight text, click "Edit with Claude" and type a request, and Claude changes it right where you marked it. 
claude
claude
Claude Docs (beta, launched 16 Sept 2026): These are living documents written with Claude and the people you work with. They can include headings, tables, and other formatting, and can have more than one tab. Every change is attributed to whoever made it, whether a person or Claude. You can type changes yourself, ask Claude to revise a section, or mention it in a comment, while colleagues with editing access work on the same document. 
claude
techmymoney
Conversation context flows into the doc: The files you attached, the connectors wired up and the skills installed are available to the document as it is being written. 
aicodex
Other artifact types: Every artifact gets a link, private by default until you're ready to share. Slides and Design also open in the same panel. Users can ask Claude to create a presentation, edit individual slides, present directly from Claude, or download the deck as a PowerPoint or PDF. Docs can export to Word, PDF or Google Docs. 
claude
Axios
Known limits: Version history isn't available yet, and charts don't refresh automatically. On mobile you can request and view documents, but editing and sharing need web or desktop. Docs is also not available on the Free plan. 
techmymoney
claude

I found no clear source for how attachments are previewed in the panel, so I'm not claiming anything about that.

What this means for Rama

Your plan keeps the right panel disabled until its backend contracts are ready, which is the right call. Claude's version rests on a few backend pieces:

A document model with stable block IDs. This is your block contract from the code blocks, extended with per-block authorship (user, Rama or agent).
A single-writer edit protocol. Start with optimistic versioning: each edit carries a base_version, and a stale edit returns 409 with the current state. Real-time co-editing needs a CRDT or OT, so treat it as a later phase.
AI edits as suggestions. Rama's changes arrive as proposed diffs that the user accepts or rejects. This pairs with your tracked-AI-changes idea and the diff parser.
Selection-scoped requests. The client sends the document ID, block ID, text range and instruction. This is the "Edit with Claude" pattern.
Create and fill as research runs. A job creates the doc, then appends sections as each stage finishes, using the SSE job events you already have.
Attachment viewing. Use the authorised asset route and the SHA-256 verification you already have, with previews limited to safe types.

Do you want me to write the backend and frontend code blocks for this next? I'd start with the document and suggestion model plus the versioned edit endpoint, since the rest depends on it.

Sources: What are artifacts and how do I use them?, Get started with Claude Docs, Axios on the Docs launch

Give Five best clash code modules/ code blocks artefacts or code frames with which I could implement those features as  building blocks

Five modules that build the shared document panel: a document model, an API with live sync, an AI co-author, a client sync layer, and the panel UI. They assume your earlier blocks (tx(), AppError, current_user, the generate helper, the api() client, the scoped storage helpers). Nothing here has been run, so check paths and imports against your repo.

Design choice: Each block has a stable ID and a revision number. Edits are per-block with optimistic concurrency, so concurrent edits to the same block surface as a conflict instead of being silently merged. This is simple and honest. Real character-level co-editing would need a CRDT, which is a later phase.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
