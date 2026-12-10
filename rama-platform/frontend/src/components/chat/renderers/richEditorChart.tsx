import { mergeAttributes, Node, ReactNodeViewRenderer, NodeViewWrapper, type NodeViewProps } from '@tiptap/react'
import type { ReactNode } from 'react'
import { decodeChartFence, encodeChartFence } from '../../../lib/export/chartBlock'

/**
 * A live chart inside a document. The node stores its spec as JSON and writes
 * a fenced ```chart block to Markdown, which the exporters turn into a
 * rendered figure. Rendering is injected, so the editor does not depend on a
 * particular chart library.
 */
export interface ChartNodeOptions {
  renderChart: (spec: Record<string, unknown>) => ReactNode
}

export function escapeAttr(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function parseSpec(raw: string | null): Record<string, unknown> {
  if (!raw) return {}
  try {
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}
  } catch {
    return {}
  }
}

/** HTML that markdown-it emits for a ```chart fence, so the editor can rebuild the node on load. */
export function chartFenceHtml(body: string): string | null {
  const data = decodeChartFence(body)
  if (!data) return null
  return `<div data-chart-block data-spec="${escapeAttr(JSON.stringify(data.spec))}" data-caption="${escapeAttr(data.caption ?? '')}" data-id="${escapeAttr(data.id ?? '')}"></div>\n`
}

function ChartNodeView({ node, extension, updateAttributes, selected }: NodeViewProps) {
  const options = extension.options as ChartNodeOptions
  const caption = String(node.attrs.caption ?? '')
  const id = String(node.attrs.id ?? '')
  return (
    <NodeViewWrapper className={`rich-chart${selected ? ' is-selected' : ''}`} data-drag-handle>
      {options.renderChart(node.attrs.spec as Record<string, unknown>)}
      <div className="rich-chart-meta">
        <label>
          Caption
          <input
            value={caption}
            onChange={event => updateAttributes({ caption: event.target.value })}
            placeholder="Describe the chart"
          />
        </label>
        <label>
          Reference id
          <input
            value={id}
            onChange={event => updateAttributes({ id: event.target.value.replace(/[^A-Za-z0-9_-]/g, '') })}
            placeholder="e.g. revenue"
          />
        </label>
      </div>
    </NodeViewWrapper>
  )
}

export const ChartBlock = Node.create<ChartNodeOptions>({
  name: 'chartBlock',
  group: 'block',
  atom: true,
  draggable: true,
  selectable: true,

  addOptions() {
    return { renderChart: () => null }
  },

  addAttributes() {
    return {
      spec: {
        default: {},
        parseHTML: element => parseSpec(element.getAttribute('data-spec')),
        renderHTML: attributes => ({ 'data-spec': JSON.stringify(attributes.spec ?? {}) }),
      },
      caption: {
        default: '',
        parseHTML: element => element.getAttribute('data-caption') ?? '',
        renderHTML: attributes => ({ 'data-caption': attributes.caption ?? '' }),
      },
      id: {
        default: '',
        parseHTML: element => element.getAttribute('data-id') ?? '',
        renderHTML: attributes => ({ 'data-id': attributes.id ?? '' }),
      },
    }
  },

  parseHTML() {
    return [{ tag: 'div[data-chart-block]' }]
  },

  renderHTML({ HTMLAttributes }) {
    return ['div', mergeAttributes(HTMLAttributes, { 'data-chart-block': '' })]
  },

  addNodeView() {
    return ReactNodeViewRenderer(ChartNodeView)
  },

  addStorage() {
    return {
      markdown: {
        serialize(state: { write(text: string): void; closeBlock(node: unknown): void }, node: { attrs: Record<string, unknown> }) {
          state.write(encodeChartFence({
            id: (node.attrs.id as string) || undefined,
            caption: (node.attrs.caption as string) || undefined,
            spec: (node.attrs.spec as Record<string, unknown>) ?? {},
          }))
          state.closeBlock(node)
        },
        parse: {
          setup(markdownit: {
            renderer: { rules: Record<string, unknown>; renderToken: (...args: unknown[]) => string }
          }) {
            const fallback = markdownit.renderer.rules.fence as ((...args: unknown[]) => string) | undefined
            markdownit.renderer.rules.fence = (tokens: { info: string; content: string }[], index: number, ...rest: unknown[]) => {
              const token = tokens[index]
              if (token.info.trim().toLowerCase() === 'chart') {
                const html = chartFenceHtml(token.content)
                if (html) return html
              }
              return fallback
                ? fallback(tokens, index, ...rest)
                : markdownit.renderer.renderToken(tokens, index, rest[0])
            }
          },
          updateDOM() {
            // Chart nodes are rebuilt from their data attributes; nothing to clean up.
          },
        },
      },
    }
  },
})
