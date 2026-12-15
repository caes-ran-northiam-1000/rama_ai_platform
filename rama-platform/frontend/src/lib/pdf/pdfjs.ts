import { GlobalWorkerOptions, getDocument, TextLayer } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'

// Single ownership point for PDF.js and its same-origin bundled worker.
GlobalWorkerOptions.workerSrc = workerUrl

export { getDocument, TextLayer }
export type { PDFDocumentProxy, PDFPageProxy, RenderTask } from 'pdfjs-dist'
