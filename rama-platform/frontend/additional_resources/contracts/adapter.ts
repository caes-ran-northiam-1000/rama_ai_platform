// Reference transport to adapt; not a drop-in replacement for the original scaffold.
export type ApiFailure = { code: string; message: string; requestId?: string; retryable?: boolean };
export class ApiError extends Error {
  constructor(public status: number, public detail: ApiFailure) { super(detail.message); }
}
export function createTransport(baseUrl = '/api/v1', csrfToken?: () => string | undefined) {
  return async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    headers.set('Accept', 'application/json');
    if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json');
    const method = (init.method ?? 'GET').toUpperCase();
    const csrf = csrfToken?.();
    if (csrf && !['GET', 'HEAD', 'OPTIONS'].includes(method)) headers.set('X-CSRF-Token', csrf);
    const response = await fetch(`${baseUrl}${path}`, { ...init, headers, credentials: 'include' });
    if (!response.ok) {
      const detail = await response.json().catch(() => ({ code: 'HTTP_ERROR', message: `Request failed (${response.status})` }));
      throw new ApiError(response.status, detail);
    }
    if (response.status === 204) return undefined as T;
    return response.json() as Promise<T>;
  };
}
