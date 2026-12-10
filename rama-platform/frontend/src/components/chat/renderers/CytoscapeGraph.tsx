import { useEffect, useRef } from 'react'
import cytoscape from 'cytoscape'

export interface CyNode { id: string; label?: string; group?: string }
export interface CyEdge { source: string; target: string; label?: string }

const PALETTE = {
  light: { node: '#2f5bea', edge: '#8a94a6', text: '#1b1f2a', bg: '#ffffff' },
  dark: { node: '#7b9bff', edge: '#6b7486', text: '#e8ebf2', bg: '#0f172a' },
}

export default function CytoscapeGraph({ nodes, edges, dark, onNodeClick }: { nodes: CyNode[]; edges: CyEdge[]; dark?: boolean; onNodeClick?: (id: string) => void }) {
  const host = useRef<HTMLDivElement>(null)
  const clickRef = useRef(onNodeClick)
  clickRef.current = onNodeClick

  useEffect(() => {
    if (!host.current) return
    const p = PALETTE[dark ? 'dark' : 'light']
    const cy = cytoscape({
      container: host.current,
      elements: [
        ...nodes.map(n => ({ data: { id: n.id, label: n.label ?? n.id, group: n.group } })),
        ...edges.map((e, i) => ({ data: { id: `e${i}`, source: e.source, target: e.target, label: e.label } })),
      ],
      userZoomingEnabled: true,
      userPanningEnabled: true,
      style: [
        { selector: 'node', style: { 'background-color': p.node, label: 'data(label)', color: p.text, 'font-size': 11, 'text-valign': 'bottom', 'text-margin-y': 8, 'text-max-width': '140px', 'text-wrap': 'ellipsis', 'min-width': '56px', 'min-height': '56px', shape: 'round-rectangle', padding: '10px' } },
        { selector: 'edge', style: { width: 1.5, 'line-color': p.edge, 'target-arrow-color': p.edge, 'target-arrow-shape': 'triangle', 'curve-style': 'bezier', label: 'data(label)', 'font-size': 9, color: p.text, 'text-rotation': 'autorotate', 'text-margin-y': -6 } },
      ],
    })
    cy.on('tap', 'node', (evt) => { clickRef.current?.(evt.target.id()) })
    // Healthy margins: strong repulsion + longer ideal edges keep nodes
    // apart; padding insets everything from the container edges.
    cy.layout({
      name: 'cose', animate: false, fit: true, padding: 64,
      nodeRepulsion: 12000, idealEdgeLength: 140,
      edgeElasticity: 60, gravity: 0.6, numIter: 300,
    }).run()
    return () => { cy.destroy() }
  }, [nodes, edges, dark])

  return <div ref={host} style={{ width: '100%', height: 460 }} />
}
