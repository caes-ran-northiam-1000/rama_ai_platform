import type { PreviewSource } from "../../types/handler";
import { sourceBlob } from "../../utils/source";

export interface TextResult {
  text: string;
  /** True when the file was larger than `maxBytes` and only the start was read. */
  truncated: boolean;
  size: number;
}

/** Reads up to `maxBytes` of a source as UTF-8 text. */
export async function readSourceText(source: PreviewSource, maxBytes: number): Promise<TextResult> {
  const blob = sourceBlob(source);
  const truncated = blob.size > maxBytes;
  const slice = truncated ? blob.slice(0, maxBytes) : blob;
  return { text: await slice.text(), truncated, size: blob.size };
}
