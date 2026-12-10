// SSE wire helpers for /api/chat/stream — pure functions so the parsing
// and replay-merge logic is unit-testable without a fetch mock.

/**
 * Split a growing byte-decoded buffer into complete SSE blocks.
 * Blocks are separated by a blank line; each block's payload is the
 * joined `data:` lines. Returns the raw data payloads and the unconsumed
 * remainder (which may hold a partial block).
 */
export function drainSseBlocks(buffer: string): { data: string[]; rest: string } {
  const data: string[] = []
  let rest = buffer
  let idx: number
  while ((idx = rest.indexOf('\n\n')) >= 0) {
    const block = rest.slice(0, idx)
    rest = rest.slice(idx + 2)
    const payload = block.split('\n')
      .filter(l => l.startsWith('data: '))
      .map(l => l.slice(6))
      .join('\n')
    if (payload) data.push(payload)
  }
  return { data, rest }
}

/** Parse one `data:` payload; returns null for non-JSON or non-object bodies. */
export function parseSsePayload(data: string): Record<string, unknown> | null {
  try {
    const ev = JSON.parse(data) as unknown
    return ev && typeof ev === 'object' && !Array.isArray(ev)
      ? ev as Record<string, unknown> : null
  } catch {
    return null
  }
}

/**
 * Merge a replayed token stream into the locally accumulated answer.
 * Tokens arrive in order, so the replay is the local answer plus whatever
 * was produced after the connection dropped: the locally held text must
 * be a prefix of the replay. Returns the merged text and the suffix the
 * caller still needs to surface, or null when the replay cannot be
 * reconciled (caller keeps what it has).
 */
export function mergeTokenReplay(answer: string, replayed: string):
    { merged: string; suffix: string } | null {
  if (!replayed) return null
  if (replayed === answer) return { merged: answer, suffix: '' }
  if (replayed.startsWith(answer)) {
    return { merged: replayed, suffix: replayed.slice(answer.length) }
  }
  // Local text is not a clean prefix (e.g. replay truncated by the server
  // cap): fall back to the longest common prefix and treat the remainder
  // of the replay as new — still better than dropping the tail entirely.
  let i = 0
  const n = Math.min(answer.length, replayed.length)
  while (i < n && answer[i] === replayed[i]) i++
  if (i === 0) return null
  return { merged: replayed, suffix: replayed.slice(i) }
}
