import type { ChartRasterizer, RenderOptions, RenderedImage } from './charts'
import { base64ToBytes } from './images'

/**
 * Browser rasterizers. Each renders the chart into a detached, off-screen node
 * so the PNG matches what the editor shows, then removes the node. Heavy
 * libraries are supplied by the caller so this module stays free of bundling
 * decisions.
 */

function offscreenHost(width: number, height: number): HTMLDivElement {
  const host = document.createElement('div')
  host.setAttribute('aria-hidden', 'true')
  Object.assign(host.style, {
    position: 'fixed',
    left: '-10000px',
    top: '0',
    width: `${width}px`,
    height: `${height}px`,
    pointerEvents: 'none',
  })
  document.body.appendChild(host)
  return host
}

function dataUrlToImage(dataUrl: string, width: number, height: number): RenderedImage {
  const comma = dataUrl.indexOf(',')
  if (!dataUrl.startsWith('data:image/png') || comma < 0) throw new Error('renderer did not return a PNG')
  return { bytes: base64ToBytes(dataUrl.slice(comma + 1)), width, height }
}

export interface PlotlyLike {
  newPlot(el: HTMLElement, data: unknown[], layout?: object, config?: object): Promise<unknown>
  toImage(el: HTMLElement, options: { format: 'png'; width: number; height: number; scale: number }): Promise<string>
  purge(el: HTMLElement): void
}

export function createPlotlyRasterizer(load: () => Promise<PlotlyLike>): ChartRasterizer {
  return {
    async render(spec, options: RenderOptions) {
      const Plotly = await load()
      const host = offscreenHost(options.width, options.height)
      try {
        const data = Array.isArray(spec.data) ? spec.data : []
        const layout = {
          ...((spec.layout as object | undefined) ?? {}),
          width: options.width,
          height: options.height,
          paper_bgcolor: options.background,
          plot_bgcolor: options.background,
          autosize: false,
        }
        await Plotly.newPlot(host, data, layout, { staticPlot: true, displayModeBar: false })
        const dataUrl = await Plotly.toImage(host, {
          format: 'png',
          width: options.width,
          height: options.height,
          scale: options.scale,
        })
        Plotly.purge(host)
        return dataUrlToImage(dataUrl, options.width * options.scale, options.height * options.scale)
      } finally {
        host.remove()
      }
    },
  }
}

export interface VegaViewLike {
  toImageURL(type: 'png', scale: number): Promise<string>
}

export type VegaEmbed = (
  el: HTMLElement,
  spec: Record<string, unknown>,
) => Promise<{ view: VegaViewLike; finalize(): void }>

export function createVegaRasterizer(embed: () => Promise<VegaEmbed>): ChartRasterizer {
  return {
    async render(spec, options: RenderOptions) {
      const run = await embed()
      const host = offscreenHost(options.width, options.height)
      try {
        const sized = { ...spec, width: options.width, height: options.height, background: options.background }
        const result = await run(host, sized)
        const dataUrl = await result.view.toImageURL('png', options.scale)
        result.finalize()
        return dataUrlToImage(dataUrl, options.width * options.scale, options.height * options.scale)
      } finally {
        host.remove()
      }
    },
  }
}
