/**
 * Typed artifact registry — every artifact kind declares its label, icon,
 * preview renderer, editor mode and language once. CanvasPanel and any
 * future surface (library cards, export menus) resolve through
 * `artifactEntryFor` instead of growing their own switch statements, so a
 * new kind plugs in here without touching the panel.
 */
import ExportPreview from './renderers/ExportPreview'
import type { ReactNode } from 'react'
import type { Artifact } from '../../types'
import type { IconName } from '../common/Icon'
import {
  AdvancedData, AdvancedPlot, AdvancedFlow, AdvancedDiff,
  RichTextEditor, CodeEditorField, PythonRunner, PdfPreview, AudioPreview, mediaKindOf,
  GeoPreview, MolPreview, vizKindOf, ImagePreview, MathPreview, MermaidPreview,
  VegaPreview, MindmapPreview, TimelinePreview, SankeyPreview,
  CytoscapePreview, MafsPreview, PerspectivePreview, RenderNotice,
  isPlotlySpec, isFlowSpec, vegaSpecOf, artifactPayload,
} from './artifact-renderers'
import CodeBlock from './CodeBlock'
import SandboxedPreview from './SandboxedPreview'
import Markdown, { type SourceLookup } from './Markdown'
import { isSafeMediaUrl, parseJson, type CanvasItem } from '../../lib/chat/canvas'

const NO_LOOKUP: SourceLookup = { open: () => undefined, find: () => undefined }

export type ArtifactEditorKind = 'rich' | 'code' | 'none'

export interface ArtifactRenderContext {
  item: CanvasItem
  /** Raw artifact content (may include a fence). */
  content: string
  /** Fence-stripped body. */
  body: string
  spec: Record<string, unknown> | undefined
  dark: boolean
}

export interface ArtifactKindDef {
  id: string
  label: string
  icon: IconName
  editor: ArtifactEditorKind
  /** Editor language for 'code' kinds; defaults per kind. */
  language?: (item: Artifact) => string
  preview: (ctx: ArtifactRenderContext) => ReactNode
  /** Warms the lazy renderer chunk — call on hover/focus. */
  prefetch?: () => void
}

/* ---------- shared preview helpers ---------- */

function ChartPreview({ item, body }: { item: CanvasItem; body: string }) {
  if (isPlotlySpec(item, body)) return <AdvancedPlot content={body} />
  const vega = vegaSpecOf(body)
  if (vega) return <VegaPreview spec={vega} />
  const parsed = parseJson(body)
  if (!parsed.ok) {
    return <RenderNotice tone="error" title="Chart data is not valid JSON">{parsed.error}</RenderNotice>
  }
  return (
    <>
      <RenderNotice tone="error" title="Unsupported chart spec">
        Charts render as Plotly ({'{'} data, layout {'}'}) or Vega-Lite. The source is shown below.
      </RenderNotice>
      <CodeBlock text={body} language="json" complete />
    </>
  )
}

function CodePreview({ ctx }: { ctx: ArtifactRenderContext }) {
  const language = ctx.body && ctx.spec?.lang
    ? String(ctx.spec.lang)
    : 'text'
  return (
    <div className="cv-code-preview">
      <CodeBlock text={ctx.body} language={language} complete />
      {(language === 'python' || language === 'py') && <PythonRunner code={ctx.body} />}
    </div>
  )
}

/* ---------- registry ---------- */

const KINDS: Record<string, ArtifactKindDef> = {
  document: {
    id: 'document', label: 'Document', icon: 'shelf', editor: 'rich',
    preview: ({ content }) => (
      <div className="cv-markdown-preview"><Markdown source={content} lookup={NO_LOOKUP} complete /></div>
    ),
  },
  export: {
    id: 'export', label: 'Export', icon: 'download', editor: 'none',
    preview: ({ item }) => <ExportPreview artifact={item} />,
  },
  code: {
    id: 'code', label: 'Code', icon: 'terminal', editor: 'code',
    language: item => {
      if (typeof item.spec?.lang === 'string') return item.spec.lang
      return 'text'
    },
    preview: ctx => <CodePreview ctx={ctx} />,
    prefetch: () => { void import('./renderers/CodeEditor') },
  },
  html: {
    id: 'html', label: 'HTML', icon: 'shelf', editor: 'code',
    language: () => 'html',
    preview: ({ item, body }) => <SandboxedPreview html={body} title={item.title} />,
  },
  image: {
    id: 'image', label: 'Image', icon: 'shelf', editor: 'none',
    preview: ({ item, body, spec }) => (
      <ImagePreview src={(spec?.src as string | undefined) ?? body.trim()} alt={item.title} />
    ),
  },
  data: {
    id: 'data', label: 'Data', icon: 'shelf', editor: 'code',
    language: () => 'csv',
    preview: ({ body }) => <AdvancedData content={body} />,
    prefetch: () => { void import('./renderers/DataTable') },
  },
  math: {
    id: 'math', label: 'Math', icon: 'shelf', editor: 'code',
    language: () => 'tex',
    preview: ({ body }) => <MathPreview source={body} />,
    prefetch: () => { void import('./renderers/MathView') },
  },
  chart: {
    id: 'chart', label: 'Chart', icon: 'activity', editor: 'code',
    language: () => 'json',
    preview: ({ item, body }) => <ChartPreview item={item} body={body} />,
    prefetch: () => { void import('./renderers/PlotlyChart') },
  },
  diagram: {
    id: 'diagram', label: 'Diagram', icon: 'branch', editor: 'code',
    language: () => 'mermaid',
    preview: ({ content, body, spec, dark }) =>
      isFlowSpec(spec)
        ? <AdvancedFlow content={content} spec={spec} />
        : <MermaidPreview source={body} dark={dark} />,
    prefetch: () => { void import('./renderers/MermaidView'); void import('./renderers/FlowDiagram') },
  },
  /* ---- spec-driven kinds (spec.viz / spec.media) ---- */
  'spec:map': {
    id: 'spec:map', label: 'Map', icon: 'shelf', editor: 'none',
    preview: ({ spec }) => <GeoPreview spec={spec ?? {}} />,
    prefetch: () => { void import('./renderers/GeoMap') },
  },
  'spec:mol3d': {
    id: 'spec:mol3d', label: 'Structure', icon: 'shelf', editor: 'none',
    preview: ({ spec, dark }) => <MolPreview spec={spec ?? {}} dark={dark} />,
    prefetch: () => { void import('./renderers/MolViewer') },
  },
  'spec:vega': {
    id: 'spec:vega', label: 'Chart', icon: 'activity', editor: 'code',
    language: () => 'json',
    preview: ({ spec }) => <VegaPreview spec={spec ?? {}} />,
    prefetch: () => { void import('./renderers/VegaChart') },
  },
  'spec:mindmap': {
    id: 'spec:mindmap', label: 'Mind map', icon: 'branch', editor: 'code',
    language: () => 'markdown',
    preview: ({ content }) => <MindmapPreview content={content} />,
    prefetch: () => { void import('./renderers/MindMap') },
  },
  'spec:timeline': {
    id: 'spec:timeline', label: 'Timeline', icon: 'shelf', editor: 'code',
    language: () => 'json',
    preview: ({ spec }) => <TimelinePreview spec={spec as never} />,
    prefetch: () => { void import('./renderers/TimelineView') },
  },
  'spec:sankey': {
    id: 'spec:sankey', label: 'Flow', icon: 'activity', editor: 'code',
    language: () => 'json',
    preview: ({ spec }) => <SankeyPreview spec={spec as never} />,
    prefetch: () => { void import('./renderers/SankeyChart') },
  },
  'spec:cytoscape': {
    id: 'spec:cytoscape', label: 'Network', icon: 'branch', editor: 'code',
    language: () => 'json',
    preview: ({ spec, dark }) => <CytoscapePreview spec={spec as never} dark={dark} />,
    prefetch: () => { void import('./renderers/CytoscapeGraph') },
  },
  'spec:mathplot': {
    id: 'spec:mathplot', label: 'Math plot', icon: 'activity', editor: 'code',
    language: () => 'json',
    preview: ({ spec }) => <MafsPreview spec={spec as never} />,
    prefetch: () => { void import('./renderers/MafsPlot') },
  },
  'spec:pivot': {
    id: 'spec:pivot', label: 'Data grid', icon: 'shelf', editor: 'code',
    language: () => 'json',
    preview: ({ spec, dark }) => <PerspectivePreview spec={spec as never} dark={dark} />,
    prefetch: () => { void import('./renderers/PerspectiveTable') },
  },
  'spec:pdf': {
    id: 'spec:pdf', label: 'PDF', icon: 'shelf', editor: 'none',
    preview: ({ spec }) => {
      const src = typeof spec?.src === 'string' ? spec.src : null
      return src && isSafeMediaUrl(src)
        ? <PdfPreview url={src} />
        : <RenderNotice tone="error" title="This PDF can't be shown">Only https links are allowed.</RenderNotice>
    },
    prefetch: () => { void import('./renderers/PdfViewer') },
  },
  'spec:audio': {
    id: 'spec:audio', label: 'Audio', icon: 'shelf', editor: 'none',
    preview: ({ spec }) => {
      const src = typeof spec?.src === 'string' ? spec.src : null
      return src && isSafeMediaUrl(src)
        ? <AudioPreview url={src} />
        : <RenderNotice tone="error" title="This audio can't be shown">Only https links are allowed.</RenderNotice>
    },
    prefetch: () => { void import('./renderers/AudioWave') },
  },
}

/** Resolves the registry entry for an artifact: spec.viz/spec.media kinds
 *  win over the artifact's canvasKind. */
export function artifactEntryFor(item: CanvasItem): ArtifactKindDef {
  const spec = item.spec as Record<string, unknown> | undefined
  const viz = vizKindOf(spec)
  if (viz) return KINDS[`spec:${viz}`] ?? KINDS.document
  const media = mediaKindOf(spec)
  if (media) return KINDS[`spec:${media}`] ?? KINDS.document
  return KINDS[item.canvasKind] ?? KINDS.document
}

export function artifactKindLabel(item: CanvasItem): string {
  return artifactEntryFor(item).label
}

export function artifactEditorFor(item: CanvasItem): ArtifactEditorKind {
  return artifactEntryFor(item).editor
}

export function artifactIconFor(item: CanvasItem): IconName {
  return artifactEntryFor(item).icon
}

export function artifactLanguageFor(item: Artifact): string {
  const specLang = item.spec?.lang
  if (typeof specLang === 'string' && specLang) return specLang
  const entry = KINDS[(item as CanvasItem).canvasKind as string] ?? KINDS.document
  return entry.language?.(item) ?? 'text'
}

/** Warm the renderer chunk for an artifact — call on hover or focus. */
export function prefetchArtifact(item: CanvasItem): void {
  artifactEntryFor(item).prefetch?.()
}

export function ArtifactPreview({ item, content, dark }: { item: CanvasItem; content: string; dark: boolean }) {
  const { body } = artifactPayload(content)
  const spec = item.spec as Record<string, unknown> | undefined
  const src = typeof spec?.src === 'string' ? spec.src : null

  // image kind may carry its source in body rather than spec.src
  if (item.canvasKind === 'image') {
    return <ImagePreview src={src ?? body.trim()} alt={item.title} />
  }
  return <>{artifactEntryFor(item).preview({ item, content, body, spec, dark })}</>
}
