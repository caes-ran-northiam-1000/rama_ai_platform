import { useMemo } from 'react'
import katex from 'katex'
import 'katex/dist/katex.min.css'

/** KaTeX display math. trust is off, so the LaTeX cannot inject HTML or links. */
export default function MathView({ source }: { source: string }) {
  const result = useMemo(() => {
    const tex = source.trim().replace(/^\$\$|\$\$$/g, '').trim()
    if (!tex) return { html: '', error: '' }
    try {
      return {
        html: katex.renderToString(tex, { displayMode: true, throwOnError: true, trust: false, strict: 'ignore' }),
        error: '',
      }
    } catch (error) {
      return { html: '', error: error instanceof Error ? error.message : 'Invalid LaTeX' }
    }
  }, [source])

  if (result.error) {
    return (
      <div role="alert" className="cv-notice is-error">
        <strong>LaTeX could not be rendered.</strong>
        <div className="cv-notice-body">{result.error}</div>
      </div>
    )
  }
  return <div className="cv-math" dangerouslySetInnerHTML={{ __html: result.html }} />
}
