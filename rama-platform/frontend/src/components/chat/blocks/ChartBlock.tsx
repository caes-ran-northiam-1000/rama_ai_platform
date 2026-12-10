import { Suspense, lazy, useMemo } from 'react'
import { z } from 'zod'
import type { FenceProps } from '../RichBlock'
import { RichBlock } from '../RichBlock'

const ChartImpl = lazy(() => import('./ChartImpl'))

export const ChartSpec = z.object({
  type: z.enum(['bar', 'line', 'area', 'pie', 'scatter']),
  title: z.string().max(120),
  x: z.string(),
  data: z.array(z.record(z.string(), z.union([z.string(), z.number(), z.null()]))).min(1).max(500),
  series: z.array(z.object({ key: z.string(), name: z.string() })).min(1).max(8),
}).superRefine((spec, ctx) => {
  const available = new Set(spec.data.flatMap(row => Object.keys(row)))
  if (!available.has(spec.x)) ctx.addIssue({ code: 'custom', path: ['x'], message: 'x field must exist in chart data' })
  spec.series.forEach((series, i) => {
    if (!available.has(series.key)) ctx.addIssue({ code: 'custom', path: ['series', i, 'key'], message: 'series key must exist in chart data' })
  })
})
export type ChartSpecT = z.infer<typeof ChartSpec>

export function ChartBlock({ code, complete, lang }: FenceProps) {
  const spec = useMemo(() => {
    if (!complete) return null
    try { return ChartSpec.parse(JSON.parse(code)) } catch { return null }
  }, [code, complete])
  return <RichBlock title="chart" minHeight={360} complete={complete && !!spec} source={code} lang={lang}>
    {spec ? <Suspense fallback={<div className="rich-skeleton" role="status">Drawing chart…</div>}><ChartImpl spec={spec} /></Suspense> : null}
  </RichBlock>
}
