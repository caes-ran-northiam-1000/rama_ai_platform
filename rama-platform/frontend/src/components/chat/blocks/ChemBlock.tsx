import { useEffect, useState } from 'react'
import type { RichBlock } from '../../../types'

// SMILES -> SVG via OpenChemLib (owner decision: strict parse, sanitized
// size-capped SVG, honest raw-SMILES fallback on invalid input).
const MAX_SMILES = 500
const MAX_SVG_BYTES = 60_000

type OCL = typeof import('openchemlib')
let oclPromise: Promise<OCL | null> | null = null
function loadOCL(): Promise<OCL | null> {
  if (!oclPromise) {
    oclPromise = import('openchemlib').catch(() => null)
  }
  return oclPromise
}

function smilesToSvg(OCL: OCL, smiles: string): string | null {
  const s = smiles.trim()
  if (!s || s.length > MAX_SMILES || /[\n\r]/.test(s)) return null
  try {
    const mol = OCL.Molecule.fromSmiles(s)
    if (!mol || mol.getAllAtoms() === 0 || mol.getAllAtoms() > 200) return null
    const svg = mol.toSVG(420, 320)
    if (!svg || svg.length > MAX_SVG_BYTES) return null
    // generated markup only — strip anything that could execute or fetch
    if (/<script|on\w+=|javascript:|<foreignObject|<image|href=/i.test(svg)) return null
    return svg
  } catch {
    return null
  }
}

export default function ChemBlock({ block }: { block: RichBlock }) {
  const smiles = (block.text || '').trim().split('\n')[0].trim()
  const [svg, setSvg] = useState<string | null>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading')
  useEffect(() => {
    let live = true
    setState('loading'); setSvg(null)
    void loadOCL().then((OCL) => {
      if (!live) return
      const out = OCL ? smilesToSvg(OCL, smiles) : null
      setSvg(out); setState(out ? 'ready' : 'failed')
    })
    return () => { live = false }
  }, [smiles])
  if (state === 'ready' && svg) {
    return <figure className="rb-chem" aria-label={`Chemical structure: ${smiles}`}>
      <span className="rb-genui-tag">SMILES</span>
      <div className="rb-chem-svg" role="img" aria-label={smiles}
        dangerouslySetInnerHTML={{ __html: svg }} />
      <figcaption className="muted">{smiles}</figcaption>
    </figure>
  }
  if (state === 'loading') {
    return <details className="rb-notation">
      <summary>Chemical notation</summary>
      {smiles && <pre className="rb-unknown-text">{smiles.slice(0, 500)}</pre>}
    </details>
  }
  return <details className="rb-notation">
    <summary>Chemical notation — unparsed (showing raw SMILES)</summary>
    {smiles && <pre className="rb-unknown-text">{smiles.slice(0, 500)}
      <span className="muted"> — invalid or unsupported SMILES</span></pre>}
    {!smiles && block.text && <pre className="rb-unknown-text">{block.text.slice(0, 4000)}</pre>}
  </details>
}
