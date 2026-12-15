import { createElement, lazy, Suspense, type ComponentType } from 'react'
import { registerFence } from './fenceRegistry'
import { AsciiBlock } from './blocks/AsciiBlock'
import { ChartBlock } from './blocks/ChartBlock'
import { MermaidBlock } from './blocks/MermaidBlock'
import { MathBlock } from './blocks/MathBlock'

const ArtifactFenceLazy = lazy(() => import('./ArtifactFence'))
const ArtifactFence: ComponentType<{ code: string; complete: boolean; lang?: string }> = props =>
  createElement(
    Suspense,
    { fallback: createElement('div', { className: 'rb-fence-loading', role: 'status' }, 'Loading artifact…') },
    createElement(ArtifactFenceLazy, props),
  )

// warm the same lazy chunks the block components import() internally —
// called by FenceStub as soon as a rich fence starts streaming
const loadChart = () => import('./blocks/ChartImpl')
const loadMermaid = () => import('../../lib/localRendererScript').then(({ loadLocalRenderer }) =>
  loadLocalRenderer('/vendor/mermaid.min.js', 'mermaid'))
const loadMath = () => {
  void import('katex')
  void import('katex/dist/katex.min.css')
}

// Explicit registrations. Markdown.tsx imports this module, so the registry
// is populated wherever Markdown (or RichBlocks/StreamingMarkdown) renders —
// no reliance on every entry point adding a side-effect import.
registerFence('ascii', { component: AsciiBlock, reserve: 0 })
registerFence('chart', { component: ChartBlock, reserve: 360, load: loadChart })
registerFence('mermaid', { component: MermaidBlock, reserve: 280, load: loadMermaid })
registerFence('artifact', { component: ArtifactFence, reserve: 320 })
registerFence('math', { component: MathBlock, reserve: 120, load: loadMath })
// ```math fences are renamed to language-math-fence by rehypeFenceMath in
// Markdown.tsx (so rehype-katex doesn't consume them) — route them to MathBlock too.
registerFence('math-fence', { component: MathBlock, reserve: 120, load: loadMath })

/** Direct component map kept for callers that bypass the registry. */
export const fences = {
  ascii: AsciiBlock, chart: ChartBlock, mermaid: MermaidBlock, math: MathBlock,
}
