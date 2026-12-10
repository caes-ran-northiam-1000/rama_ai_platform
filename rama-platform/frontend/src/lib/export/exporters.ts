/**
 * Real artifact exports — every heavy library sits behind a lazy import so
 * none of it lands in the initial bundle. Each function resolves a Blob the
 * caller downloads.
 */

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

/** PDF via jsPDF — paginated plain text of the artifact body. */
export async function exportPdf(title: string, body: string): Promise<void> {
  const { jsPDF } = await import('jspdf')
  const doc = new jsPDF({ unit: 'pt', format: 'a4' })
  const margin = 56
  const maxWidth = 595 - margin * 2
  doc.setFont('courier', 'normal')
  doc.setFontSize(8.5)
  let y = margin
  doc.setFont('helvetica', 'bold')
  doc.setFontSize(16)
  doc.text(title || 'Artifact', margin, y)
  y += 24
  doc.setFont('courier', 'normal')
  doc.setFontSize(8.5)
  for (const raw of body.split('\n')) {
    const line = raw.length > 160 ? raw.slice(0, 160) + '…' : raw
    const wrapped = doc.splitTextToSize(line, maxWidth) as string[]
    for (const part of wrapped) {
      if (y > 842 - margin) { doc.addPage(); y = margin }
      doc.text(part, margin, y)
      y += 11
    }
  }
  saveBlob(doc.output('blob'), `${title || 'artifact'}.pdf`)
}

/** DOCX via the `docx` package — headings and paragraphs from markdown-ish text. */
export async function exportDocx(title: string, body: string): Promise<void> {
  const {
    Document, Packer, Paragraph, TextRun, HeadingLevel,
  } = await import('docx')
  const children: InstanceType<typeof Paragraph>[] = [
    new Paragraph({
      heading: HeadingLevel.TITLE,
      children: [new TextRun(title || 'Artifact')],
    }),
  ]
  for (const line of body.split('\n')) {
    const heading = /^(#{1,3})\s+(.*)$/.exec(line)
    if (heading) {
      children.push(new Paragraph({
        heading: heading[1].length === 1 ? HeadingLevel.HEADING_1
          : heading[1].length === 2 ? HeadingLevel.HEADING_2 : HeadingLevel.HEADING_3,
        children: [new TextRun(heading[2])],
      }))
      continue
    }
    const bullet = /^\s*[-*]\s+(.*)$/.exec(line)
    children.push(new Paragraph({
      children: [new TextRun(bullet ? bullet[1] : line || ' ')],
      bullet: bullet ? { level: 0 } : undefined,
    }))
  }
  const doc = new Document({ sections: [{ children }] })
  const blob = await Packer.toBlob(doc)
  saveBlob(blob, `${title || 'artifact'}.docx`)
}

/** PPTX via pptxgenjs — title slide plus content as bullets. */
export async function exportPptx(title: string, body: string): Promise<void> {
  const PptxGenJS = (await import('pptxgenjs')).default
  const pptx = new PptxGenJS()
  const slide = pptx.addSlide()
  slide.addText(title || 'Artifact', { x: 0.5, y: 0.4, w: 9, h: 1, fontSize: 28, bold: true })
  const bullets = body.split('\n').map(l => l.replace(/^#+\s*/, '').trim()).filter(Boolean).slice(0, 12)
  if (bullets.length) slide.addText(bullets.map(b => ({ text: b, options: { bullet: { code: '2022' }, breakLine: true } })), { x: 0.5, y: 1.6, w: 9, h: 5, fontSize: 16 })
  const blob = await pptx.write({ outputType: 'blob' }) as Blob
  saveBlob(blob, `${title || 'artifact'}.pptx`)
}

/** PNG/SVG snapshot of a rendered preview node via html-to-image. */
export async function exportImage(node: HTMLElement, title: string, format: 'png' | 'svg'): Promise<void> {
  const mod = await import('html-to-image')
  const dataUrl = format === 'png'
    ? await mod.toPng(node, { pixelRatio: 2, backgroundColor: '#ffffff' })
    : await mod.toSvg(node, { backgroundColor: '#ffffff' })
  const res = await fetch(dataUrl)
  saveBlob(await res.blob(), `${title || 'artifact'}.${format}`)
}
