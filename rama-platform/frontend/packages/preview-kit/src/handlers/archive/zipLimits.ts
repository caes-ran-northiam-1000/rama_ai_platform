import { Unzip, UnzipInflate, UnzipPassThrough, type UnzipFile } from "fflate";
import { ArchiveLimitError, checkPath, checkSizes, LIMITS, type ArchiveLimits } from "./safety";
import { isWanted } from "./selection";
import type { ArchiveEntry, ExtractedFile, ExtractResult, ListResult } from "./types";

/** Reads the ZIP directory without decompressing any entry. Sizes shown are declared, not verified. */
export function listZip(zip: Uint8Array, limits: ArchiveLimits = LIMITS): ListResult {
  const entries: ArchiveEntry[] = [];
  const rejected: string[] = [];
  let truncated = false;

  const unzip = new Unzip((file) => {
      // Directory listing only needs central/local header metadata. Terminate each
      // stream before it can inflate an entry, including unrequested ZIP bombs.
      try {
      if (entries.length + rejected.length >= limits.maxEntries) {
        truncated = true;
        return;
      }
      const path = checkPath(file.name);
      if (!path.ok) {
        rejected.push(`${file.name} (${path.reason})`);
        return;
      }
      const isDirectory = file.name.endsWith("/");
      if (!isDirectory) {
        const sizes = checkSizes(file.originalSize ?? 0, file.size ?? 0, limits);
        if (!sizes.ok) {
          rejected.push(`${path.path} (${sizes.reason})`);
          return;
        }
      }
      entries.push({
        path: path.path,
        isDirectory,
        size: file.originalSize ?? 0,
        compressedSize: file.size ?? 0,
        modified: !file.mtime || Number.isNaN(file.mtime.getTime()) ? null : file.mtime.toISOString(),
      });
      } finally {
        file.terminate();
      }
  });
  unzip.push(zip, true);

  return { entries, rejected, truncated };
}

/**
 * Extracts only the requested paths. Directories expand to every file under them.
 *
 * Decompression is streamed, and every byte is counted as it is produced. A file
 * that inflates past its limit is stopped at the first excess byte, so a ZIP whose
 * headers lie about its sizes can't exhaust memory. Entries that aren't requested
 * are terminated before any data is produced.
 */
export function extractZipSafely(
  zip: Uint8Array,
  requested: readonly string[],
  limits: ArchiveLimits = LIMITS,
): ExtractResult {
  const wanted = new Set(requested);
  const files: ExtractedFile[] = [];
  let totalBytes = 0;

  const unzip = new Unzip((file: UnzipFile) => {
    const path = checkPath(file.name);
    const isDirectory = file.name.endsWith("/");
    const selected = path.ok && !isDirectory && isWanted(path.path, wanted);
    if (!selected || !path.ok) {
      file.terminate();
      return;
    }
    // Declared sizes are only available for non-streamed archives; check them when present
    if (file.originalSize !== undefined && file.size !== undefined) {
      const verdict = checkSizes(file.originalSize, file.size, limits);
      if (!verdict.ok) {
        file.terminate();
        throw new ArchiveLimitError(`${path.path}: ${verdict.reason}`);
      }
    }

    const chunks: Uint8Array[] = [];
    let entryBytes = 0;
    file.ondata = (error, chunk, final) => {
      if (error) throw error;
      entryBytes += chunk.length;
      totalBytes += chunk.length;
      if (entryBytes > limits.maxEntryBytes) {
        file.terminate();
        throw new ArchiveLimitError(`${path.path} is larger than ${limits.maxEntryBytes} bytes when decompressed`);
      }
      if (totalBytes > limits.maxTotalBytes) {
        file.terminate();
        throw new ArchiveLimitError(`Extraction is larger than ${limits.maxTotalBytes} bytes when decompressed`);
      }
      chunks.push(chunk);
      if (final) files.push({ path: path.path, bytes: concatChunks(chunks, entryBytes) });
    };
    file.start();
  });
  unzip.register(UnzipPassThrough);
  unzip.register(UnzipInflate);

  unzip.push(zip, true);
  return { files };
}

function concatChunks(chunks: Uint8Array[], total: number): Uint8Array {
  if (chunks.length === 1) return chunks[0]!;
  const out = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.length;
  }
  return out;
}
