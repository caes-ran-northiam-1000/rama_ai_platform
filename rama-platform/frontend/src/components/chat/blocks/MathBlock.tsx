import { useEffect, useMemo, useState } from 'react'
import DOMPurify from 'dompurify'
import type { FenceProps } from '../RichBlock'
import { RichBlock } from '../RichBlock'

// katex emits HTML + MathML — sanitize before it hits the DOM
// (SafeSvg covers SVG; this covers the math HTML sink)
function cleanMath(html: string): string {
  return DOMPurify.sanitize(html, { USE_PROFILES: { html: true, mathMl: true, svg: true } })
}

export function MathBlock({ code, complete, lang }: FenceProps) {
  const [html, setHtml] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    if (!complete || failed) return
    let alive = true
    void import('katex/dist/katex.min.css').catch(() => undefined)
    void import('katex')
      .then(k => {
        try { return k.default.renderToString(code, { displayMode: true, throwOnError: false }) }
        catch { return null }
      })
      .then(out => { if (!alive) return; if (out == null) setFailed(true); else setHtml(out) })
      .catch(() => { if (alive) setFailed(true) })
    return () => { alive = false }
  }, [code, complete, failed])

  const clean = useMemo(() => (html == null ? '' : cleanMath(html)), [html])
  if (failed) return <pre><code>{code}</code></pre>
  // RichBlock owns the skeleton/fallback + block toolbar; `complete` here
  // means "fence closed AND katex produced output"
  return <RichBlock title="formula" minHeight={0} complete={complete && html != null} source={code} lang={lang}>
    <div className="math-block" dangerouslySetInnerHTML={{ __html: clean }} />
  </RichBlock>
}
