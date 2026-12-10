import { useEffect, useRef, useState } from 'react'
import { Document, Page, pdfjs } from 'react-pdf'
import 'react-pdf/dist/Page/AnnotationLayer.css'
import 'react-pdf/dist/Page/TextLayer.css'

// Worker served from the app's own bundle, not a third-party CDN.
pdfjs.GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).toString()

const MIN_ZOOM = 0.5
const MAX_ZOOM = 3

/** Paged PDF viewer: page controls, zoom, and a width that follows the panel. */
export default function PdfViewer({ url }: { url: string }) {
  const wrap = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(360)
  const [pages, setPages] = useState(0)
  const [page, setPage] = useState(1)
  const [zoom, setZoom] = useState(1)

  useEffect(() => {
    const el = wrap.current
    if (!el) return
    const ro = new ResizeObserver(() => setWidth(Math.max(200, el.clientWidth - 24)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  return (
    <div className="cv-pdf" ref={wrap}>
      <div className="cv-pdf-bar" role="toolbar" aria-label="PDF controls">
        <button type="button" onClick={() => setPage(p => Math.max(1, p - 1))} disabled={page <= 1} aria-label="Previous page">‹</button>
        <span>{page} / {pages || '…'}</span>
        <button type="button" onClick={() => setPage(p => Math.min(pages, p + 1))} disabled={!pages || page >= pages} aria-label="Next page">›</button>
        <span className="cv-spacer" />
        <button type="button" onClick={() => setZoom(z => Math.max(MIN_ZOOM, +(z - 0.25).toFixed(2)))} disabled={zoom <= MIN_ZOOM} aria-label="Zoom out">−</button>
        <span>{Math.round(zoom * 100)}%</span>
        <button type="button" onClick={() => setZoom(z => Math.min(MAX_ZOOM, +(z + 0.25).toFixed(2)))} disabled={zoom >= MAX_ZOOM} aria-label="Zoom in">+</button>
      </div>
      <Document
        file={url}
        onLoadSuccess={({ numPages }) => { setPages(numPages); setPage(1) }}
        loading="Loading PDF…"
        error="This PDF could not be loaded."
        noData="No PDF to show."
      >
        <Page pageNumber={page} width={Math.round(width * zoom)} renderTextLayer renderAnnotationLayer />
      </Document>
    </div>
  )
}
