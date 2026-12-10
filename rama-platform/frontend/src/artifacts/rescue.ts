/** Rescue parser: the small model improvises `[artifact:kind {json}]` inline
 *  instead of fenced ```artifact blocks. Scan the text, brace-match the JSON,
 *  convert to our envelope, and rewrite as a proper fence so the existing
 *  pipeline renders it. */

interface Found { start: number; end: number; fence: string }

function braceMatch(s: string, open: number): number {
  let depth = 0, inStr = false, esc = false
  for (let i = open; i < s.length; i++) {
    const c = s[i]
    if (esc) { esc = false; continue }
    if (c === '\\') { esc = true; continue }
    if (c === '"') { inStr = !inStr; continue }
    if (inStr) continue
    if (c === '{') depth++
    else if (c === '}') { depth--; if (depth === 0) return i }
  }
  return -1
}

function toEnvelope(kind: string, spec: Record<string, unknown>): string | null {
  const title = String(spec.title ?? spec.name ?? 'Artifact')
  const summary = String(spec.description ?? spec.summary ?? '')
  const id = 'rescued-' + Math.random().toString(36).slice(2, 8)
  const env = (type: string, s: unknown) =>
    '```artifact\n' + JSON.stringify({ type, id, version: '1', title, summary, spec: s }) + '\n```'

  const data = Array.isArray(spec.data) ? spec.data as Record<string, unknown>[] : null
  const k = kind.toLowerCase()

  // Models often emit native Plotly figure JSON (traces with x/y arrays)
  // instead of the tabular chart shape used by the lightweight rescue path.
  if ((k === 'chart' || k === 'plot' || k === 'graph' || k === 'plotly')
      && data?.length && data.some(trace => Array.isArray(trace.x) && Array.isArray(trace.y))) {
    const cleanKeys = (value: unknown): unknown => {
      if (Array.isArray(value)) return value.map(cleanKeys)
      if (value && typeof value === 'object') return Object.fromEntries(
        Object.entries(value).map(([key, child]) => [key.trim(), cleanKeys(child)]),
      )
      return value
    }
    const figure = { ...spec, data: cleanKeys(data), layout: cleanKeys(spec.layout ?? {}) }
    return env('plotly', figure)
  }

  if ((k === 'chart' || k === 'plot' || k === 'graph') && data?.length) {
    const keys = Object.keys(data[0]).filter(key => data.every(r => typeof r[key] === 'number' || typeof r[key] === 'string'))
    const xk = keys.find(key => /year|x|time|date|name|label/i.test(key)) ?? keys[0]
    const yk = keys.find(key => key !== xk && data.every(r => typeof r[key] === 'number')) ?? keys.find(key => key !== xk)
    if (xk && yk) {
      const mark = /bar/i.test(k + String(spec.type ?? '')) ? 'bar' : /pie|donut/i.test(String(spec.type ?? '')) ? 'arc' : 'line'
      // Plotly, not Vega-Lite: vega compiles expressions via eval which the
      // app CSP (script-src 'self') blocks.
      const plotly = {
        data: [{
          type: mark === 'arc' ? 'pie' : 'scatter',
          mode: 'lines+markers',
          name: yk,
          x: data.slice(0, 500).map(r => r[xk]),
          y: data.slice(0, 500).map(r => r[yk]),
        }],
        layout: { title: { text: title }, margin: { t: 40, b: 40, l: 50, r: 20 } },
      }
      return env('plotly', plotly)
    }
  }
  if (k === 'table' && spec) {
    const cols = Array.isArray(spec.columns) ? spec.columns as string[] : null
    const rows = Array.isArray(spec.rows) ? spec.rows : null
    if (cols?.length && rows?.length) {
      const normalized = rows.map(row => Array.isArray(row) ? row :
        row && typeof row === 'object' ? cols.map(col => (row as Record<string, unknown>)[col] ?? null) : [row])
      return env('table', { rows: [cols, ...normalized.slice(0, 1000)] })
    }
    // objects array → infer columns
    if (data?.length) {
      const cols2 = Object.keys(data[0])
      return env('table', { rows: [cols2, ...data.slice(0, 1000).map(r => cols2.map(c => r[c] ?? ''))] })
    }
  }
  if (k === 'timeline' && Array.isArray(spec.items ?? spec.events ?? spec.data)) {
    const items = (spec.items ?? spec.events ?? spec.data) as Record<string, unknown>[]
    return env('timeline', { items: items.slice(0, 200).map(it => ({
      content: String(it.content ?? it.event ?? it.title ?? ''),
      start: String(it.start ?? it.year ?? it.date ?? ''),
      end: it.end ? String(it.end) : undefined,
    })) })
  }
  if (k === 'mermaid' || k === 'diagram') {
    const src = String(spec.source ?? spec.mermaid ?? spec.code ?? '')
    if (src) return env('mermaid', { source: src.slice(0, 20000) })
  }
  if (k === 'mindmap' || k === 'mind_map') {
    const md = String(spec.markdown ?? spec.content ?? spec.outline ?? '')
    if (md) return env('mindmap', { markdown: md.slice(0, 20000) })
  }
  if (k === 'sankey' && Array.isArray(spec.links ?? spec.flows)) {
    return env('sankey', spec)
  }
  // passthrough kinds — spec shapes already match the renderer contracts
  if ((k === 'cytoscape' || k === 'graph')
      && (Array.isArray(spec.nodes) || Array.isArray((spec.elements as Record<string, unknown> | undefined)?.nodes))) {
    const elements = spec.elements as { nodes?: Record<string, unknown>[]; edges?: Record<string, unknown>[] } | undefined
    const unwrap = (items: Record<string, unknown>[] = []) => items.map(item => {
      const d = (item.data && typeof item.data === 'object' ? item.data : item) as Record<string, unknown>
      return d
    })
    const nodes = (Array.isArray(spec.nodes) ? spec.nodes : unwrap(elements?.nodes)) as Record<string, unknown>[]
    const edges = (Array.isArray(spec.edges) ? spec.edges : unwrap(elements?.edges)) as Record<string, unknown>[]
    const graph = {
      nodes: nodes.map(n => ({ id: String(n.id ?? ''), label: String(n.label ?? n.id ?? ''), ...(n.group ? { group: String(n.group) } : {}) })).filter(n => n.id),
      edges: edges.map(e => ({ source: String(e.source ?? ''), target: String(e.target ?? ''), ...(e.label ? { label: String(e.label) } : {}) })).filter(e => e.source && e.target),
    }
    if (graph.nodes.length) return env(k === 'graph' ? 'graph' : 'cytoscape', graph)
  }
  if (k === 'map' && (Array.isArray(spec.center) || spec.marker)) {
    return env('map', spec)
  }
  if (k === 'mol3d' && (spec.pdb || spec.pdbData)) {
    return env('mol3d', spec)
  }
  if (k === 'mathplot' && (spec.fn || spec.points)) {
    return env('mathplot', spec)
  }
  if (k === 'pivot' && Array.isArray(spec.rows)) {
    return env('pivot', spec)
  }
  if ((k === 'pdf' || k === 'audio')
      && (spec.media === k || spec.src)) {
    return env(k, { media: spec.media ?? k, src: spec.src })
  }
  return null
}

/** Rewrite `[artifact:kind {json}]` occurrences as ```artifact fences.
 *  Returns the transformed source (unchanged when nothing matches). */
export function rescueArtifacts(source: string): string {
  if (!source.includes('[artifact:') && !source.includes('[[artifact:')) return source
  const found: Found[] = []
  let idx = 0
  while (true) {
    const m1 = source.indexOf('[artifact:', idx)
    const m2 = source.indexOf('[[artifact:', idx)
    const start = m1 === -1 ? m2 : (m2 === -1 ? m1 : Math.min(m1, m2))
    if (start === -1) break
    const colon = start + (source[start + 1] === '[' ? '[artifact:'.length + 1 : '[artifact:'.length)
    const kindEnd = source.indexOf(' ', colon)
    const brace = source.indexOf('{', colon)
    if (kindEnd === -1 || brace === -1 || kindEnd > brace) { idx = colon; continue }
    const kind = source.slice(colon, kindEnd).trim()
    const close = braceMatch(source, brace)
    if (close === -1) break
    // expect ']' right after the JSON object (allow whitespace)
    let j = close + 1
    while (j < source.length && /\s/.test(source[j])) j++
    if (source[j] !== ']') { idx = colon; continue }
    let spec: Record<string, unknown>
    try { spec = JSON.parse(source.slice(brace, close + 1)) } catch { idx = colon; continue }
    const fence = toEnvelope(kind, spec)
    if (fence) found.push({ start, end: j + 1, fence })
    idx = j + 1
  }
  if (!found.length) return source
  let out = '', pos = 0
  for (const f of found) { out += source.slice(pos, f.start) + '\n' + f.fence + '\n'; pos = f.end }
  return out + source.slice(pos)
}

/** Also rescue bare ```json fences whose object looks like chart data
 *  ({title, data:[{...}]}). Rewrites them as ```artifact vega fences. */
export function rescueJsonCharts(source: string): string {
  // Some smaller models put a valid artifact wrapper inside a failed JSON
  // fence (for example, ```failed json {"fence":{"type":"plotly",...}}).
  // Recover only the nested, already-typed artifact shape; leave unrelated
  // invalid JSON untouched so the existing error remains visible.
  if (!/```(?:[a-z_-]+\s+)?json\b/i.test(source)) return source
  const re = /```(?:[a-z_-]+\s+)?json\s*\n([\s\S]*?)```/gi
  return source.replace(re, (whole, body: string) => {
    // Models frequently add prose, a second fence, or a stale "artifact"
    // discriminator around otherwise valid JSON. Extract balanced objects
    // and choose a typed artifact payload before falling back to raw JSON.
    const candidates = extractJsonObjects(body)
    const parsed = candidates.flatMap(candidate => {
      try {
        const value: unknown = JSON.parse(candidate)
        return value && typeof value === 'object' && !Array.isArray(value)
          ? [value as Record<string, unknown>] : []
      } catch { return [] }
    })
    if (!parsed.length) return whole
    const spec = parsed.find(item => hasRecognizedArtifact(item)) ?? parsed[0]
    const wrapped = [spec.fence, spec.artifact, spec.output, spec.result]
      .find(value => value && typeof value === 'object' && !Array.isArray(value)) as Record<string, unknown> | undefined
    const wrappedSpec = wrapped?.spec && typeof wrapped.spec === 'object' && !Array.isArray(wrapped.spec)
      ? wrapped.spec as Record<string, unknown> : null
    const wrappedKind = String(wrapped?.type ?? wrapped?.kind ?? spec.type ?? spec.kind ?? spec.artifact ?? '').toLowerCase()
    if (wrappedSpec && wrappedKind) {
      const payload = { ...wrappedSpec, title: wrapped?.title ?? spec.title ?? wrappedSpec.title, summary: wrapped?.summary ?? spec.summary ?? wrappedSpec.summary }
      const recovered = toEnvelope(wrappedKind, wrappedKind === 'mathplot' ? normalizeMathPlot(payload) : payload)
      if (recovered) return recovered
    }
    const nestedSpec = spec.spec && typeof spec.spec === 'object' && !Array.isArray(spec.spec)
      ? spec.spec as Record<string, unknown> : null
    const kind = String(spec.type ?? spec.kind ?? spec.artifact ?? nestedSpec?.type ?? nestedSpec?.kind ?? '').toLowerCase()
    if (nestedSpec && kind === 'mathplot') {
      const payload = { ...nestedSpec, title: spec.title ?? nestedSpec.title, summary: spec.summary ?? nestedSpec.summary }
      return toEnvelope('mathplot', normalizeMathPlot(payload)) ?? whole
    }
    if (kind === 'mathplot' && (typeof spec.fn === 'string' || Array.isArray(spec.points))) {
      return toEnvelope('mathplot', normalizeMathPlot(spec)) ?? whole
    }
    if (Array.isArray(spec.data) && (spec.data as Record<string, unknown>[]).some(
      trace => Array.isArray(trace.x) && Array.isArray(trace.y),
    )) return toEnvelope('plotly', spec) ?? whole
    const data = spec.data
    if (!Array.isArray(data) || !data.length || typeof data[0] !== 'object') return whole
    const row = data[0] as Record<string, unknown>
    const keys = Object.keys(row)
    const numKey = keys.find(k => typeof row[k] === 'number')
    if (!numKey || keys.length < 2) return whole
    const xk = keys.find(k => k !== numKey) ?? keys[0]
    const title = String(spec.title ?? spec.name ?? 'Chart')
    const summary = String(spec.description ?? spec.summary ?? '')
    const id = 'rescued-' + Math.random().toString(36).slice(2, 8)
    const env = {
      type: 'plotly', id, version: '1.0', title, summary,
      spec: {
        data: [{ type: 'scatter', mode: 'lines+markers', name: numKey,
                 x: data.slice(0, 500).map(r => (r as Record<string, unknown>)[xk]),
                 y: data.slice(0, 500).map(r => (r as Record<string, unknown>)[numKey]) }],
        layout: { title: { text: title }, margin: { t: 40, b: 40, l: 50, r: 20 } },
      },
    }
    return '```artifact\n' + JSON.stringify(env) + '\n```'
  })
}

function extractJsonObjects(text: string): string[] {
  const objects: string[] = []
  for (let i = 0; i < text.length; i++) {
    if (text[i] !== '{') continue
    const end = braceMatch(text, i)
    if (end < 0) continue
    objects.push(text.slice(i, end + 1))
    i = end
  }
  return objects
}

function hasRecognizedArtifact(spec: Record<string, unknown>): boolean {
  const allowed = new Set(['chart', 'plot', 'plotly', 'mathplot', 'table', 'timeline', 'sankey', 'mindmap', 'map', 'mermaid', 'cytoscape', 'graph', 'mol3d', 'pivot'])
  const nested = spec.spec && typeof spec.spec === 'object' && !Array.isArray(spec.spec)
    ? spec.spec as Record<string, unknown> : null
  return [spec.type, spec.kind, spec.artifact, nested?.type, nested?.kind]
    .some(value => typeof value === 'string' && allowed.has(value.toLowerCase()))
}

function normalizeMathPlot(spec: Record<string, unknown>): Record<string, unknown> {
  const normalized = { ...spec }
  const fn = normalized.fn ?? normalized.function ?? normalized.equation
  if (typeof fn === 'string') normalized.fn = fn.replace(/^\s*y\s*=\s*/i, '').trim()
  const normalizeRange = (value: unknown): unknown => {
    if (Array.isArray(value)) return value
    if (value && typeof value === 'object') {
      const range = value as Record<string, unknown>
      const min = range.min ?? range.start
      const max = range.max ?? range.end
      if (typeof min === 'number' && typeof max === 'number') return [min, max]
    }
    return value
  }
  normalized.xrange = normalizeRange(normalized.xrange ?? normalized.xRange ?? normalized.x_range)
  normalized.yrange = normalizeRange(normalized.yrange ?? normalized.yRange ?? normalized.y_range)
  return normalized
}

/** Second pass: `[[artifact:kind]]` (backend marker syntax, incl. invalid
 *  kinds like 'chart') followed by a JSON object — the model mixes the two
 *  formats. Convert the JSON via toEnvelope and drop the marker. */
export function rescueMarkerArtifacts(source: string): string {
  if (!source.includes('[[artifact:')) return source
  const re = /\[\[artifact:([A-Za-z_-]+)\]\]/g
  const spans: { start: number; end: number; fence: string }[] = []
  let m: RegExpExecArray | null
  while ((m = re.exec(source))) {
    // find next '{' within 300 chars after the marker
    const brace = source.indexOf('{', m.index + m[0].length)
    if (brace === -1 || brace - m.index > 300) continue
    const close = braceMatch(source, brace)
    if (close === -1) continue
    let spec: Record<string, unknown>
    try { spec = JSON.parse(source.slice(brace, close + 1)) } catch { continue }
    // merge: marker kind may be 'chart' while JSON has its own 'type'
    const kind = String(spec.type && typeof spec.type === 'string' && ['line','bar','pie','chart','table','timeline','sankey','mindmap','map','mermaid','image','document','audio','plot','cytoscape','graph','mol3d','mathplot','pivot','pdf'].includes(String(spec.type)) ? spec.type : m[1])
    const merged = { ...spec, type: undefined }
    const fence = toEnvelope(kind === 'chart' || kind === 'plot' || kind === 'line' || kind === 'bar' || kind === 'pie' ? 'chart' : kind, merged)
    if (fence) {
      let end = close + 1
      // swallow a trailing ']' or '],' the model sometimes appends
      while (end < source.length && /[\]\s,]/.test(source[end])) {
        if (source[end] === ']') { end++; break }
        if (source[end] === ',') { end++; continue }
        end++
      }
      spans.push({ start: m.index, end, fence })
    }
  }
  if (!spans.length) return source
  let out = '', pos = 0
  for (const f of spans) { out += source.slice(pos, f.start) + '\n' + f.fence + '\n'; pos = f.end }
  return out + source.slice(pos)
}

/** Fourth pass: a bare top-level JSON object that is itself a chart spec
 *  ({type/title + data:[{...}]}). Only fires when the object sits at a
 *  paragraph boundary so inline JSON in prose is untouched. */
export function rescueBareCharts(source: string): string {
  const spans: { start: number; end: number; fence: string }[] = []
  let idx = 0
  while (idx < source.length) {
    const brace = source.indexOf('{', idx)
    if (brace === -1) break
    // must start a paragraph: only whitespace since last newline boundary
    const before = source.slice(Math.max(0, brace - 2), brace)
    const lineStart = source.lastIndexOf('\n', brace)
    const prefix = source.slice(lineStart + 1, brace)
    const paraStart = source.lastIndexOf('\n\n', brace)
    const isBoundary = prefix.trim() === '' && (paraStart === -1 || brace - paraStart <= 4 || source.slice(paraStart, brace).trim() === '')
    if (!isBoundary) { idx = brace + 1; continue }
    const close = braceMatch(source, brace)
    if (close === -1) break
    let obj: Record<string, unknown>
    try { obj = JSON.parse(source.slice(brace, close + 1)) } catch { idx = brace + 1; continue }
    const data = obj.data
    if (!Array.isArray(data) || data.length < 2 || typeof data[0] !== 'object' || data[0] === null) { idx = brace + 1; continue }
    const row = data[0] as Record<string, unknown>
    const keys = Object.keys(row)
    if (keys.length < 2 || !keys.some(k => typeof row[k] === 'number')) { idx = brace + 1; continue }
    if (!obj.title && !obj.type && !obj.description) { idx = brace + 1; continue }
    const fence = toEnvelope('chart', obj)
    if (fence) {
      let end = close + 1
      while (end < source.length && /[\s,\]]/.test(source[end])) end++
      spans.push({ start: brace, end: Math.min(end, close + 2), fence })
    }
    idx = brace + 1
  }
  if (!spans.length) return source
  let out = '', pos = 0
  for (const f of spans) { out += source.slice(pos, f.start) + '\n' + f.fence + '\n'; pos = f.end }
  return out + source.slice(pos)
}

/** All rescue passes in order — use this everywhere markdown is rendered. */
export function rescueAll(source: string): string {
  return rescueBareCharts(rescueMarkerArtifacts(rescueJsonCharts(rescueArtifacts(source))))
}
