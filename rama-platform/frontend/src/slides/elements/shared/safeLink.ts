/**
 * Restricts links loaded from user-authored decks to browser-safe navigation
 * schemes. Relative and fragment-only links are allowed; executable/data URLs
 * are intentionally rejected.
 */
const SAFE_PROTOCOLS = new Set(['http:', 'https:', 'mailto:', 'tel:']);
const BASE_URL = 'https://slides.invalid/';

export function safeLinkHref(value: string | undefined): string | undefined {
  if (typeof value !== 'string') return undefined;
  const href = value.trim();
  // eslint-disable-next-line no-control-regex -- Reject control bytes before URL parsing.
  if (!href || /[\u0000-\u001f\u007f]/.test(href)) return undefined;

  try {
    const parsed = new URL(href, BASE_URL);
    if (!SAFE_PROTOCOLS.has(parsed.protocol.toLowerCase())) return undefined;
    return href;
  } catch {
    return undefined;
  }
}
