/**
 * Download helpers. Document formats are built by exportJob.ts; this module
 * only handles the browser side (saving bytes) and the PNG/SVG snapshot of a
 * rendered preview node, which needs the DOM.
 */
import { EXPORT_LIBRARY_VERSIONS } from './determinism'

export function downloadBytes(bytes: Uint8Array, mime: string, filename: string): void {
  const blob = new Blob([bytes.slice().buffer as ArrayBuffer], { type: mime })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  // Revoke after the browser has started the download.
  setTimeout(() => URL.revokeObjectURL(url), 4000)
}

/** PNG/SVG snapshot of a rendered preview node via html-to-image. */
export async function exportImage(node: HTMLElement, title: string, format: 'png' | 'svg'): Promise<void> {
  const mod = await import('html-to-image')
  const dataUrl = format === 'png'
    ? await mod.toPng(node, { pixelRatio: 2, backgroundColor: '#ffffff' })
    : await mod.toSvg(node, { backgroundColor: '#ffffff' })
  const response = await fetch(dataUrl)
  downloadBytes(new Uint8Array(await response.arrayBuffer()), format === 'png' ? 'image/png' : 'image/svg+xml', `${title || 'artifact'}.${format}`)
}

export const EXPORT_PROVENANCE = { generator: 'Rama Canvas', libraries: EXPORT_LIBRARY_VERSIONS } as const
