/**
 * ttsBus — root-level read-aloud playback. Owns the AudioContext and
 * chunk pipeline OUTSIDE any React component, so narration keeps
 * playing when the user navigates between pages/views. Any surface
 * can subscribe to playing state or trigger a global stop.
 */
import { useSyncExternalStore } from 'react'
import { ramaApi } from './api/ramaAdapter'

export interface TtsPrefs {
  voice?: string
  engine?: string
  fallback?: string
}

let playing = false
let actx: AudioContext | null = null
let nodes: AudioBufferSourceNode[] = []
let nextT = 0
let cancelFlag = false
let generation = 0 // stale-run guard
const listeners = new Set<() => void>()

const emit = () => listeners.forEach(fn => fn())

function setPlaying(v: boolean) { if (playing !== v) { playing = v; emit() } }

// ~160 chars ≈ 10s of speech per chunk
export function ttsChunks(t: string): string[] {
  const parts = t.match(/[^.!?]+[.!?]+["'""')\]]*\s*|[^.!?]+$/g) ?? [t]
  const out: string[] = []
  let cur = ''
  for (const p of parts) {
    if (cur && cur.length + p.length > 160) { out.push(cur.trim()); cur = p }
    else cur += p
  }
  if (cur.trim()) out.push(cur.trim())
  return out.filter(Boolean)
}

function stopPlayback() {
  cancelFlag = true
  nodes.splice(0).forEach(n => { try { n.stop() } catch { /* noop */ } })
  const c = actx
  actx = null
  if (c) void c.close().catch(() => {})
}

/**
 * Synthesize + play text chunk-by-chunk through Web Audio. Resolves
 * when finished or cancelled; rejects only if every chunk failed
 * (caller may then use browser speechSynthesis).
 */
export async function playTts(text: string, prefs: TtsPrefs = {}): Promise<void> {
  stopPlayback()
  const gen = ++generation
  cancelFlag = false
  const chunks = ttsChunks(text)
  if (!chunks.length) return

  const AC = window.AudioContext
    ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
  const ctx = new AC()
  actx = ctx
  void ctx.resume().catch(() => {})
  nextT = ctx.currentTime + 0.1
  nodes = []

  const alive = () => gen === generation && !cancelFlag
  const fetchAt = (i: number) =>
    ramaApi.tts(chunks[i], prefs.voice || undefined, undefined,
                prefs.engine, prefs.fallback || undefined)
      .then(r => r.url)
  const schedule = async (url: string) => {
    const buf = await (await fetch(url)).arrayBuffer()
    const audio = await ctx.decodeAudioData(buf)
    const src = ctx.createBufferSource()
    src.buffer = audio
    src.connect(ctx.destination)
    const when = Math.max(ctx.currentTime + 0.05, nextT)
    src.start(when)
    nextT = when + audio.duration
    nodes.push(src)
    return audio.duration
  }

  let pending: Promise<string> | null = fetchAt(0)
  let failures = 0
  let started = false
  try {
    for (let i = 0; i < chunks.length && alive(); i++) {
      let url: string | null = null
      try { url = await pending! } catch { url = null }
      pending = i + 1 < chunks.length ? fetchAt(i + 1) : null
      if (!alive()) break
      if (!url) { failures++; continue }
      try {
        await schedule(url)
        failures = 0
        if (!started) { started = true; setPlaying(true) }
      } catch {
        failures++
        if (failures >= chunks.length) break
      }
    }
    // wait for the scheduled tail, then clean up
    const remainMs = Math.max(0, (nextT - ctx.currentTime) * 1000)
    if (remainMs > 0 && alive()) {
      await new Promise(r => setTimeout(r, remainMs + 150))
    }
  } finally {
    if (gen === generation) {
      nodes = []
      actx = null
      void ctx.close().catch(() => {})
      setPlaying(false)
    }
  }
  if (failures >= chunks.length && chunks.length) {
    throw new Error('all TTS chunks failed')
  }
}

export const ttsBus = {
  /** Stop whatever is narrating — safe no-op when idle. */
  stop() {
    stopPlayback()
    if ('speechSynthesis' in window) speechSynthesis.cancel()
    setPlaying(false)
  },
  isPlaying: () => playing,
  setPlaying,
  subscribe(fn: () => void) { listeners.add(fn); return () => listeners.delete(fn) },
}

export function useTtsPlaying(): boolean {
  return useSyncExternalStore(ttsBus.subscribe, ttsBus.isPlaying)
}
