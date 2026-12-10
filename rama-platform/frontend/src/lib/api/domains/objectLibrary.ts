/**
 * v5 object library (persisted capability assets) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { rama } from '../http'

export const objectLibraryApi = {
  tts: (text: string, voice?: string, speed?: number, engine?: string, fallback?: string) =>
    rama<{ url: string; engine?: string; voice?: string }>('/api/v5/tts',
      { method: 'POST', body: { text, voice, speed, engine, fallback },
        timeoutMs: 90_000 }),  // Kokoro CPU synthesis can take ~20s
  ttsVoices: (engine: string) =>
    rama<{ engine: string; voices: { id: string; label: string; lang?: string; installed?: boolean; downloadable?: boolean }[] }>(
      `/api/v5/tts/voices?engine=${encodeURIComponent(engine)}`),
  ttsVoiceDownload: (voice: string) =>
    rama<{ ok: boolean; voice: string }>('/api/v5/tts/voices/download',
      { method: 'POST', body: { voice }, timeoutMs: 300_000 }),
  async listV5Artifacts(): Promise<{ artifacts?: Record<string, unknown>[] }> {
    return rama('/api/v5/artifacts')
  },

}
