export const LIMITS = {
  maxEntries: 10_000,
  /** Largest single file that can be extracted, in real decompressed bytes. */
  maxEntryBytes: 100 * 1024 * 1024,
  /** Total decompressed size allowed for one extraction, in real bytes. */
  maxTotalBytes: 500 * 1024 * 1024,
  /** Declared uncompressed size above this multiple of the compressed size is treated as a zip bomb. */
  maxRatio: 200,
  /** The ratio check applies only above this size, so small highly repetitive files pass. */
  ratioCheckMinBytes: 1024 * 1024,
  /** Deepest folder nesting accepted. Real archives stay far below this. */
  maxPathDepth: 128,
} as const;

export type ArchiveLimits = { [K in keyof typeof LIMITS]: number };

export type SafetyVerdict = { ok: true; path: string } | { ok: false; reason: string };

/** Thrown when extraction would exceed a limit. Decompression stops at the first excess byte. */
export class ArchiveLimitError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ArchiveLimitError";
  }
}

/**
 * Normalizes an archive path and rejects anything unsafe to write.
 * Accepts "a/b.txt" and "a/b/"; rejects absolute paths, "..", drive letters, and NUL bytes.
 */
export function checkPath(raw: string): SafetyVerdict {
  if (raw.includes("\0")) return { ok: false, reason: "contains a NUL byte" };
  const unified = raw.replace(/\\/g, "/");
  if (unified.startsWith("/") || /^[a-zA-Z]:/.test(unified)) {
    return { ok: false, reason: "absolute path" };
  }
  const segments = unified.split("/").filter((s) => s !== "" && s !== ".");
  if (segments.includes("..")) return { ok: false, reason: "path escapes the archive" };
  if (segments.length === 0) return { ok: false, reason: "empty path" };
  if (segments.length > LIMITS.maxPathDepth) return { ok: false, reason: "path is nested too deeply" };
  return { ok: true, path: segments.join("/") };
}

/**
 * Rejects an entry whose declared sizes look like a bomb. Declared sizes come from
 * the archive's headers and can be wrong, so this is a fast pre-check only. The
 * streaming extractor enforces the same limits on real decompressed bytes.
 */
export function checkSizes(
  size: number,
  compressedSize: number,
  limits: ArchiveLimits = LIMITS,
): SafetyVerdict {
  if (size > limits.maxEntryBytes) return { ok: false, reason: "file is too large" };
  // A stored size of zero with content claimed is not something a real encoder produces
  if (compressedSize === 0 && size > 0) {
    return { ok: false, reason: "inconsistent compressed size" };
  }
  if (
    size > limits.ratioCheckMinBytes &&
    compressedSize > 0 &&
    size / compressedSize > limits.maxRatio
  ) {
    return { ok: false, reason: "suspicious compression ratio" };
  }
  return { ok: true, path: "" };
}
