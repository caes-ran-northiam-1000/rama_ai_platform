import { Component, useRef, type ReactNode } from 'react'
import { BlockToolbar, blockIdFor } from './BlockToolbar'

export type FenceProps = { code: string; complete: boolean; lang?: string }

class Boundary extends Component<{ fallback: ReactNode; children: ReactNode }, { bad: boolean }> {
  state = { bad: false }
  static getDerivedStateFromError() { return { bad: true } }
  render() { return this.state.bad ? this.props.fallback : this.props.children }
}

export function RichBlock({ title, minHeight, complete, source, lang, children }: {
  title: string
  minHeight: number
  complete: boolean
  source: string
  lang?: string
  children: ReactNode
}) {
  const figRef = useRef<HTMLElement>(null)
  const blockLang = lang ?? title
  const blockId = blockIdFor(blockLang, source)
  const raw = <pre className="rich-fallback"><code>{source}</code></pre>
  return <figure ref={figRef} className="rich-block" style={{ minHeight }} aria-label={title} data-block-id={blockId} aria-busy={complete ? undefined : true}>
    {complete && <BlockToolbar code={source} lang={blockLang} blockId={blockId} root={figRef} />}
    {complete
      ? <Boundary fallback={raw}><div className="rich-in">{children}</div></Boundary>
      : <div className="rich-skeleton">Drawing {title}…</div>}
  </figure>
}
