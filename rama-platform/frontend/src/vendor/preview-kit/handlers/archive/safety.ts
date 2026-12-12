export const LIMITS = {
  maxEntries: 10_000,
  /** Largest single file that can be extracted. */
  maxEntryBytes: 100 * 1024 * 1024,
  /** Total uncompressed size allowed for one extraction. */
  maxTotalBytes: 500 * 1024 * 1024,
  /** Uncompressed size above this multiple of the compressed size is treated as a zip bomb. */
  maxRatio: 200,
};

export type SafetyVerdict = { ok: true; path: string } | { ok: false; reason: string };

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
  return { ok: true, path: segments.join("/") };
}

/** Rejects an entry whose declared sizes look like a bomb. */
export function checkSizes(size: number, compressedSize: number): SafetyVerdict {
  if (size > LIMITS.maxEntryBytes) return { ok: false, reason: "file is too large" };
  if (compressedSize > 0 && size / compressedSize > LIMITS.maxRatio) {
    return { ok: false, reason: "suspicious compression ratio" };
  }
  return { ok: true, path: "" };
}
