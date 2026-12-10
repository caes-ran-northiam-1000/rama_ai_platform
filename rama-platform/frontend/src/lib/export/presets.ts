export interface Margins {
  top: number
  right: number
  bottom: number
  left: number
}

export type PageSizeId = 'a4' | 'letter' | 'a3'
export type OrientationSetting = 'portrait' | 'landscape' | 'auto'

export interface ExportPreset {
  id: string
  label: string
  description: string
  font: 'serif' | 'sans'
  bodySize: number
  accent: string
  pageSize: PageSizeId
  orientation: OrientationSetting
  margins: Margins
  header?: string
  footer?: string
  watermark?: string
  /** PNG or JPEG data URL drawn in the page header. */
  logoDataUrl?: string
  bulletsPerSlide: number
}

/** Page sizes in PostScript points, portrait orientation (width < height). */
export const PAGE_SIZES: Record<PageSizeId, { width: number; height: number }> = {
  a4: { width: 595.28, height: 841.89 },
  letter: { width: 612, height: 792 },
  a3: { width: 841.89, height: 1190.55 },
}

export const PRESETS: ExportPreset[] = [
  {
    id: 'report',
    label: 'Report',
    description: 'Serif body on A4 with generous margins.',
    font: 'serif',
    bodySize: 10.5,
    accent: '#1f2937',
    pageSize: 'a4',
    orientation: 'portrait',
    margins: { top: 64, right: 56, bottom: 64, left: 56 },
    bulletsPerSlide: 6,
  },
  {
    id: 'board-memo',
    label: 'Board memo',
    description: 'Sans-serif on Letter with a confidential header.',
    font: 'sans',
    bodySize: 10,
    accent: '#1f3a5f',
    pageSize: 'letter',
    orientation: 'portrait',
    margins: { top: 72, right: 72, bottom: 72, left: 72 },
    header: 'Board memo · Confidential',
    bulletsPerSlide: 5,
  },
  {
    id: 'lab-report',
    label: 'Lab report',
    description: 'Serif on Letter; switches to landscape for wide charts.',
    font: 'serif',
    bodySize: 11,
    accent: '#14532d',
    pageSize: 'letter',
    orientation: 'auto',
    margins: { top: 64, right: 64, bottom: 64, left: 64 },
    header: 'Laboratory report',
    bulletsPerSlide: 6,
  },
  {
    id: 'slide-summary',
    label: 'Slide summary',
    description: 'Compact sans-serif handout in A4 landscape.',
    font: 'sans',
    bodySize: 9.5,
    accent: '#7c2d12',
    pageSize: 'a4',
    orientation: 'landscape',
    margins: { top: 48, right: 48, bottom: 48, left: 48 },
    bulletsPerSlide: 4,
  },
]

export const DEFAULT_PRESET_ID = 'report'

export function getPreset(id?: string): ExportPreset {
  return PRESETS.find(preset => preset.id === id) ?? PRESETS[0]
}

export interface PageLayout {
  width: number
  height: number
  landscape: boolean
  margins: Margins
  contentWidth: number
  contentHeight: number
}

/** True when any figure is wide enough that landscape pages read better. */
export function hasWideFigure(assets: { width: number; height: number }[]): boolean {
  return assets.some(asset => asset.width / asset.height > 1.6)
}

export function resolveLayout(preset: ExportPreset, wideFigure: boolean): PageLayout {
  const base = PAGE_SIZES[preset.pageSize]
  const short = Math.min(base.width, base.height)
  const long = Math.max(base.width, base.height)
  const landscape = preset.orientation === 'landscape' || (preset.orientation === 'auto' && wideFigure)
  const width = landscape ? long : short
  const height = landscape ? short : long
  const { margins } = preset
  return {
    width,
    height,
    landscape,
    margins,
    contentWidth: width - margins.left - margins.right,
    contentHeight: height - margins.top - margins.bottom,
  }
}

/** Points to twentieths of a point, the unit DOCX uses. */
export function ptToTwips(points: number): number {
  return Math.round(points * 20)
}
