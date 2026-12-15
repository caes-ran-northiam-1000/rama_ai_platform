import type { PreviewSource } from "../../types/handler";
import { sourceBlob } from "../../utils/source";
import { utf8SafeEnd } from "../../utils/utf8";

/** Longest UTF-8 sequence is four bytes, so reading four extra bytes always completes the last character. */
const MAX_CHAR_BYTES = 4;

export interface TextResult {
  text: string;
  /** True when the file was larger than `maxBytes` and only the start was read. */
  truncated: boolean;
  size: number;
}

/**
 * Reads up to `maxBytes` of a source as UTF-8 text. A cut never splits a
 * multi-byte character, so the end of a truncated file never shows U+FFFD.
 */
export async function readSourceText(source: PreviewSource, maxBytes: number): Promise<TextResult> {
  const blob = sourceBlob(source);
  if (blob.size <= maxBytes) {
    return { text: await blob.text(), truncated: false, size: blob.size };
  }

  const window = new Uint8Array(await blob.slice(0, maxBytes + MAX_CHAR_BYTES).arrayBuffer());
  const end = utf8SafeEnd(window, maxBytes);
  const text = new TextDecoder("utf-8").decode(window.subarray(0, end));
  return { text, truncated: true, size: blob.size };
}
