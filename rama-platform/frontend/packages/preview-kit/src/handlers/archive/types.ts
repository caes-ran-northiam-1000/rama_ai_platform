import type { ArchiveFormat } from "./formats";

export interface ArchiveEntry {
  /** Normalized path using "/" separators, with no leading slash. */
  path: string;
  isDirectory: boolean;
  /** Uncompressed size in bytes, as declared by the archive. */
  size: number;
  /** Stored size. Zero for formats that don't report it. */
  compressedSize: number;
  modified: string | null;
}

export interface ListRequest {
  type: "list";
  format: ArchiveFormat;
  buffer: ArrayBuffer;
}

export interface ListResult {
  entries: ArchiveEntry[];
  /** Entries skipped for failing a safety check. Shown to the reader. */
  rejected: string[];
  truncated: boolean;
}

export interface ExtractRequest {
  type: "extract";
  format: ArchiveFormat;
  buffer: ArrayBuffer;
  /** Paths to extract. Directories expand to all their files. */
  paths: string[];
}

export interface ExtractedFile {
  path: string;
  bytes: Uint8Array;
}

export interface ExtractResult {
  files: ExtractedFile[];
}

export type ArchiveRequest = ListRequest | ExtractRequest;
export type ArchiveResult = ListResult | ExtractResult;
