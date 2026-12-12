import { useEffect, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { toError } from "../../utils/assert";
import { sourceBlob } from "../../utils/source";
import { runInWorker } from "../../workers/runInWorker";
import { sanitizeHtml } from "../shared/sanitize";
import shared from "../shared/viewer.module.css";
import styles from "./DocxViewer.module.css";
import type { DocxRequest, DocxResult } from "./types";

const MAX_BYTES = 25 * 1024 * 1024;

interface Converted {
  html: string;
  warnings: number;
}

export default function DocxViewer({ source, onError, onReady }: ViewerProps) {
  const [doc, setDoc] = useState<Converted | null>(null);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    setDoc(null);

    (async () => {
      try {
        const buffer = await sourceBlob(source).arrayBuffer();
        if (buffer.byteLength > MAX_BYTES) {
          throw new Error("This document is larger than 25 MB.");
        }
        const result = await runInWorker<DocxRequest, DocxResult>(
          () => new Worker(new URL("./convert.worker.ts", import.meta.url), { type: "module" }),
          { buffer },
          [buffer],
          controller.signal,
        );
        if (cancelled) return;
        setDoc({ html: sanitizeHtml(result.html), warnings: result.warnings.length });
        onReady?.();
      } catch (e) {
        if (!cancelled) onError(toError(e));
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [source]);

  if (!doc) return <p className={shared.notice}>Converting document…</p>;

  return (
    <div className={shared.root}>
      {doc.warnings > 0 && (
        <p className={shared.notice} role="status">
          {doc.warnings} {doc.warnings === 1 ? "part" : "parts"} of this document couldn't be
          converted, such as some formatting or embedded objects.
        </p>
      )}
      <div className={shared.scroll}>
        <article className={styles.doc} dangerouslySetInnerHTML={{ __html: doc.html }} />
      </div>
    </div>
  );
}
