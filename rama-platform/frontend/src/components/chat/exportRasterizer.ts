import { createDispatchingRasterizer, type ChartRasterizer } from '../../lib/export/charts'
import { createPlotlyRasterizer, type PlotlyLike } from '../../lib/export/chartRasterizers'

const PLOTLY_SRC = '/vendor/plotly.min.js'
let loading: Promise<PlotlyLike> | null = null

/** Loads the vendored Plotly build once and returns its global object. */
function loadPlotly(): Promise<PlotlyLike> {
  if (loading) return loading
  loading = new Promise<PlotlyLike>((resolve, reject) => {
    const existing = (window as unknown as { Plotly?: PlotlyLike }).Plotly
    if (existing) {
      resolve(existing)
      return
    }
    const script = document.createElement('script')
    script.src = PLOTLY_SRC
    script.async = true
    script.onload = () => {
      const plotly = (window as unknown as { Plotly?: PlotlyLike }).Plotly
      if (plotly) resolve(plotly)
      else reject(new Error('Plotly did not initialize.'))
    }
    script.onerror = () => {
      loading = null
      reject(new Error('The chart library could not be loaded.'))
    }
    document.head.appendChild(script)
  })
  return loading
}

let rasterizer: ChartRasterizer | null = null

/** Chart renderer used by document exports. Vega specs are not yet rasterized and report a per-chart failure. */
export function documentRasterizer(): ChartRasterizer {
  rasterizer ??= createDispatchingRasterizer({ plotly: createPlotlyRasterizer(loadPlotly) })
  return rasterizer
}
