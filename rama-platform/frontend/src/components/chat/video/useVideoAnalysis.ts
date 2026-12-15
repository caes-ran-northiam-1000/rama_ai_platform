import { useCallback, useEffect, useReducer, useRef } from "react";
import { isAbortError } from "../../../lib/api/client";
import { analysisReducer, INITIAL_ANALYSIS, type AnalysisState } from "./analysisState";
import { videoAnalysisApi, type JobStatus, type VideoAnalysisApi } from "./videoAnalysisApi";
import { parseVideoAnalysis } from "./videoAnalysisSchema";

const POLL_MS = 1000;
const MAX_POLL_MS = 5000;
/** Consecutive poll failures tolerated before the analysis is marked failed. */
const MAX_POLL_FAILURES = 3;

interface Run {
  controller: AbortController;
  jobId: string | null;
}

export interface VideoAnalysisHandle {
  state: AnalysisState;
  busy: boolean;
  start: () => void;
  cancel: () => void;
}

/**
 * Runs the background analysis for one attachment.
 *
 * - Changing `attachmentId` or unmounting aborts the poll loop and cancels the server job, so
 *   a result for one clip can never land in another.
 * - Each start creates a new run. Only the current run may update state, so a superseded
 *   run's late response is dropped.
 */
export function useVideoAnalysis(
  attachmentId: string | undefined,
  api: VideoAnalysisApi = videoAnalysisApi,
): VideoAnalysisHandle {
  const [state, dispatch] = useReducer(analysisReducer, INITIAL_ANALYSIS);
  const runRef = useRef<Run | null>(null);

  const abortRun = useCallback(
    (cancelOnServer: boolean) => {
      const run = runRef.current;
      runRef.current = null;
      if (!run) return;
      run.controller.abort();
      if (cancelOnServer && run.jobId) {
        // The job may already have finished, so a failed cancel is expected and harmless
        void api.cancelJob(run.jobId).catch(() => undefined);
      }
    },
    [api],
  );

  // Reset everything when the attachment changes, and cancel in-flight work on unmount
  useEffect(() => {
    dispatch({ type: "reset" });
    return () => abortRun(true);
  }, [attachmentId, abortRun]);

  const start = useCallback(() => {
    if (!attachmentId) return;
    abortRun(true);

    const run: Run = { controller: new AbortController(), jobId: null };
    runRef.current = run;
    const isCurrent = () => runRef.current === run && !run.controller.signal.aborted;
    dispatch({ type: "start" });

    void (async () => {
      try {
        const jobId = await api.startJob(attachmentId, run.controller.signal);
        if (!isCurrent()) return;
        run.jobId = jobId;
        dispatch({ type: "job", jobId });

        let delay = POLL_MS;
        let failures = 0;
        while (isCurrent()) {
          // Only the network call is retried. A malformed response is a permanent failure, handled below.
          let status: JobStatus;
          try {
            status = await api.getJob(jobId, run.controller.signal);
            failures = 0;
          } catch (error) {
            if (isAbortError(error) || !isCurrent()) return;
            failures++;
            if (failures >= MAX_POLL_FAILURES) throw error;
            await sleep(delay, run.controller.signal);
            delay = Math.min(MAX_POLL_MS, Math.round(delay * 1.3));
            continue;
          }
          if (!isCurrent()) return;

          if (status.status === "succeeded") {
            const analysis = parseVideoAnalysis(status.result);
            runRef.current = null;
            dispatch({ type: "ready", analysis });
            return;
          }
          if (status.status === "failed") {
            runRef.current = null;
            dispatch({ type: "failed", message: status.error || "Video analysis failed." });
            return;
          }
          if (status.status === "cancelled") {
            runRef.current = null;
            dispatch({ type: "cancelled" });
            return;
          }
          dispatch({ type: "progress", progress: status.progress ?? null });

          await sleep(delay, run.controller.signal);
          delay = Math.min(MAX_POLL_MS, Math.round(delay * 1.3));
        }
      } catch (error) {
        if (isAbortError(error) || !isCurrent()) return;
        runRef.current = null;
        dispatch({
          type: "failed",
          message: error instanceof Error ? error.message : "Video analysis failed.",
        });
      }
    })();
  }, [attachmentId, api, abortRun]);

  const cancel = useCallback(() => {
    abortRun(true);
    dispatch({ type: "cancelled" });
  }, [abortRun]);

  return { state, busy: state.phase === "running", start, cancel };
}

/** Resolves after `ms`, or rejects with an AbortError as soon as the signal fires. */
function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal.addEventListener("abort", onAbort, { once: true });
  });
}
