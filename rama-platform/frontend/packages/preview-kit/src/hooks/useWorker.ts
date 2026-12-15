import { useCallback, useEffect, useRef } from "react";
import { runInWorker } from "../workers/runInWorker";

export type WorkerFactory = () => Worker;

/**
 * Runs one-request workers and aborts outstanding work when the hook unmounts.
 * Pass a stable factory (module-level function or useCallback) to avoid needless updates.
 */
export function useWorker<TRequest, TResult>(createWorker: WorkerFactory) {
  const controllers = useRef(new Set<AbortController>());

  useEffect(() => () => {
    for (const controller of controllers.current) controller.abort();
    controllers.current.clear();
  }, []);

  const run = useCallback((request: TRequest, transfer: Transferable[] = []) => {
    const controller = new AbortController();
    controllers.current.add(controller);
    return runInWorker<TRequest, TResult>(createWorker, request, transfer, controller.signal)
      .finally(() => controllers.current.delete(controller));
  }, [createWorker]);

  const cancelAll = useCallback(() => {
    for (const controller of controllers.current) controller.abort();
    controllers.current.clear();
  }, []);

  return { run, cancelAll };
}
