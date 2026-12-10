import type { Artifact } from '../../types'
import { base64ToBytes, bytesToBase64 } from '../export/images'

/** Exports up to this many bytes are stored inline so the artifact can be previewed and downloaded later. */
export const INLINE_EXPORT_LIMIT = 2 * 1024 * 1024

export interface ExportRecord {
  format: 'docx' | 'pdf' | 'pptx' | 'html' | 'markdown' | 'markdown-zip' | 'latex-pdf' | 'latex' | 'typst'
  filename: string
  mime: string
  bytes: Uint8Array
  preset: string
  pages?: number
  words: number
  figures: number
  fingerprint: string
  warnings: string[]
}

export interface ExportSummaryLine {
  label: string
  value: string
}

export function summaryLines(record: ExportRecord): ExportSummaryLine[] {
  const lines: ExportSummaryLine[] = [
    { label: 'Format', value: record.format },
    { label: 'Layout', value: record.preset },
    { label: 'Size', value: formatBytes(record.bytes.byteLength) },
    { label: 'Words', value: record.words.toLocaleString('en-US') },
    { label: 'Figures', value: String(record.figures) },
  ]
  if (record.pages !== undefined) lines.splice(3, 0, { label: 'Pages', value: String(record.pages) })
  return lines
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

/**
 * Builds the child artifact that records an export. Its spec points at the
 * source (sourceArtifactId), so the source shows it as a "derived" relation
 * and the export shows the source as its "source" relation.
 */
export function buildExportArtifact(source: Artifact, record: ExportRecord, options: { id: string; now: string }): Artifact {
  const inline = record.bytes.byteLength <= INLINE_EXPORT_LIMIT
  const summary = summaryLines(record).map(line => `- **${line.label}:** ${line.value}`).join('\n')
  const warnings = record.warnings.length
    ? `\n\n**Warnings:**\n${record.warnings.map(w => `- ${w}`).join('\n')}`
    : ''
  return {
    id: options.id,
    threadId: source.threadId,
    projectId: source.projectId,
    title: record.filename,
    kind: 'export',
    content: `Exported from **${source.title}**.\n\n${summary}${warnings}`,
    spec: {
      kind: 'export',
      sourceArtifactId: source.id,
      format: record.format,
      filename: record.filename,
      mime: record.mime,
      preset: record.preset,
      sizeBytes: record.bytes.byteLength,
      pages: record.pages ?? null,
      fingerprint: record.fingerprint,
      warnings: record.warnings,
      data: inline ? bytesToBase64(record.bytes) : null,
    },
    updatedAt: options.now,
    versions: [],
  }
}

/** The stored file, or null when the export was too large to keep inline. */
export function exportBytes(artifact: Artifact): Uint8Array | null {
  const data = artifact.spec?.data
  return typeof data === 'string' && data ? base64ToBytes(data) : null
}

