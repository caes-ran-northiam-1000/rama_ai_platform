/** Reply shape every worker sends back. */
export type WorkerReply<T> = { ok: true; result: T } | { ok: false; error: string };

/**
 * Worker-side entry point. Runs `handler` for each message and posts back a
 * WorkerReply, so errors cross the thread boundary as messages, not crashes.
 */
export function defineWorker<TRequest, TResult>(
  handler: (request: TRequest) => TResult | Promise<TResult>,
): void {
  self.onmessage = async (event: MessageEvent<TRequest>) => {
    let reply: WorkerReply<TResult>;
    try {
      reply = { ok: true, result: await handler(event.data) };
    } catch (error) {
      reply = { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
    self.postMessage(reply);
  };
}
