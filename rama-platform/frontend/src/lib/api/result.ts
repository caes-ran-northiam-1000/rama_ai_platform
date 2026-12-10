// Shared typed API result boundary (RG-I.1 pattern, generalized).
// Transport errors are classified once so every domain seam can
// distinguish missing/inaccessible/validation/network/server instead
// of collapsing them into one generic failure.
export type ApiErrorKind =
  | 'not_found'      // 404 — missing or outside principal scope
  | 'forbidden'      // 403 — authenticated but not permitted
  | 'unauthorized'   // 401 — session expired
  | 'validation'     // other 4xx — rejected input
  | 'network'        // fetch/transport failure — retryable
  | 'server'         // 5xx — backend failure — retryable

export type ApiResult<T> =
  | { ok: true; value: T }
  | { ok: false; kind: ApiErrorKind; message: string }

export function classifyApiError(err: unknown): { kind: ApiErrorKind; message: string } {
  const status = (err as { status?: number })?.status
  const message = err instanceof Error ? err.message : 'Request failed'
  if (status === 404) return { kind: 'not_found', message }
  if (status === 403) return { kind: 'forbidden', message }
  if (status === 401) return { kind: 'unauthorized', message }
  if (typeof status === 'number' && status >= 400 && status < 500)
    return { kind: 'validation', message }
  if (typeof status === 'number' && status >= 500)
    return { kind: 'server', message }
  return { kind: 'network', message }
}

export async function callApi<T>(fn: () => Promise<T>): Promise<ApiResult<T>> {
  try {
    return { ok: true, value: await fn() }
  } catch (err) {
    const { kind, message } = classifyApiError(err)
    return { ok: false, kind, message }
  }
}
