# Resizable work panel

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Accessible split panel, keyboard resizing and scoped preferences.

## Rama integration review
Contextual panel remains disabled until contracts and real flows are ready. Reuse canonical shell/design system. Test keyboard, pointer, mobile, focus and preference scope.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
5. The panel shell: resizable split, tabs, selection toolbar, suggestion cards
tsx
// src/components/panel/WorkPanel.tsx
import { useCallback, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { z } from 'zod'
import { readPref, writePref } from '../../lib/storage/scoped'

const Width = z.number().min(28).max(70)
const clamp = (n: number) => Math.min(70, Math.max(28, n))

export function SplitLayout({ chat, panel }: { chat: ReactNode; panel: ReactNode }) {
  const root = useRef<HTMLDivElement>(null)
  const [pct, setPct] = useState(() => readPref('panelWidth', Width, 45))
  const commit = useCallback((n: number) => { const v = clamp(n); setPct(v); writePref('panelWidth', v) }, [])

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!e.currentTarget.hasPointerCapture(e.pointerId) || !root.current) return
    const r = root.current.getBoundingClientRect()
    setPct(clamp(((r.right - e.clientX) / r.width) * 100))
  }
  const onKey = (e: KeyboardEvent) => {
    const step = e.shiftKey ? 8 : 2
    if (e.key === 'ArrowLeft') { e.preventDefault(); commit(pct + step) }
    if (e.key === 'ArrowRight') { e.preventDefault(); commit(pct - step) }
    if (e.key === 'Home') { e.preventDefault(); commit(28) }
    if (e.key === 'End') { e.preventDefault(); commit(70) }
  }
  return (
    <div ref={root} style={{ display: 'flex', height: '100%', minWidth: 0 }}>
      <section aria-label="Conversation" style={{ flex: 1, minWidth: 0, overflow: 'auto' }}>{chat}</section>
      <div role="separator" aria-orientation="vertical" aria-label="Resize panel" tabIndex={0}
           aria-valuemin={28} aria-valuemax={70} aria-valuenow={Math.round(pct)}
           onKeyDown={onKey}
           onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
           onPointerMove={onPointerMove}
           onPointerUp={() => writePref('panelWidth', pct)}
           style={{ width: 6, cursor: 'col-resize', touchAction: 'none' }} />
      <aside aria-label="Work panel" style={{ width: `${pct}%`, minWidth: 0, overflow: 'auto' }}>{panel}</aside>
    </div>
  )
}

export function PanelTabs({ tabs }: { tabs: { id: string; label: string; body: ReactNode }[] }) {
  const [active, setActive] = useState(tabs[0]?.id)
  return (
    <>
      <div role="tablist" aria-label="Panel views">
        {tabs.map((t) => (
          <button key={t.id} role="tab" id={`tab-${t.id}`} aria-selected={t.id === active} aria-controls={`pane-${t.id}`}
                  tabIndex={t.id === active ? 0 : -1} onClick={() => setActive(t.id)}>{t.label}</button>
        ))}
      </div>
      {tabs.map((t) => (
        <div key={t.id} role="tabpanel" id={`pane-${t.id}`} aria-labelledby={`tab-${t.id}`} hidden={t.id !== active}>{t.body}</div>
      ))}
    </>
  )
}
tsx
// src/components/panel/useBlockSelection.ts
// Offsets are exact only when each block is rendered as plain text (no Markdown transform) inside [data-block-id].
import { useEffect, useState, type RefObject } from 'react'

export interface BlockSel { blockId: string; start: number; end: number; rect: DOMRect }
const blockOf = (n: Node) => (n instanceof Element ? n : n.parentElement)?.closest<HTMLElement>('[data-block-id]') ?? null

export function useBlockSelection(root: RefObject<HTMLElement>): BlockSel | null {
  const [sel, setSel] = useState<BlockSel | null>(null)
  useEffect(() => {
    const onChange = () => {
      const s = document.getSelection()
      if (!s || s.rangeCount === 0 || s.isCollapsed || !root.current) return setSel(null)
      const r = s.getRangeAt(0)
      const el = blockOf(r.startContainer)
      if (!el || el !== blockOf(r.endContainer) || !root.current.contains(el)) return setSel(null)  // one block at a time
      const pre = document.createRange()
      pre.selectNodeContents(el); pre.setEnd(r.startContainer, r.startOffset)
      const start = pre.toString().length
      setSel({ blockId: el.dataset.blockId!, start, end: start + r.toString().length, rect: r.getBoundingClientRect() })
    }
    document.addEventListener('selectionchange', onChange)
    return () => document.removeEventListener('selectionchange', onChange)
  }, [root])
  return sel
}
tsx
// src/components/panel/DocPane.tsx
import { useRef, useState } from 'react'
import { z } from 'zod'
import { api } from '../../lib/api/client'
import { useDocSync } from '../../lib/docs/useDocSync'
import { textOf } from '../../lib/docs/reducer'
import { useBlockSelection } from './useBlockSelection'

export default function DocPane({ docId }: { docId: string }) {
  const { state, edit, accept, reject } = useDocSync(docId)
  const body = useRef<HTMLDivElement>(null)
  const sel = useBlockSelection(body)
  const [ask, setAsk] = useState('')
  const [busy, setBusy] = useState(false)
  const doc = state.doc

  if (state.error === 403 || state.error === 404) return <p role="alert">This document is not available to you.</p>
  if (!doc) return <div className="skeleton" role="status" aria-label="Loading document" />

  async function askRama() {
    if (!sel || !ask.trim()) return
    setBusy(true)
    try {
      await api(`/api/v5/docs/${docId}/edit-selection`, z.unknown(),
        { method: 'POST', json: { block_id: sel.blockId, start: sel.start, end: sel.end, instruction: ask } })
      setAsk('')
    } finally { setBusy(false) }                       // the suggestion arrives via the SSE "suggestions" event
  }

  return (
    <article aria-label={doc.title}>
      <h2>{doc.title}</h2>
      <div ref={body}>
        {doc.blocks.map((b) => (
          <div key={b.id} data-block-id={b.id} data-author={b.author} style={{ whiteSpace: 'pre-wrap' }}
               contentEditable suppressContentEditableWarning role="textbox" aria-multiline="true"
               aria-label={`${b.type} by ${b.author}`}
               onBlur={(e) => { const t = e.currentTarget.innerText; if (t !== b.text) edit(b.id, t) }}>
            {textOf(state, b)}
          </div>
        ))}
      </div>
      {state.conflicts.length > 0 && (
        <p role="alert">Someone changed {state.conflicts.length} block(s) while you were editing. Your text is kept; copy it before re-editing.</p>
      )}
      {sel && (
        <form role="dialog" aria-label="Ask Rama to edit the selection" onSubmit={(e) => { e.preventDefault(); void askRama() }}
              style={{ position: 'fixed', top: sel.rect.bottom + 8, left: Math.max(8, sel.rect.left) }}>
          <input value={ask} onChange={(e) => setAsk(e.target.value)} placeholder="Edit with Rama…" aria-label="Instruction" maxLength={1000} />
          <button disabled={busy || !ask.trim()}>{busy ? 'Working…' : 'Suggest'}</button>
        </form>
      )}
      <h3>Suggestions ({doc.suggestions.length})</h3>
      {doc.suggestions.map((sg) => (
        <section key={sg.id} aria-label={`Suggestion from ${sg.author}`}>
          {sg.rationale && <p>{sg.rationale}</p>}
          {sg.ops.map((o, i) => o.op === 'replace' && (
            <div key={i}>
              <del><span className="sr-only">Before: </span>{doc.blocks.find((b) => b.id === o.id)?.text}</del>
              <ins><span className="sr-only">After: </span>{o.text}</ins>
            </div>
          ))}
          <button onClick={() => void accept(sg.id)}>Accept</button>
          <button onClick={() => void reject(sg.id)}>Reject</button>
        </section>
      ))}
    </article>
  )
}

Compose the layout with <SplitLayout chat={<Chat/>} panel={<PanelTabs tabs={[{id:'doc',label:'Document',body:<DocPane docId={id}/>},{id:'files',label:'Files',body:<Attachments/>}]}/>}/>. For the Files tab, reuse your AssetImage for images and show a file card with a download link for everything else.

Caveats on this block:

The contentEditable pane with offset-based selection is the quickest start. If you move to rich Markdown rendering inside blocks, switch to a <textarea> per block and use selectionStart and selectionEnd, because the DOM offsets would no longer map to the stored text.
The selection toolbar is positioned with fixed coordinates. Re-check it on scroll and on mobile, where a bottom sheet would work better.
Build order
Step	Block	Proof it works
1	#1 model and migrations	test_docs_model.py passes
2	#2 API and SSE	Two browser tabs on one doc see each other's edits
3	#4 sync layer	A stale save shows the conflict banner and keeps the draft
4	#5 panel	Keyboard resize and tab navigation work
5	#3 co-author	A selection edit appears as a suggestion, and accepting it after a manual edit gives 409

Sharing between users is not in here. Every query is owner-scoped, which matches your negative-authorisation rule. Add a membership table and roles only once you have a real sharing contract.

Want me to write the Playwright journey for the two-tab sync and stale-accept cases, or a version-history and diff view on top of the doc_ops log next?

Now 10 more related ones

Ten more blocks that extend the document panel: history, tests, portability, undo, comments, presence, search, previews, agent tools and merge. They build on the previous five and on your earlier tx(), AppError, current_user, run_agent and api() pieces. Nothing here has been run.

A bug in my previous answer. My reject route returns 204 with no body, but your Part 2 api() always calls res.json(), which throws on an empty body. Change reject to return {"ok": True} with status 200. The routes in this answer return JSON for the same reason.

Two small model patches the blocks below rely on:

python
# model.py: Block gains a heading level (default keeps old data valid)
level: int = Field(default=1, ge=1, le=6)

# router.py: OpsIn must reject reserved idempotency prefixes, or a client can forge undo/suggestion keys
from pydantic import field_validator
@field_validator("idem_key")
@classmethod
def _reserved(cls, v):
    if v and v.split(":")[0] in {"undo", "redo", "sug"}:
        raise ValueError("reserved idempotency prefix")
    return v
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
