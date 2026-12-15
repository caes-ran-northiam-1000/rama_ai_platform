import { useEffect, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { extensionOf } from "../../detect";
import { toError } from "../../utils/assert";
import { sourceName } from "../../utils/source";
import { runInWorker } from "../../workers/runInWorker";
import { readSourceText } from "../shared/readSource";
import shared from "../shared/viewer.module.css";
import { formatFor } from "./parse";
import { TreeView } from "./TreeView";
import type { StructuredRequest, StructuredResult } from "./types";

const MAX_BYTES = 25 * 1024 * 1024;

type Result = { ok: true; value: unknown } | { ok: false; message: string };

export default function StructuredViewer({ source, onError, onReady }: ViewerProps) {
  const name = sourceName(source);
  const format = formatFor(extensionOf(name));
  const [result, setResult] = useState<Result | null>(null);

  useEffect(() => {
    if (!format) {
      onError(new Error(`Unknown data format for ${name}`));
      return;
    }
    let cancelled = false;
    const controller = new AbortController();
    setResult(null);

    (async () => {
      try {
        const { text, truncated } = await readSourceText(source, MAX_BYTES);
        if (truncated) {
          throw new Error("This file is larger than 25 MB and can't be parsed in the browser.");
        }
        const { value } = await runInWorker<StructuredRequest, StructuredResult>(
          workerFactory,
          { text, format },
          [],
          controller.signal,
        );
        if (cancelled) return;
        setResult({ ok: true, value });
        onReady?.();
      } catch (e) {
        if (!cancelled) setResult({ ok: false, message: toError(e).message });
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [source, format]);

  if (!result) return <p className={shared.notice}>Parsing…</p>;

  if (!result.ok) {
    return (
      <div className={shared.error} role="alert">
        <p>Couldn't parse {name}.</p>
        <pre>{result.message}</pre>
      </div>
    );
  }

  return (
    <div className={shared.scroll}>
      <TreeView value={result.value} />
    </div>
  );
}

function workerFactory(): Worker {
  return new Worker(new URL("./parse.worker.ts", import.meta.url), { type: "module" });
}
