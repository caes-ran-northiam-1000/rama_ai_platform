import { defineArtifact, type ArtifactDefinition } from './define'
import { ArtifactEnvelope } from './contract/envelope'
import { LooseSpec, GraphSpec, TableSpec, VegaSpec, TimelineSpec, SankeySpec, MathPlotSpec, PivotSpec, GeoSpec, MolSpec, MediaSpec } from './contract/spec'

const definitions = [
  defineArtifact({ type: 'cytoscape', label: 'Knowledge network', runtime: 'canvas2d', schema: GraphSpec, load: () => import('../components/chat/renderers/CytoscapeGraph') as any }),
  defineArtifact({ type: 'graph', label: 'Graph', runtime: 'canvas2d', schema: GraphSpec, load: () => import('../components/chat/renderers/CytoscapeGraph') as any }),
  defineArtifact({ type: 'plotly', label: 'Chart', runtime: 'canvas2d', schema: LooseSpec, load: () => import('../components/chat/renderers/PlotlyChart') as any }),
  defineArtifact({ type: 'vega', label: 'Chart', runtime: 'canvas2d', schema: VegaSpec, load: () => import('../components/chat/renderers/VegaChart') as any }),
  defineArtifact({ type: 'table', label: 'Table', runtime: 'dom', schema: TableSpec, load: () => import('../components/chat/renderers/DataTable') as any }),
  defineArtifact({ type: 'timeline', label: 'Timeline', runtime: 'dom', schema: TimelineSpec, load: () => import('../components/chat/renderers/TimelineView') as any }),
  defineArtifact({ type: 'sankey', label: 'Flow', runtime: 'canvas2d', schema: SankeySpec, load: () => import('../components/chat/renderers/SankeyChart') as any }),
  defineArtifact({ type: 'mindmap', label: 'Mind map', runtime: 'dom', schema: LooseSpec, load: () => import('../components/chat/renderers/MindMap') as any }),
  defineArtifact({ type: 'mathplot', label: 'Math plot', runtime: 'canvas2d', schema: MathPlotSpec, load: () => import('../components/chat/renderers/MafsPlot') as any }),
  defineArtifact({ type: 'pivot', label: 'Data grid', runtime: 'worker', schema: PivotSpec, load: () => import('../components/chat/renderers/PerspectiveTable') as any }),
  defineArtifact({ type: 'map', label: 'Map', runtime: 'webgl', schema: GeoSpec, load: () => import('../components/chat/renderers/GeoMap') as any }),
  defineArtifact({ type: 'mol3d', label: 'Structure', runtime: 'webgl', schema: MolSpec, load: () => import('../components/chat/renderers/MolViewer') as any }),
  defineArtifact({ type: 'pdf', label: 'Document', runtime: 'dom', schema: MediaSpec, load: () => import('../components/chat/renderers/PdfViewer') as any }),
  defineArtifact({ type: 'audio', label: 'Audio', runtime: 'dom', schema: MediaSpec, load: () => import('../components/chat/renderers/AudioWave') as any }),
]

const byType = new Map<string, ArtifactDefinition<any>>(definitions.map(d => [d.type, d]))
export const getDefinition = (type: string) => byType.get(type)
export { ArtifactEnvelope }
