export type OoxmlKind = "docx" | "xlsx" | "pptx" | "zip";

const decoder = new TextDecoder("utf-8");

/**
 * Looks for well-known OOXML part names in the ZIP's central directory.
 * Only file names are read, so this stays cheap on large archives.
 * Callers should pass the full buffer or a Blob slice covering the tail.
 */
export function classifyZipEntries(entryNames: readonly string[]): OoxmlKind {
  const has = (prefix: string) => entryNames.some((n) => n.startsWith(prefix));

  if (has("word/")) return "docx";
  if (has("xl/")) return "xlsx";
  if (has("ppt/")) return "pptx";
  return "zip";
}

/**
 * Extracts file names from the ZIP central directory.
 * `bytes` is a tail slice that starts at `baseOffset` within the whole file.
 * Returns an empty list for malformed input instead of throwing.
 */
export function readZipEntryNames(bytes: Uint8Array, baseOffset = 0): string[] {
  const names: string[] = [];
  const EOCD_SIG = 0x06054b50;
  const CD_SIG = 0x02014b50;

  const searchStart = Math.max(0, bytes.length - 65557);
  let eocd = -1;
  for (let i = bytes.length - 22; i >= searchStart; i--) {
    if (readU32(bytes, i) === EOCD_SIG) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) return names;

  const entryCount = readU16(bytes, eocd + 10);
  // The directory offset is absolute in the file; convert it to an index in the slice
  let cdOffset = readU32(bytes, eocd + 16) - baseOffset;
  if (cdOffset < 0) return names;

  for (let e = 0; e < entryCount; e++) {
    if (cdOffset + 46 > bytes.length || readU32(bytes, cdOffset) !== CD_SIG) break;
    const nameLen = readU16(bytes, cdOffset + 28);
    const extraLen = readU16(bytes, cdOffset + 30);
    const commentLen = readU16(bytes, cdOffset + 32);
    const nameStart = cdOffset + 46;
    if (nameStart + nameLen > bytes.length) break;
    names.push(decoder.decode(bytes.subarray(nameStart, nameStart + nameLen)));
    cdOffset = nameStart + nameLen + extraLen + commentLen;
  }
  return names;
}

function readU16(b: Uint8Array, i: number): number {
  return b[i]! | (b[i + 1]! << 8);
}

function readU32(b: Uint8Array, i: number): number {
  return (b[i]! | (b[i + 1]! << 8) | (b[i + 2]! << 16) | (b[i + 3]! << 24)) >>> 0;
}
