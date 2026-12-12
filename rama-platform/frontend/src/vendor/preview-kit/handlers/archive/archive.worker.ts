import { unzipSync } from "fflate";
import { defineWorker } from "../../workers/shared";
import { checkPath, checkSizes, LIMITS } from "./safety";
import { isWanted } from "./selection";
import type {
  ArchiveEntry,
  ArchiveRequest,
  ArchiveResult,
  ExtractedFile,
  ExtractResult,
  ListResult,
} from "./types";

defineWorker<ArchiveRequest, ArchiveResult>(async (request) => {
  if (request.format === "zip") {
    const zip = new Uint8Array(request.buffer);
    return request.type === "list" ? listZip(zip) : extractZip(zip, request.paths);
  }

  // RAR and 7Z: the WebAssembly reader is fetched only when one of these is opened
  const reader = await import("./wasm/libarchive");
  return request.type === "list"
    ? reader.listWithLibarchive(request.buffer)
    : reader.extractWithLibarchive(request.buffer, request.paths);
});

/** Reads the ZIP directory from metadata without decompressing any entry. */
function listZip(zip: Uint8Array): ListResult {
  const entries: ArchiveEntry[] = [];
  const rejected: string[] = [];
  let truncated = false;

  unzipSync(zip, {
    filter: (file) => {
      if (entries.length + rejected.length >= LIMITS.maxEntries) {
        truncated = true;
        return false;
      }
      const path = checkPath(file.name);
      if (!path.ok) {
        rejected.push(`${file.name} (${path.reason})`);
        return false;
      }
      const isDirectory = file.name.endsWith("/");
      if (!isDirectory) {
        const sizes = checkSizes(file.originalSize, file.size);
        if (!sizes.ok) {
          rejected.push(`${path.path} (${sizes.reason})`);
          return false;
        }
      }
      entries.push({
        path: path.path,
        isDirectory,
        size: file.originalSize,
        compressedSize: file.size,
        modified: null,
      });
      return false;
    },
  });

  return { entries, rejected, truncated };
}

/** Decompresses only the requested ZIP paths. Directories expand to every file under them. */
function extractZip(zip: Uint8Array, requested: readonly string[]): ExtractResult {
  const wanted = new Set(requested);
  let total = 0;

  const extracted = unzipSync(zip, {
    filter: (file) => {
      const path = checkPath(file.name);
      if (!path.ok || file.name.endsWith("/")) return false;
      if (!isWanted(path.path, wanted)) return false;
      if (!checkSizes(file.originalSize, file.size).ok) return false;

      total += file.originalSize;
      return total <= LIMITS.maxTotalBytes;
    },
  });

  const files: ExtractedFile[] = [];
  for (const [name, bytes] of Object.entries(extracted)) {
    const path = checkPath(name);
    if (path.ok) files.push({ path: path.path, bytes });
  }
  return { files };
}
