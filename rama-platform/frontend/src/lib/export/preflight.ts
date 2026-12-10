import type { PreparedDocument } from './prepare'

export interface PreflightReport {
  filename: string
  pages?: number
  words: number
  figures: number
  images: number
  charts: number
  failedFigures: number
  warnings: string[]
  /** True when the user should confirm before the file is downloaded. */
  requiresConfirmation: boolean
  summary: string
}

/** Summarizes what the export will contain and what went wrong, before anything is downloaded. */
export function buildPreflight(prepared: PreparedDocument, filename: string, pages?: number): PreflightReport {
  const { stats, warnings } = prepared
  const pageText = pages === undefined ? '' : `${pages} page${pages === 1 ? '' : 's'}, `
  const summary = `${pageText}${stats.words.toLocaleString('en-US')} words, ${stats.figures} figure${stats.figures === 1 ? '' : 's'}`
    + (stats.failedFigures ? `, ${stats.failedFigures} failed` : '')
  return {
    filename,
    pages,
    words: stats.words,
    figures: stats.figures,
    images: stats.images,
    charts: stats.charts,
    failedFigures: stats.failedFigures,
    warnings,
    requiresConfirmation: warnings.length > 0,
    summary,
  }
}
