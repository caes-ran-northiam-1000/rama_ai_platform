import { buildDocx } from './docxRender'
import { buildPdf } from './pdfRender'
import { buildPptx } from './slides'
import { renderStandaloneHtml } from './htmlRender'
import { packMarkdownBundle, renderMarkdownDocument } from './markdownBundle'
import type { PreparedDocument } from './prepare'
import type { ExportPreset } from './presets'

/** Formats built entirely in the browser (or a worker). Pandoc formats run on the server. */
export type LocalExportFormat = 'docx' | 'pdf' | 'pptx' | 'html' | 'markdown' | 'markdown-zip'

export const FORMAT_META: Record<LocalExportFormat, { label: string; extension: string; mime: string }> = {
  docx: { label: 'Word', extension: 'docx', mime: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' },
  pdf: { label: 'PDF', extension: 'pdf', mime: 'application/pdf' },
  pptx: { label: 'Slides', extension: 'pptx', mime: 'application/vnd.openxmlformats-officedocument.presentationml.presentation' },
  html: { label: 'HTML', extension: 'html', mime: 'text/html' },
  markdown: { label: 'Markdown', extension: 'md', mime: 'text/markdown' },
  'markdown-zip': { label: 'Markdown bundle', extension: 'zip', mime: 'application/zip' },
}

export interface BuildOutput {
  bytes: Uint8Array
  mime: string
  extension: string
  pages?: number
}

/** Runs the format's builder. Safe to call in a worker: it touches no DOM. */
export async function buildFormat(format: LocalExportFormat, doc: PreparedDocument, preset: ExportPreset): Promise<BuildOutput> {
  const meta = FORMAT_META[format]
  switch (format) {
    case 'docx':
      return { bytes: await buildDocx(doc, preset), mime: meta.mime, extension: meta.extension }
    case 'pdf': {
      const built = await buildPdf(doc, preset)
      return { bytes: built.bytes, mime: meta.mime, extension: meta.extension, pages: built.pages }
    }
    case 'pptx':
      return { bytes: await buildPptx(doc, preset), mime: meta.mime, extension: meta.extension }
    case 'html':
      return { bytes: new TextEncoder().encode(renderStandaloneHtml(doc, preset)), mime: meta.mime, extension: meta.extension }
    case 'markdown':
      return { bytes: new TextEncoder().encode(renderMarkdownDocument(doc)), mime: meta.mime, extension: meta.extension }
    case 'markdown-zip':
      return { bytes: await packMarkdownBundle(doc), mime: meta.mime, extension: meta.extension }
  }
}
