import { useEffect, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { toError } from "../../utils/assert";
import { sourceBlob } from "../../utils/source";
import { runInWorker } from "../../workers/runInWorker";
import { sanitizeHtml } from "../shared/sanitize";
import shared from "../shared/viewer.module.css";
import docStyles from "../docx/DocxViewer.module.css";
import type { RtfRequest, RtfResult } from "./types";

const MAX_BYTES = 10 * 1024 * 1024;

export default function RtfViewer({ source, onError, onReady }: ViewerProps) {
  const [html, setHtml] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    setHtml(null);

    (async () => {
      try {
        const buffer = await sourceBlob(source).arrayBuffer();
        if (buffer.byteLength > MAX_BYTES) {
          throw new Error("This file is larger than 10 MB.");
        }
        const result = await runInWorker<RtfRequest, RtfResult>(
          () => new Worker(new URL("./convert.worker.ts", import.meta.url), { type: "module" }),
          { buffer },
          [buffer],
          controller.signal,
        );
        if (cancelled) return;
        setHtml(sanitizeHtml(result.html));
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

  if (html === null) return <p className={shared.notice}>Converting document…</p>;

  return (
    <div className={shared.root}>
      <div className={shared.scroll}>
        <article className={docStyles.doc} dangerouslySetInnerHTML={{ __html: html }} />
      </div>
    </div>
  );
}
