import type { PreviewSource } from "../types/handler";

export function sourceName(source: PreviewSource): string {
  return source.kind === "file" ? source.file.name : source.name;
}

/** Byte size when known. URL sources return null until they are fetched. */
export function sourceSize(source: PreviewSource): number | null {
  if (source.kind === "file") return source.file.size;
  if (source.kind === "blob") return source.blob.size;
  return null;
}

/** The Blob behind a resolved source. URL sources must be fetched first. */
export function sourceBlob(source: PreviewSource): Blob {
  if (source.kind === "url") {
    throw new Error("URL sources must be resolved before they can be read");
  }
  return source.kind === "file" ? source.file : source.blob;
}
