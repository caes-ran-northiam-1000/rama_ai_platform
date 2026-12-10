import { useMemo } from 'react'
import {
  ReactFlow, Background, Controls, MiniMap,
  type Node, type Edge,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'

export interface FlowSpec {
  nodes?: Array<{ id: string; label?: string; [k: string]: unknown }>
  edges?: Array<{ id?: string; source: string; target: string; label?: string }>
}

export default function FlowDiagram({ spec }: { spec: FlowSpec }) {
  const { nodes, edges } = useMemo(() => {
    const ns: Node[] = (spec.nodes ?? []).map((n, i) => ({
      id: String(n.id),
      position: { x: (n.x as number) ?? (i % 4) * 220, y: (n.y as number) ?? Math.floor(i / 4) * 120 },
      data: { label: String(n.label ?? n.id) },
    }))
    const es: Edge[] = (spec.edges ?? []).map((e, i) => ({
      id: e.id ?? `e${i}`, source: String(e.source), target: String(e.target),
      label: e.label,
    }))
    return { nodes: ns, edges: es }
  }, [spec])

  return (
    <div style={{ width: '100%', height: 460 }}>
      <ReactFlow nodes={nodes} edges={edges} fitView proOptions={{ hideAttribution: true }}>
        <Background />
        <Controls />
        <MiniMap />
      </ReactFlow>
    </div>
  )
}
