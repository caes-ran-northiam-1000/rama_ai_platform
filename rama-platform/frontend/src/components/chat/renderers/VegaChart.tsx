import { VegaEmbed } from 'react-vega'

export default function VegaChart({ spec }: { spec: Record<string, unknown> }) {
  return <VegaEmbed spec={spec as never} options={{ actions: false } as never} style={{ width: '100%' }} />
}
