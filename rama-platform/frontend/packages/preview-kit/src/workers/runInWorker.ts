import type { WorkerReply } from "./shared";

/**
 * Runs one request in a fresh worker and resolves with its result.
 * The worker is terminated when the request finishes, fails, or is aborted.
 */
export function runInWorker<TRequest, TResult>(
  createWorker: () => Worker,
  request: TRequest,
  transfer: Transferable[] = [],
  signal?: AbortSignal,
): Promise<TResult> {
  return new Promise<TResult>((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError());
      return;
    }

    const worker = createWorker();

    const finish = () => {
      worker.terminate();
      signal?.removeEventListener("abort", onAbort);
    };

    const onAbort = () => {
      finish();
      reject(abortError());
    };

    worker.onmessage = (event: MessageEvent<WorkerReply<TResult>>) => {
      finish();
      if (event.data.ok) {
        resolve(event.data.result);
      } else {
        reject(new Error(event.data.error));
      }
    };

    worker.onerror = (event: ErrorEvent) => {
      finish();
      reject(new Error(event.message || "Worker failed"));
    };

    signal?.addEventListener("abort", onAbort, { once: true });
    worker.postMessage(request, transfer);
  });
}

function abortError(): DOMException {
  return new DOMException("Aborted", "AbortError");
}
