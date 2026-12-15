import { useCallback, useEffect, useState } from "react";
import type { DetectedType, PreviewSource } from "../types/handler";
import { detectFileType } from "../detect";
import { toError } from "../utils/assert";
import type { Registry, ViewerComponent } from "./registry";

export type PreviewStatus =
  | "idle"
  | "detecting"
  | "loading"
  | "ready"
  | "unsupported"
  | "error";

interface PreviewState {
  status: PreviewStatus;
  /** Source after URL resolution. Viewers receive this, never the raw URL. */
  resolved: PreviewSource | null;
  detected: DetectedType | null;
  Viewer: ViewerComponent | null;
  error: Error | null;
}

const IDLE: PreviewState = {
  status: "idle",
  resolved: null,
  detected: null,
  Viewer: null,
  error: null,
};

export interface UseFilePreviewOptions {
  registry: Registry;
  /** Bytes read from the start of the file for detection. */
  maxDetectBytes?: number;
}

export interface FilePreview extends PreviewState {
  /** Re-runs detection and loading, e.g. after a network failure. */
  reload: () => void;
  /** Lets a viewer report an unrecoverable error after it has loaded. */
  fail: (error: Error) => void;
}

/**
 * Drives one file through detect → load → ready.
 *
 * Memoize `source` in the caller. A new object on every render restarts the pipeline.
 */
export function useFilePreview(
  source: PreviewSource | null,
  { registry, maxDetectBytes }: UseFilePreviewOptions,
): FilePreview {
  const [state, setState] = useState<PreviewState>(IDLE);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!source) {
      setState(IDLE);
      return;
    }

    let cancelled = false;
    const controller = new AbortController();
    setState({ ...IDLE, status: "detecting" });

    (async () => {
      try {
        const resolved =
          source.kind === "url"
            ? await fetchAsBlob(source.url, source.name, controller.signal)
            : source;
        if (cancelled) return;

        const detected = await detectFileType(resolved, {
          handlers: registry.handlers,
          headBytes: maxDetectBytes,
        });
        if (cancelled) return;

        if (!detected) {
          setState({ ...IDLE, status: "unsupported", resolved });
          return;
        }

        const handler = registry.getHandler(detected.handlerId);
        if (!handler) {
          throw new Error(`No handler registered for "${detected.handlerId}"`);
        }

        setState({ ...IDLE, status: "loading", resolved, detected });
        const Viewer = await registry.loadViewer(handler);
        if (cancelled) return;

        setState({ status: "ready", resolved, detected, Viewer, error: null });
      } catch (e) {
        if (cancelled) return;
        setState({ ...IDLE, status: "error", error: toError(e) });
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [source, registry, maxDetectBytes, attempt]);

  const reload = useCallback(() => setAttempt((n) => n + 1), []);
  const fail = useCallback(
    (error: Error) => setState((s) => ({ ...s, status: "error", error })),
    [],
  );

  return { ...state, reload, fail };
}

async function fetchAsBlob(
  url: string,
  name: string,
  signal: AbortSignal,
): Promise<PreviewSource> {
  const response = await fetch(url, { signal });
  if (!response.ok) {
    throw new Error(`Failed to fetch ${name}: HTTP ${response.status}`);
  }
  return { kind: "blob", blob: await response.blob(), name };
}
