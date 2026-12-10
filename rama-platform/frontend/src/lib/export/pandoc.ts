import { bytesToBase64, base64ToBytes } from './images'

/**
 * Client for academic output (LaTeX, LaTeX-to-PDF, Typst). Pandoc runs on the
 * server, never in the browser. The client sends the Markdown bundle from
 * markdownBundle.ts and receives the converted file.
 */
export type PandocTarget = 'latex-pdf' | 'latex' | 'typst'

export const PANDOC_ENDPOINT = '/api/export/pandoc'
export const MAX_BUNDLE_BYTES = 25 * 1024 * 1024

export class PandocUnavailableError extends Error {
  constructor(message = 'Academic export (LaTeX and Typst) is not enabled on this server.') {
    super(message)
    this.name = 'PandocUnavailableError'
  }
}

export interface PandocResult {
  bytes: Uint8Array
  filename: string
  mime: string
}

export interface PandocRequest {
  target: PandocTarget
  title: string
  bundle: Uint8Array
  endpoint?: string
  signal?: AbortSignal
  fetchImpl?: typeof fetch
}

export async function requestPandocExport(request: PandocRequest): Promise<PandocResult> {
  if (request.bundle.byteLength > MAX_BUNDLE_BYTES) {
    throw new Error('This document is too large for academic export. Remove some figures and try again.')
  }
  const fetcher = request.fetchImpl ?? fetch
  let response: Response
  try {
    response = await fetcher(request.endpoint ?? PANDOC_ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target: request.target, title: request.title, bundle: bytesToBase64(request.bundle) }),
      signal: request.signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new PandocUnavailableError('The export service could not be reached.')
  }
  if (response.status === 404 || response.status === 501 || response.status === 503) throw new PandocUnavailableError()
  const payload = (await response.json().catch(() => null)) as
    | { filename: string; mime: string; data: string; error?: string }
    | null
  if (!response.ok || !payload || !payload.data) {
    throw new Error(payload?.error ?? `Academic export failed (HTTP ${response.status}).`)
  }
  return { bytes: base64ToBytes(payload.data), filename: payload.filename, mime: payload.mime }
}
