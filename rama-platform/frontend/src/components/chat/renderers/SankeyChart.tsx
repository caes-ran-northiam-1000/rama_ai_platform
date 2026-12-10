import { useEffect, useRef, useState } from 'react'
import { sankey, sankeyLinkHorizontal } from 'd3-sankey'
import { scaleOrdinal } from 'd3-scale'

export interface SankeyNode { name: string }
export interface SankeyLink { source: string | number; target: string | number; value: number }

export default function SankeyChart({ nodes, links }: { nodes: SankeyNode[]; links: SankeyLink[] }) {
  const ref = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ w: 640, h: 400 })

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(() => setSize({ w: el.clientWidth, h: Math.max(360, el.clientHeight) }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    const el = ref.current
    if (!el || !nodes.length) return
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
    svg.setAttribute('width', '100%')
    svg.setAttribute('height', '100%')
    svg.setAttribute('viewBox', `0 0 ${size.w} ${size.h}`)
    el.innerHTML = ''
    el.appendChild(svg)

    const g = document.createElementNS('http://www.w3.org/2000/svg', 'g')
    svg.appendChild(g)

    const nameToIdx = new Map(nodes.map((n, i) => [n.name, i]))
    const graph = sankey()
      .nodeId((d: any) => d.index)
      .nodeWidth(14).nodePadding(12)
      .extent([[8, 8], [size.w - 8, size.h - 8]])({
      nodes: nodes.map((n, i) => ({ ...n, index: i })),
      links: links.map(l => ({ ...l, source: nameToIdx.get(String(l.source)) ?? l.source, target: nameToIdx.get(String(l.target)) ?? l.target })) as never,
    })

    const color = scaleOrdinal(['#6366f1', '#0ea5e9', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6'])

    const linkGen = sankeyLinkHorizontal()
    for (const l of graph.links as any[]) {
      const p = document.createElementNS('http://www.w3.org/2000/svg', 'path')
      p.setAttribute('d', linkGen(l) ?? '')
      p.setAttribute('stroke', '#94a3b8')
      p.setAttribute('stroke-opacity', '0.35')
      p.setAttribute('stroke-width', String(Math.max(1, l.width ?? 1)))
      p.setAttribute('fill', 'none')
      g.appendChild(p)
    }
    for (const n of graph.nodes as any[]) {
      const r = document.createElementNS('http://www.w3.org/2000/svg', 'rect')
      r.setAttribute('x', String(n.x0)); r.setAttribute('y', String(n.y0))
      r.setAttribute('width', String(n.x1 - n.x0)); r.setAttribute('height', String(Math.max(1, n.y1 - n.y0)))
      r.setAttribute('fill', color(n.name))
      r.setAttribute('rx', '2')
      g.appendChild(r)
      const t = document.createElementNS('http://www.w3.org/2000/svg', 'text')
      t.setAttribute('x', String((n.x0 + n.x1) / 2)); t.setAttribute('y', String((n.y0 + n.y1) / 2 + 4))
      t.setAttribute('text-anchor', 'middle'); t.setAttribute('font-size', '10'); t.setAttribute('fill', '#1e293b')
      t.textContent = n.name
      g.appendChild(t)
    }
  }, [nodes, links, size])

  return <div ref={ref} style={{ width: '100%', height: 420 }} />
}
