import type { FenceProps } from '../RichBlock'
import { RichBlock } from '../RichBlock'

export function AsciiBlock({ code, lang }: FenceProps) {
  return <RichBlock title="diagram" minHeight={0} complete source={code} lang={lang}>
    <pre className="ascii">{code}</pre>
  </RichBlock>
}
