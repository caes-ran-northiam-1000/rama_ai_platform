export interface PageHit {
  /** 1-based page number. */
  page: number;
  /** Occurrences of the query on this page. */
  count: number;
}

/** Joins a page's text items into one string. Structural type, so it accepts pdf.js TextContent. */
export function extractPageText(content: { items: ReadonlyArray<unknown> }): string {
  return content.items
    // PDF.js interleaves marked-content records with actual text items.
    // They are structural markers, not blank text runs, so do not add spaces for them.
    .filter((item) => typeof item !== "object" || item === null || !("type" in item))
    .map((item) => {
      if (typeof item !== "object" || item === null || !("str" in item)) return "";
      return typeof item.str === "string" ? item.str : "";
    })
    .join(" ");
}

/** Case-insensitive search across per-page text. Returns only pages with at least one match. */
export function findHits(pageTexts: readonly string[], query: string): PageHit[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [];

  const hits: PageHit[] = [];
  for (let index = 0; index < pageTexts.length; index++) {
    const haystack = (pageTexts[index] ?? "").toLowerCase();
    let count = 0;
    let from = 0;
    for (;;) {
      const at = haystack.indexOf(needle, from);
      if (at < 0) break;
      count++;
      from = at + needle.length;
    }
    if (count > 0) hits.push({ page: index + 1, count });
  }
  return hits;
}
