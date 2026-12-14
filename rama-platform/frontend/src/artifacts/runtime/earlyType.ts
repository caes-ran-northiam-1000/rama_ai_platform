/** Read the artifact discriminator from a partially streamed JSON envelope. */
export function earlyType(raw: string): string | null {
  if (!raw || raw.length > 1_000_000) return null
  // A partial string is intentionally not parsed: JSON.parse rejects it until
  // the envelope closes, so use a narrowly-scoped discriminator scan first.
  const match = /"type"\s*:\s*"([a-zA-Z0-9_-]{1,48})"/.exec(raw.slice(0, 4096))
  if (!match) return null
  try {
    const value: unknown = JSON.parse(raw)
    if (value && typeof value === 'object' && 'type' in value && typeof value.type === 'string') return value.type
  } catch {
    return match[1]
  }
  return null
}
