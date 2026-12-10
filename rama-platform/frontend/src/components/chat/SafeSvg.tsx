import DOMPurify from 'dompurify'
import { useMemo } from 'react'

// The ONLY allowed dangerouslySetInnerHTML sink for model-generated SVG.
// - USE_PROFILES svg: strips everything that isn't SVG
// - href/xlink:href allowed only for #fragment references (no external loads / scripts)
// - script/foreignObject and all on* handlers are removed (DOMPurify strips
//   event-handler attributes by default; foreignObject isn't in the svg profile)
DOMPurify.addHook('afterSanitizeAttributes', node => {
  for (const attr of ['href', 'xlink:href']) {
    const v = node.getAttribute(attr)
    if (v != null && v !== '' && !v.startsWith('#')) node.removeAttribute(attr)
  }
})

export function sanitizeSvg(svg: string): string {
  return DOMPurify.sanitize(svg, {
    USE_PROFILES: { svg: true, svgFilters: true },
    FORBID_TAGS: ['script', 'foreignObject', 'iframe', 'object', 'embed', 'audio', 'video'],
  })
}

export function SafeSvg({ svg, className }: { svg: string; className?: string }) {
  const clean = useMemo(() => sanitizeSvg(svg), [svg])
  return <div className={className} role="img" dangerouslySetInnerHTML={{ __html: clean }} />
}

export default SafeSvg
