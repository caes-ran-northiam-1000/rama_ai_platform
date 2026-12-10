import { z } from 'zod'
import { LIMITS } from './limits'
import { LoadUrl, hasKey } from './safe'

// Spec fields that would make the browser fetch arbitrary URLs are rejected.
const FORBIDDEN_NET_KEYS = new Set(['url', 'href', 'src', 'data_url', 'values_url'])

const Id = z.string().min(1).max(64)
export const GraphSpec = z.object({
  nodes: z.array(z.object({ id: Id, label: z.string().max(LIMITS.label), group: z.string().max(32).optional() })).min(1).max(LIMITS.nodes),
  edges: z.array(z.object({ source: Id, target: Id, label: z.string().max(LIMITS.label).optional() })).max(LIMITS.edges),
  media: LoadUrl.optional(),
}).passthrough()
const TableCell = z.union([z.string().max(20_000), z.number().finite(), z.boolean(), z.null()])
export const TableSpec = z.object({
  columns: z.array(z.string().max(LIMITS.label)).max(200).optional(),
  rows: z.array(z.array(TableCell).max(200)).max(LIMITS.rows),
}).passthrough().superRefine((table, ctx) => {
  const cells = table.rows.reduce((sum, row) => sum + row.length, 0)
  if (cells > LIMITS.cells) ctx.addIssue({ code: 'custom', path: ['rows'], message: `table exceeds ${LIMITS.cells} cells` })
  if (table.columns && table.rows.some(row => row.length > table.columns!.length)) {
    ctx.addIssue({ code: 'custom', path: ['rows'], message: 'row has more cells than declared columns' })
  }
})
export const MermaidSpec = z.object({ source: z.string().min(1).max(20_000) }).passthrough()
export const LooseSpec = z.record(z.string(), z.unknown())
export type GraphSpecT = z.infer<typeof GraphSpec>

const Num = z.number().finite()
export const VegaSpec = z.object({
  $schema: z.string().max(200).optional(),
  data: z.union([z.array(z.record(z.string(), z.unknown())), z.object({ values: z.array(z.record(z.string(), z.unknown())).max(LIMITS.rows) }).passthrough(), z.record(z.string(), z.unknown())]).optional(),
  mark: z.union([z.string().max(40), z.object({ type: z.string().max(40) }).passthrough()]).optional(),
  encoding: z.record(z.string(), z.unknown()).optional(),
  layer: z.array(z.record(z.string(), z.unknown())).max(20).optional(),
  width: Num.optional(), height: Num.optional(),
}).passthrough().refine(v => !hasKey(v, FORBIDDEN_NET_KEYS), { error: 'network keys not allowed' })

export const TimelineSpec = z.object({
  items: z.array(z.object({
    id: z.union([z.string().max(64), z.number()]).optional(),
    content: z.string().max(LIMITS.label * 4),
    start: z.union([z.string().max(40), z.number()]),
    end: z.union([z.string().max(40), z.number()]).optional(),
    group: z.string().max(80).optional(),
  })).min(1).max(LIMITS.rows),
}).passthrough()

export const SankeySpec = z.object({
  nodes: z.array(z.object({ name: z.string().min(1).max(LIMITS.label) })).min(1).max(LIMITS.nodes),
  links: z.array(z.object({
    source: z.union([z.string().max(64), z.number()]),
    target: z.union([z.string().max(64), z.number()]),
    value: z.number().positive(),
  })).min(1).max(LIMITS.edges),
}).passthrough()

export const MathPlotSpec = z.object({
  fn: z.string().min(1).max(LIMITS.formula).optional(),
  xrange: z.tuple([Num, Num]).optional(),
  yrange: z.tuple([Num, Num]).optional(),
  points: z.array(z.tuple([Num, Num])).max(LIMITS.points).optional(),
}).passthrough().superRefine((plot, ctx) => {
  if (!plot.fn && !plot.points?.length) ctx.addIssue({ code: 'custom', path: ['fn'], message: 'math plot needs a function or at least one point' })
  if (plot.xrange && plot.xrange[1] <= plot.xrange[0]) ctx.addIssue({ code: 'custom', path: ['xrange'], message: 'xrange must increase' })
  if (plot.yrange && plot.yrange[1] <= plot.yrange[0]) ctx.addIssue({ code: 'custom', path: ['yrange'], message: 'yrange must increase' })
})

export const PivotSpec = z.object({
  rows: z.array(z.record(z.string(), z.union([z.string(), z.number(), z.boolean(), z.null()]))).max(LIMITS.rows),
}).passthrough()

export const GeoSpec = z.object({
  center: z.tuple([Num, Num]).optional(),
  zoom: Num.min(0).max(22).optional(),
  marker: z.tuple([Num, Num]).optional(),
  geojson: z.record(z.string(), z.unknown()).optional(),
}).passthrough().refine(v => !hasKey(v, FORBIDDEN_NET_KEYS), { error: 'network keys not allowed' })

export const MolSpec = z.object({
  pdb: z.string().max(16).optional(),
  pdbData: z.string().max(500_000).optional(),
  style: z.enum(['cartoon', 'stick', 'sphere', 'line', 'cross']).optional(),
}).passthrough()

export const MediaSpec = z.object({
  media: z.enum(['pdf', 'audio']),
  src: LoadUrl,
}).passthrough()
