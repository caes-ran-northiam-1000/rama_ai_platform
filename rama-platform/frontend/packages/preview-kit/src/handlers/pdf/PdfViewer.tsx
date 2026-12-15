import { useEffect, useRef, useState } from "react";
import "pdfjs-dist/web/pdf_viewer.css";
import type { ViewerProps } from "../../types/handler";
import { toError } from "../../utils/assert";
import { sourceBlob, sourceName } from "../../utils/source";
import shared from "../shared/viewer.module.css";
import styles from "./PdfViewer.module.css";
import { getDocument, TextLayer, type PDFDocumentProxy, type PDFPageProxy, type RenderTask } from "./pdfjs";
import { PdfToolbar } from "./PdfToolbar";
import { extractPageText, findHits, type PageHit } from "./search";

const SCALES = [0.5, 0.75, 1, 1.25, 1.5, 2, 3] as const;
const DEFAULT_SCALE_INDEX = 3;
/** Search reads every page's text once. This cap keeps huge documents responsive. */
const MAX_SEARCH_PAGES = 2000;

const clamp = (n: number, min: number, max: number) => Math.min(max, Math.max(min, n));

export default function PdfViewer({ source, onError, onReady, session }: ViewerProps) {
  const name = sourceName(source);
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [page, setPage] = useState(1);
  const [scaleIndex, setScaleIndex] = useState(DEFAULT_SCALE_INDEX);
  const [rotation, setRotation] = useState<0 | 90 | 180 | 270>(0);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<PageHit[]>([]);
  const [hitIndex, setHitIndex] = useState(0);
  const [searchStatus, setSearchStatus] = useState<string | null>(null);

  const scale = SCALES[scaleIndex] ?? 1.25;
  const numPages = pdf?.numPages ?? 0;

  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const textsRef = useRef<string[] | null>(null);
  const readyRef = useRef(false);

  // Load the document. Destroy the previous one when the source changes or on unmount.
  useEffect(() => {
    let cancelled = false;
    let loaded: PDFDocumentProxy | null = null;

    textsRef.current = null;
    readyRef.current = false;
    setPdf(null);
    setPage(1);
    setRotation(0);
    setHits([]);
    setHitIndex(0);
    setSearchStatus(null);

    (async () => {
      try {
        const data = await sourceBlob(source).arrayBuffer();
        loaded = await getDocument({ data }).promise;
        if (cancelled) {
          void loaded.destroy();
          return;
        }
        setPdf(loaded);
      } catch (e) {
        if (!cancelled) onError(toError(e));
      }
    })();

    return () => {
      cancelled = true;
      void loaded?.destroy();
    };
  }, [source]);

  // Render the current page and its text layer. A page change or zoom cancels the previous render.
  useEffect(() => {
    if (!pdf || !canvasRef.current || !textRef.current) return;
    let cancelled = false;
    let renderTask: RenderTask | null = null;
    let textLayer: TextLayer | null = null;
    const canvas = canvasRef.current;
    const textDiv = textRef.current;

    (async () => {
      const pdfPage: PDFPageProxy = await pdf.getPage(page);
      if (cancelled) return;

      const dpr = window.devicePixelRatio || 1;
      const viewport = pdfPage.getViewport({ scale, rotation });
      const ctx = canvas.getContext("2d");
      if (!ctx) throw new Error("Canvas is not available in this browser");

      // Backing store is scaled for the screen's pixel density; CSS size stays at layout size
      canvas.width = Math.floor(viewport.width * dpr);
      canvas.height = Math.floor(viewport.height * dpr);
      canvas.style.width = `${viewport.width}px`;
      canvas.style.height = `${viewport.height}px`;

      renderTask = pdfPage.render({
        canvasContext: ctx,
        viewport,
        transform: [dpr, 0, 0, dpr, 0, 0],
      });
      await renderTask.promise;
      if (cancelled) return;

      textDiv.replaceChildren();
      textDiv.style.width = `${viewport.width}px`;
      textDiv.style.height = `${viewport.height}px`;
      textDiv.style.setProperty("--scale-factor", String(viewport.scale));
      textLayer = new TextLayer({
        textContentSource: pdfPage.streamTextContent(),
        container: textDiv,
        viewport,
      });
      await textLayer.render();

      if (!cancelled && !readyRef.current) {
        readyRef.current = true;
        onReady?.();
      }
    })().catch((e: unknown) => {
      if (!cancelled && !isCancellation(e)) onError(toError(e));
    });

    return () => {
      cancelled = true;
      renderTask?.cancel();
      textLayer?.cancel();
    };
  }, [pdf, page, scale, rotation]);

  // Publish controls for an external toolbar, and clear them when the viewer unmounts
  useEffect(() => {
    if (!session || !pdf) return;
    session.setControls({
      page: { current: page, total: numPages, go: goTo },
      zoom: {
        label: `${Math.round(scale * 100)}%`,
        canIn: scaleIndex < SCALES.length - 1,
        canOut: scaleIndex > 0,
        in: () => zoom(1),
        out: () => zoom(-1),
      },
      rotate: {
        left: () => setRotation((r) => ((r + 270) % 360) as 0 | 90 | 180 | 270),
        right: () => setRotation((r) => ((r + 90) % 360) as 0 | 90 | 180 | 270),
      },
    });
  }, [session, pdf, page, numPages, scale, scaleIndex]);

  useEffect(() => () => session?.setControls(null), [session]);

  useEffect(() => {
    wrapRef.current?.scrollTo({ top: 0 });
  }, [page]);

  function goTo(target: number) {
    if (numPages === 0) return;
    setPage(clamp(target, 1, numPages));
  }

  function zoom(direction: 1 | -1) {
    setScaleIndex((i) => clamp(i + direction, 0, SCALES.length - 1));
  }

  async function runSearch() {
    if (!pdf) return;
    const q = query.trim();
    if (!q) {
      setHits([]);
      setSearchStatus(null);
      return;
    }
    setSearchStatus("Searching…");
    try {
      const texts = await loadPageTexts(pdf, textsRef);
      const found = findHits(texts, q);
      setHits(found);
      setHitIndex(0);
      if (found.length === 0) {
        setSearchStatus("No matches");
        return;
      }
      const total = found.reduce((sum, h) => sum + h.count, 0);
      setSearchStatus(`${total} matches on ${found.length} pages`);
      const first = found[0];
      if (first) setPage(first.page);
    } catch (e) {
      setSearchStatus("Search failed");
      onError(toError(e));
    }
  }

  function nextMatch() {
    if (hits.length === 0) return;
    const next = (hitIndex + 1) % hits.length;
    const target = hits[next];
    setHitIndex(next);
    if (target) setPage(target.page);
  }

  function download() {
    downloadPdf(pdfBlob(source), name);
  }

  function print() {
    printPdf(pdfBlob(source));
  }

  if (!pdf) return <p className={shared.notice}>Loading PDF…</p>;

  return (
    <div className={shared.root}>
      <PdfToolbar
        page={page}
        numPages={numPages}
        onPageChange={goTo}
        scaleLabel={`${Math.round(scale * 100)}%`}
        canZoomIn={scaleIndex < SCALES.length - 1}
        canZoomOut={scaleIndex > 0}
        onZoomIn={() => zoom(1)}
        onZoomOut={() => zoom(-1)}
        query={query}
        onQueryChange={setQuery}
        onSearch={runSearch}
        searchStatus={searchStatus}
        canNextMatch={hits.length > 1}
        onNextMatch={nextMatch}
        onPrint={print}
        onDownload={download}
        showNavigation={session?.placement !== "external"}
      />
      <div ref={wrapRef} className={styles.wrap}>
        <div className={styles.page}>
          <canvas ref={canvasRef} className={styles.canvas} aria-hidden="true" />
          <div ref={textRef} className="textLayer" />
        </div>
      </div>
    </div>
  );
}

/** Reads each page's text once and caches it for later searches. */
async function loadPageTexts(
  doc: PDFDocumentProxy,
  cache: { current: string[] | null },
): Promise<string[]> {
  if (cache.current) return cache.current;
  const count = Math.min(doc.numPages, MAX_SEARCH_PAGES);
  const texts: string[] = [];
  for (let i = 1; i <= count; i++) {
    const page = await doc.getPage(i);
    texts.push(extractPageText(await page.getTextContent()));
  }
  cache.current = texts;
  return texts;
}

/** Re-wraps the source so the browser treats it as a PDF even if its stored type is generic. */
function pdfBlob(source: ViewerProps["source"]): Blob {
  return new Blob([sourceBlob(source)], { type: "application/pdf" });
}

function downloadPdf(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * Prints through a hidden iframe so the page's own UI stays out of the printout.
 * The blob URL stays alive for a minute, long enough for the print dialog.
 */
function printPdf(blob: Blob) {
  const url = URL.createObjectURL(blob);
  const frame = document.createElement("iframe");
  frame.style.display = "none";
  frame.src = url;
  frame.onload = () => {
    frame.contentWindow?.focus();
    frame.contentWindow?.print();
  };
  document.body.appendChild(frame);
  window.setTimeout(() => {
    frame.remove();
    URL.revokeObjectURL(url);
  }, 60_000);
}

function isCancellation(error: unknown): boolean {
  return error instanceof Error && error.name === "RenderingCancelledException";
}
