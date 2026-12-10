import { useEffect, useRef } from 'react'
import { Transformer } from 'markmap-lib'
import { Markmap } from 'markmap-view'

const transformer = new Transformer()

export default function MindMap({ content }: { content: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const mmRef = useRef<Markmap | null>(null)

  useEffect(() => {
    if (!ref.current) return
    const { root } = transformer.transform(content)
    if (!mmRef.current) {
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
      svg.setAttribute('width', '100%'); svg.setAttribute('height', '100%')
      ref.current.appendChild(svg)
      mmRef.current = Markmap.create(svg)
    }
    void mmRef.current.setData(root).then(() => mmRef.current?.fit())
  }, [content])

  useEffect(() => () => { mmRef.current?.destroy(); mmRef.current = null }, [])
  return <div ref={ref} style={{ width: '100%', height: 420 }} />
}
