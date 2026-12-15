import { Archive, type ArchiveFileEntry, type ArchiveHandle } from "libarchive.js/main.js";
import libarchiveWorkerUrl from "libarchive.js/dist/worker-bundle.js?url";
import { checkPath, checkSizes, LIMITS } from "../safety";
import { isWanted } from "../selection";
import type { ArchiveEntry, ExtractedFile, ExtractResult, ListResult } from "../types";

let initialized = false;

function ensureInitialized(): void {
  if (initialized) return;
  Archive.init({ workerUrl: libarchiveWorkerUrl });
  initialized = true;
}

async function openArchive(buffer: ArrayBuffer): Promise<ArchiveHandle> {
  ensureInitialized();
  return Archive.open(new File([buffer], "archive"));
}

/**
 * libarchive.js returns each file with its parent directory in `entry.path`.
 * Normalize that into a single archive-relative path before applying safety checks.
 */
function entryPath(entry: ArchiveFileEntry): string {
  const directory = entry.path.replace(/\\/g, "/").replace(/^\/+|\/+$/g, "");
  const name = entry.file.name.replace(/\\/g, "/").replace(/^\/+/, "");
  return directory ? `${directory}/${name}` : name;
}

/** Lists RAR or 7Z entries from metadata without extracting their contents. */
export async function listWithLibarchive(buffer: ArrayBuffer): Promise<ListResult> {
  const archive = await openArchive(buffer);
  const files = await archive.getFilesArray();
  const entries: ArchiveEntry[] = [];
  const rejected: string[] = [];
  let truncated = false;

  for (const item of files) {
    if (entries.length + rejected.length >= LIMITS.maxEntries) {
      truncated = true;
      break;
    }

    const raw = entryPath(item);
    const safe = checkPath(raw);
    if (!safe.ok) {
      rejected.push(`${raw} (${safe.reason})`);
      continue;
    }

    // libarchive.js exposes the uncompressed size but not a consistent stored size.
    const sizes = checkSizes(item.file.size, 0);
    if (!sizes.ok) {
      rejected.push(`${safe.path} (${sizes.reason})`);
      continue;
    }

    entries.push({
      path: safe.path,
      isDirectory: false,
      size: item.file.size,
      compressedSize: 0,
      modified: null,
    });
  }

  return { entries, rejected, truncated };
}

/** Extracts selected RAR or 7Z entries one at a time, enforcing the total size cap. */
export async function extractWithLibarchive(
  buffer: ArrayBuffer,
  requested: readonly string[],
): Promise<ExtractResult> {
  const archive = await openArchive(buffer);
  const wanted = new Set(requested);
  const listed = await archive.getFilesArray();
  const files: ExtractedFile[] = [];
  let total = 0;

  for (const item of listed) {
    const safe = checkPath(entryPath(item));
    if (!safe.ok || !isWanted(safe.path, wanted)) continue;
    if (!checkSizes(item.file.size, 0).ok) continue;

    total += item.file.size;
    if (total > LIMITS.maxTotalBytes) break;

    // Extract sequentially: this avoids concurrent calls against the archive worker.
    const extracted = await item.file.extract();
    files.push({ path: safe.path, bytes: new Uint8Array(await extracted.arrayBuffer()) });
  }

  return { files };
}
