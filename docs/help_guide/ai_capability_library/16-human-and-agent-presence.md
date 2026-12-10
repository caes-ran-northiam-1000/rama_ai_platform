# Human and agent presence

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Ephemeral collaboration indicators and accessible announcements.

## Rama integration review
Presence is transient, privacy-sensitive and needs TTL/shared transport in multi-worker deployments. Test expiry, tabs, identity scope and agent lifecycle.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
6. Presence: who is in the doc, human or agent

Presence is ephemeral and in memory. Nothing is persisted. It also lets the UI show "Rama is writing here" while a research run fills the doc.

python
# add to service.py
import time
PRESENCE_TTL = 45.0
_presence: dict[str, dict[str, dict]] = {}

def touch_presence(doc_id: str, client_id: str, *, label: str, kind: str, block_id: str | None) -> None:
    _presence.setdefault(doc_id, {})[client_id] = {"label": label, "kind": kind, "block_id": block_id, "ts": time.monotonic()}
    notify(doc_id, "presence")

def drop_presence(doc_id: str, client_id: str) -> None:
    _presence.get(doc_id, {}).pop(client_id, None)
    notify(doc_id, "presence")

def active_presence(doc_id: str) -> list[dict]:
    now, d = time.monotonic(), _presence.get(doc_id, {})
    for k in [k for k, v in d.items() if now - v["ts"] > PRESENCE_TTL]:
        del d[k]
    return [{"client": k, "label": v["label"], "kind": v["kind"], "block_id": v["block_id"]} for k, v in d.items()]
python
# router.py: endpoint
class PresenceIn(BaseModel):
    client_id: str = Field(min_length=8, max_length=64)
    block_id: str | None = Field(default=None, max_length=64)

@router.post("/api/v5/docs/{doc_id}/presence")
def presence(doc_id: str, body: PresenceIn, user: User = Depends(current_user)):
    with tx() as db:
        load(db, doc_id, user.id)
    from .service import touch_presence
    touch_presence(doc_id, body.client_id, label="Collaborator", kind="human", block_id=body.block_id)
    return {"ok": True}

# events(): replace the wait/timeout part of the loop with this, so expired entries also get announced
                last_p = ""        # declared before the while loop
                ...
                try:
                    kinds = {await asyncio.wait_for(q.get(), 15)}
                    while not q.empty():
                        kinds.add(q.get_nowait())
                    if "sug" in kinds:
                        yield "event: suggestions\ndata: {}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                p = json.dumps(active_presence(doc_id))
                if p != last_p:
                    last_p = p
                    yield f"event: presence\ndata: {p}\n\n"
python
# coauthor.py, inside DocWriter.append_section's run(): show the agent as present while it writes
from .service import touch_presence, drop_presence
touch_presence(self.doc_id, f"agent:{key}", label="Rama (research)", kind="agent", block_id=self.tail)
try:
    v = commit(self.doc_id, self.owner, ops, author="agent", idem_key=key)
finally:
    drop_presence(self.doc_id, f"agent:{key}")
ts
// src/lib/docs/usePresence.ts
import { useEffect, useRef, type RefObject } from 'react'
import { z } from 'zod'
import { api } from '../api/client'

export const Presence = z.array(z.object({ client: z.string(), label: z.string(),
  kind: z.enum(['human', 'agent']), block_id: z.string().nullable() }))

export function usePresenceReporter(docId: string, root: RefObject<HTMLElement>) {
  const clientId = useRef(crypto.randomUUID()).current        // one id per tab; used to hide your own marker
  useEffect(() => {
    let block: string | null = null
    const send = () => void api(`/api/v5/docs/${docId}/presence`, z.unknown(),
      { method: 'POST', json: { client_id: clientId, block_id: block } }).catch(() => {})
    const onFocus = (e: FocusEvent) => {
      const el = (e.target as HTMLElement).closest<HTMLElement>('[data-block-id]')
      if (el) { block = el.dataset.blockId!; send() }
    }
    const node = root.current
    node?.addEventListener('focusin', onFocus)
    const hb = window.setInterval(send, 20_000)
    send()
    return () => { node?.removeEventListener('focusin', onFocus); window.clearInterval(hb) }
  }, [docId, root, clientId])
  return clientId
}
// In useDocSync: es.addEventListener('presence', m => dispatch({ t: 'presence', list: Presence.parse(JSON.parse((m as MessageEvent).data)) }))
// Reducer: add `presence: []` to state and `case 'presence': return { ...s, presence: a.list }`.
// Render a marker on blocks whose id matches, skipping client === clientId. Announce agent presence in an aria-live="polite" region.

Add rate limiting to this route. A client that spams it would otherwise wake every subscriber. Only one worker's memory is covered, so move presence to a shared store if you scale out.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
