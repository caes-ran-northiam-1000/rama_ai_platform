/** Formats a Date as YYYY-MM-DD using the local calendar day (not UTC). */
export function toLocalISODate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

/** Today's local calendar date as YYYY-MM-DD. */
export function todayLocalISO(now: Date = new Date()): string {
  return toLocalISODate(now);
}
