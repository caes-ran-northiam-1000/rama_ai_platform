import { useEffect, useRef } from 'react'
import { Timeline } from 'vis-timeline/standalone'
import { DataSet } from 'vis-data/standalone'
import 'vis-timeline/styles/vis-timeline-graph2d.css'

export interface TimelineItem { id?: string | number; content: string; start: string | number; end?: string | number; group?: string; style?: string; title?: string }

export default function TimelineView({ items }: { items: TimelineItem[] }) {
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!ref.current || !items.length) return
    const ds = new DataSet(items.map((it, i) => ({ id: it.id ?? i, ...it })))
    const tl = new Timeline(ref.current, ds, {
      height: '420px',
      zoomable: true,
      orientation: { axis: 'top', item: 'bottom' },
    })
    tl.fit()
    return () => { tl.destroy() }
  }, [items])

  return <div ref={ref} style={{ width: '100%' }} />
}
