/** Shown when a time value is missing or not finite. */
export const TIME_FALLBACK = "--:--:--";

/**
 * Formats seconds as h:mm:ss, always with hours, so timestamps line up and sort.
 * Negative values clamp to zero. NaN and Infinity return TIME_FALLBACK instead
 * of throwing, which `Date#toISOString` would do.
 */
export function formatTime(seconds: number): string {
  if (typeof seconds !== "number" || !Number.isFinite(seconds)) return TIME_FALLBACK;
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

/** Parses "h:mm:ss", "m:ss", or plain seconds. Returns null for anything else. */
export function parseTime(text: string): number | null {
  const trimmed = text.trim();
  if (/^\d+(\.\d+)?$/.test(trimmed)) return Number(trimmed);
  const parts = trimmed.split(":");
  if (parts.length < 2 || parts.length > 3) return null;
  if (!parts.every((part) => /^\d+(\.\d+)?$/.test(part))) return null;
  const [h, m, s] = parts.length === 3 ? parts.map(Number) : [0, ...parts.map(Number)];
  if (m! > 59 || s! > 59) return null;
  return h! * 3600 + m! * 60 + s!;
}
