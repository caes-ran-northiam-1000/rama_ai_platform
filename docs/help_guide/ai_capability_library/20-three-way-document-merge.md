# Three-way document merge

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Base/mine/theirs merge with explicit overlapping conflicts.

## Rama integration review
Never silently choose a winner. Bound complexity and retain drafts until latest-revision resolution. Test disjoint/overlap, Unicode, large input and stale resolution.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
10. Three-way merge for edit conflicts

When a save returns 409, the user's draft is kept but not merged. This word-level 3-way merge combines non-overlapping edits automatically and shows only the real conflicts.

ts
// src/lib/docs/merge3.ts
interface Hunk { start: number; end: number; text: string[] }        // replaces base[start:end] with text
export type Seg = { kind: 'ok'; text: string } | { kind: 'conflict'; mine: string; theirs: string }

const tok = (s: string) => s.match(/\s+|\S+/g) ?? []

function hunks(a: string[], b: string[]): Hunk[] {
  const n = a.length, m = b.length, w = m + 1
  const dp = new Uint32Array((n + 1) * w)
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    dp[i * w + j] = a[i] === b[j] ? dp[(i + 1) * w + j + 1] + 1 : Math.max(dp[(i + 1) * w + j], dp[i * w + j + 1])
  const out: Hunk[] = []
  let i = 0, j = 0, cur: Hunk | null = null
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) { if (cur) { out.push(cur); cur = null } i++; j++; continue }
    cur ??= { start: i, end: i, text: [] }
    if (j < m && (i >= n || dp[i * w + j + 1] >= dp[(i + 1) * w + j])) cur.text.push(b[j++])
    else { cur.end = i + 1; i++ }
  }
  if (cur) out.push(cur)
  return out
}

const render = (B: string[], s: number, e: number, hs: Hunk[]) => {
  let out = '', p = s
  for (const h of hs) { out += B.slice(p, h.start).join('') + h.text.join(''); p = h.end }
  return out + B.slice(p, e).join('')
}

/** base = block text when the user started editing, mine = their draft, theirs = current server text. */
export function merge3(base: string, mine: string, theirs: string): Seg[] {
  const B = tok(base), M = tok(mine), T = tok(theirs)
  if (B.length * Math.max(M.length, T.length) > 4_000_000) return [{ kind: 'conflict', mine, theirs }]   // too big: let the user choose
  const hm = hunks(B, M), ht = hunks(B, T)
  const segs: Seg[] = []
  const ok = (t: string) => {
    if (!t) return
    const last = segs[segs.length - 1]
    if (last?.kind === 'ok') last.text += t; else segs.push({ kind: 'ok', text: t })
  }
  let pos = 0, a = 0, b = 0
  while (a < hm.length || b < ht.length) {
    const x = hm[a], y = ht[b]
    if (x && (!y || x.end < y.start)) { ok(B.slice(pos, x.start).join('') + x.text.join('')); pos = x.end; a++; continue }
    if (y && (!x || y.end < x.start)) { ok(B.slice(pos, y.start).join('') + y.text.join('')); pos = y.end; b++; continue }
    let s = Math.min(x.start, y.start), e = Math.max(x.end, y.end), a2 = a + 1, b2 = b + 1
    for (;;) {                                                   // grow the overlapping cluster; touching edits count as overlapping
      if (hm[a2] && hm[a2].start <= e) { e = Math.max(e, hm[a2].end); a2++; continue }
      if (ht[b2] && ht[b2].start <= e) { e = Math.max(e, ht[b2].end); b2++; continue }
      break
    }
    ok(B.slice(pos, s).join(''))
    const mt = render(B, s, e, hm.slice(a, a2)), tt = render(B, s, e, ht.slice(b, b2))
    if (mt === tt) ok(mt); else segs.push({ kind: 'conflict', mine: mt, theirs: tt })
    pos = e; a = a2; b = b2
  }
  ok(B.slice(pos).join(''))
  return segs
}
ts
// reducer.ts patch: remember the text the user started from
// state: bases: Record<string, string>
case 'draft': {
  const base = s.bases[a.id] ?? s.doc?.blocks.find((b) => b.id === a.id)?.text ?? ''
  return { ...s, bases: { ...s.bases, [a.id]: base }, drafts: { ...s.drafts, [a.id]: a.text },
           conflicts: s.conflicts.filter((c) => c !== a.id) }
}
// in 'sent', when the draft is removed, also delete bases[a.id]
tsx
// src/components/panel/ConflictResolver.tsx
import { useMemo, useState } from 'react'
import { merge3 } from '../../lib/docs/merge3'

type Choice = 'mine' | 'theirs' | 'both'

export function ConflictResolver({ base, mine, theirs, onResolve }:
  { base: string; mine: string; theirs: string; onResolve: (text: string) => void }) {
  const segs = useMemo(() => merge3(base, mine, theirs), [base, mine, theirs])
  const [choice, setChoice] = useState<Record<number, Choice>>({})
  const text = segs.map((s, i) => s.kind === 'ok' ? s.text
    : (choice[i] ?? 'mine') === 'mine' ? s.mine
    : choice[i] === 'theirs' ? s.theirs : s.mine + ' ' + s.theirs).join('')
  return (
    <section aria-label="Resolve editing conflict">
      <p role="status">{segs.some((s) => s.kind === 'conflict')
        ? 'Your changes overlap with someone else’s. Choose for each conflict.' : 'Your changes merged cleanly.'}</p>
      {segs.map((s, i) => s.kind === 'conflict' && (
        <fieldset key={i}>
          <legend>Conflict {i + 1}</legend>
          {(['mine', 'theirs', 'both'] as const).map((c) => (
            <label key={c}>
              <input type="radio" name={`c${i}`} checked={(choice[i] ?? 'mine') === c} onChange={() => setChoice({ ...choice, [i]: c })} />
              {c === 'mine' ? 'Keep mine' : c === 'theirs' ? 'Take theirs' : 'Keep both'}:{' '}
              <q>{c === 'mine' ? s.mine : c === 'theirs' ? s.theirs : s.mine + ' ' + s.theirs}</q>
            </label>
          ))}
        </fieldset>
      ))}
      <button onClick={() => onResolve(text)}>Apply</button>
    </section>
  )
}
// Usage: when state.conflicts includes id, show <ConflictResolver base={state.bases[id]} mine={state.drafts[id]}
//        theirs={serverBlock.text} onResolve={(t) => edit(id, t)} />   (edit() saves using the reloaded block rev)
ts
// src/lib/docs/merge3.test.ts: add as the first test cases
import { expect, it } from 'vitest'
import { merge3 } from './merge3'
it('merges edits in different places', () => {
  expect(merge3('one two three', 'ONE two three', 'one two THREE')).toEqual([{ kind: 'ok', text: 'ONE two THREE' }])
})
it('flags edits to the same word', () => {
  const s = merge3('one two three', 'one X three', 'one Y three')
  expect(s.some((x) => x.kind === 'conflict')).toBe(true)
})
How the ten fit with the first five
#	Depends on	Unlocks in the panel
1 History	op log, apply_ops	History drawer, diff view, restore
2 Playwright	all docs routes, test-only seeding	CI proof for sync, idempotency, stale accept
3 Markdown	model	Import, export, print
4 Undo/redo	#1 blocks_at	Ctrl+Z outside text inputs
5 Comments	co-author	Margin comments, @rama requests
6 Presence	SSE events	Collaborator and agent markers
7 Artifacts tab	commit, FTS5	List, search, pin
8 Previews	assets table	Files tab
9 Agent tools	run_agent, DocWriter	"Rama, restructure this doc" as an approved agent run
10 Merge	reducer	Conflict resolver

If I had to order them: #2 and #1 first, because they make the base safe and testable. Then #3, #7 and #8, which make the panel useful. #4, #5, #6, #9 and #10 follow once the base is stable.

I can write the history drawer UI with a word-level diff view next. I can also write a retrieval-eval and answer-quality harness that runs alongside your rendering corpus.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
