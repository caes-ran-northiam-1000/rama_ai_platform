/**
 * Advanced artifact renderers. Heavy libraries stay behind React.lazy, and
 * every renderer sits inside an error boundary so one bad artifact cannot
 * take the Canvas panel down.
 */
import { lazy, Suspense, useMemo, useState, type ReactNode } from 'react'
import { motion } from 'motion/react'
import type { FlowSpec } from './renderers/FlowDiagram'
import ErrorBoundary from './ErrorBoundary'
import { isSafeImageSrc, parseFence, parseJson } from '../../lib/chat/canvas'

const LazyTable = lazy(() => import('./renderers/DataTable'))
const LazyPlot = lazy(() => import('./renderers/PlotlyChart'))
const LazyFlow = lazy(() => import('./renderers/FlowDiagram'))
const LazyMonacoDiff = lazy(() => import('./renderers/MonacoDiff'))
const LazyRichEditor = lazy(() => import('./renderers/RichEditor'))
const LazyCode = lazy(() => import('./renderers/CodeEditor'))
const LazyMath = lazy(() => import('./renderers/MathView'))
const LazyMermaid = lazy(() => import('./renderers/MermaidView'))
const LazyPyodide = lazy(() => import('./renderers/PyodideRunner'))
const LazyPdf = lazy(() => import('./renderers/PdfViewer'))
const LazyAudio = lazy(() => import('./renderers/AudioWave'))
const LazyGeo = lazy(() => import('./renderers/GeoMap'))
const LazyMol = lazy(() => import('./renderers/MolViewer'))
const LazyVega = lazy(() => import('./renderers/VegaChart'))
const LazyMindmap = lazy(() => import('./renderers/MindMap'))
const LazyTimeline = lazy(() => import('./renderers/TimelineView'))
const LazySankey = lazy(() => import('./renderers/SankeyChart'))
const LazyCytoscape = lazy(() => import('./renderers/CytoscapeGraph'))
const LazyMafs = lazy(() => import('./renderers/MafsPlot'))
const LazyTextDiff = lazy(() => import('./renderers/TextDiff'))
const LazyPerspective = lazy(() => import('./renderers/PerspectiveTable'))

function Shell({ children, label }: { children: ReactNode; label: string }) {
  return (
    <ErrorBoundary label={label}>
      <Suspense fallback={<div className="cv-render-loading" role="status">Loading {label}…</div>}>
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.25, ease: 'easeOut' }}
          style={{ height: '100%' }}
        >
          {children}
        </motion.div>
      </Suspense>
    </ErrorBoundary>
  )
}

/** A status or error block, styled like the rest of Canvas. */
export function RenderNotice({ tone = 'info', title, children }: { tone?: 'info' | 'error'; title: string; children?: ReactNode }) {
  return (
    <div role={tone === 'error' ? 'alert' : 'status'} className={`cv-notice${tone === 'error' ? ' is-error' : ''}`}>
      <strong>{title}</strong>
      {children && <div className="cv-notice-body">{children}</div>}
    </div>
  )
}

/** Parses artifact content: strips a single fenced block if present. */
export function artifactPayload(content: string): { lang: string; body: string } {
  const fence = parseFence(content)
  return fence ? { lang: fence.language, body: fence.code } : { lang: '', body: content }
}

/* ---------------- data / table ---------------- */

export function AdvancedData({ content }: { content: string }) {
  const { body } = artifactPayload(content)
  return <Shell label="table"><LazyTable content={body} /></Shell>
}

/* ---------------- chart (plotly spec) ---------------- */

export function isPlotlySpec(item: { kind: string; spec?: Record<string, unknown> }, body: string): boolean {
  if (item.spec?.plotly || item.spec?.viz === 'plotly') return true
  const parsed = parseJson(body)
  if (!parsed.ok || !parsed.value || typeof parsed.value !== 'object' || Array.isArray(parsed.value)) return false
  return 'data' in parsed.value || 'layout' in parsed.value
}

/** Vega-Lite specs: a $schema naming vega, or a top-level mark with an encoding or composition. */
export function vegaSpecOf(body: string): Record<string, unknown> | null {
  const parsed = parseJson(body)
  if (!parsed.ok || !parsed.value || typeof parsed.value !== 'object' || Array.isArray(parsed.value)) return null
  const spec = parsed.value as Record<string, unknown>
  const schema = typeof spec.$schema === 'string' ? spec.$schema : ''
  if (schema.includes('vega')) return spec
  if ('mark' in spec && ('encoding' in spec || 'layer' in spec || 'vconcat' in spec || 'hconcat' in spec)) return spec
  return null
}

export function AdvancedPlot({ content }: { content: string }) {
  const { body } = artifactPayload(content)
  const parsed = useMemo(() => parseJson(body), [body])
  if (!parsed.ok) {
    return <RenderNotice tone="error" title="Chart data is not valid JSON">{parsed.error}</RenderNotice>
  }
  const spec = (parsed.value && typeof parsed.value === 'object' ? parsed.value : {}) as Record<string, unknown>
  return <Shell label="chart"><LazyPlot spec={spec} /></Shell>
}

/* ---------------- diagram (react-flow node/edge spec) ---------------- */

export function isFlowSpec(spec: Record<string, unknown> | undefined): boolean {
  if (!spec) return false
  return Array.isArray(spec.nodes) && Array.isArray(spec.edges)
}

export function AdvancedFlow({ content, spec }: { content: string; spec?: Record<string, unknown> }) {
  const { body } = artifactPayload(content)
  const parsed = spec && isFlowSpec(spec) ? { ok: true as const, value: spec } : parseJson(body)
  if (!parsed.ok) return <RenderNotice tone="error" title="Diagram data is not valid JSON">{parsed.error}</RenderNotice>
  return <Shell label="diagram"><LazyFlow spec={(parsed.value ?? { nodes: [], edges: [] }) as FlowSpec} /></Shell>
}

export function MermaidPreview({ source, dark }: { source: string; dark?: boolean }) {
  return <Shell label="diagram"><LazyMermaid source={source} dark={dark} /></Shell>
}

/* ---------------- code compare (monaco diff) ---------------- */

export function AdvancedDiff({ before, after, language }: { before: string; after: string; language?: string }) {
  return <Shell label="diff"><LazyMonacoDiff before={before} after={after} language={language} /></Shell>
}

/* ---------------- editing ---------------- */

export function RichTextEditor({ content, onChange, onError }: {
  content: string
  onChange: (v: string) => void
  onError?: (message: string) => void
}) {
  // Charts inside a document render with the same Plotly renderer as chart artifacts.
  const renderChart = (spec: Record<string, unknown>) => (
    <Suspense fallback={null}><LazyPlot spec={spec} /></Suspense>
  )
  return (
    <Shell label="editor">
      <LazyRichEditor content={content} onChange={onChange} renderChart={renderChart} onError={onError} />
    </Shell>
  )
}

export function CodeEditorField({ value, onChange, language, dark, label }: {
  value: string
  onChange: (v: string) => void
  language?: string
  dark?: boolean
  label: string
}) {
  return <Shell label="code editor"><LazyCode value={value} onChange={onChange} language={language} dark={dark} label={label} /></Shell>
}

/* ---------------- code / math / images ---------------- */

export function PythonRunner({ code }: { code: string }) {
  return <Shell label="python"><LazyPyodide code={code} /></Shell>
}

export function MathPreview({ source }: { source: string }) {
  return <Shell label="math"><LazyMath source={source} /></Shell>
}

export function ImagePreview({ src, alt }: { src: string; alt: string }) {
  if (!isSafeImageSrc(src)) {
    return <RenderNotice tone="error" title="This image can't be shown">Only secure links and supported mainstream image data are allowed.</RenderNotice>
  }
  return <ImagePreviewContent src={src} alt={alt} />
}

function ImagePreviewContent({ src, alt }: { src: string; alt: string }) {
  const [failed, setFailed] = useState(false)
  if (failed) return <RenderNotice tone="error" title="This image could not be displayed">The image data is invalid or this browser does not support its format.</RenderNotice>
  return <div className="cv-image"><img src={src} alt={alt} loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(true)} /></div>
}

/* ---------------- media ---------------- */

export function PdfPreview({ url }: { url: string }) {
  return <Shell label="pdf"><LazyPdf url={url} /></Shell>
}

export function AudioPreview({ url }: { url: string }) {
  return <Shell label="audio"><LazyAudio url={url} /></Shell>
}

/** spec.media === 'pdf' | 'audio' with spec.src URL. */
export function mediaKindOf(spec: Record<string, unknown> | undefined): 'pdf' | 'audio' | null {
  const m = spec?.media
  return m === 'pdf' || m === 'audio' ? m : null
}

/* ---------------- maps and structures ---------------- */

export function GeoPreview({ spec }: { spec: Record<string, unknown> }) {
  return <Shell label="map"><LazyGeo spec={spec as never} /></Shell>
}

export function MolPreview({ spec, dark }: { spec: Record<string, unknown>; dark?: boolean }) {
  return <Shell label="structure"><LazyMol spec={spec as never} dark={dark} /></Shell>
}

/** spec.viz === 'map' (geojson/center/zoom) or 'mol3d' (pdb/pdbData). */
export function vizKindOf(spec: Record<string, unknown> | undefined): 'map' | 'mol3d' | 'vega' | 'mindmap' | 'timeline' | 'sankey' | 'cytoscape' | 'mathplot' | 'pivot' | null {
  const v = spec?.viz
  return v === 'map' || v === 'mol3d' || v === 'vega' || v === 'mindmap' || v === 'timeline' || v === 'sankey' || v === 'cytoscape' || v === 'mathplot' || v === 'pivot' ? v : null
}

/* ---------------- specialised viewers ---------------- */

export function VegaPreview({ spec }: { spec: Record<string, unknown> }) {
  return <Shell label="vega chart"><LazyVega spec={spec} /></Shell>
}
export function MindmapPreview({ content }: { content: string }) {
  return <Shell label="mind map"><LazyMindmap content={content} /></Shell>
}
export function TimelinePreview({ spec }: { spec: { items?: import('./renderers/TimelineView').TimelineItem[] } }) {
  return <Shell label="timeline"><LazyTimeline items={spec.items ?? []} /></Shell>
}
export function SankeyPreview({ spec }: { spec: { nodes?: { name: string }[]; links?: { source: string | number; target: string | number; value: number }[] } }) {
  return <Shell label="flow"><LazySankey nodes={spec.nodes ?? []} links={spec.links ?? []} /></Shell>
}
export function CytoscapePreview({ spec, dark }: { spec: { nodes?: { id: string; label?: string; group?: string }[]; edges?: { source: string; target: string; label?: string }[] }; dark?: boolean }) {
  return <Shell label="network"><LazyCytoscape nodes={spec.nodes ?? []} edges={spec.edges ?? []} dark={dark} /></Shell>
}
export function MafsPreview({ spec }: { spec: { fn?: string; xrange?: [number, number]; yrange?: [number, number]; points?: [number, number][] } }) {
  return <Shell label="math plot"><LazyMafs spec={spec} /></Shell>
}
export function TextDiffPreview({ before, after, dark }: { before: string; after: string; dark?: boolean }) {
  return <Shell label="diff"><LazyTextDiff before={before} after={after} dark={dark} /></Shell>
}
export function PerspectivePreview({ spec, dark }: { spec: { rows?: Record<string, unknown>[]; data?: Record<string, unknown>[] }; dark?: boolean }) {
  return <Shell label="data grid"><LazyPerspective spec={spec} dark={dark} /></Shell>
}
