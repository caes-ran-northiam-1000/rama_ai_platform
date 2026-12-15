export interface Signature {
  /** Bytes that must appear at `offset`. */
  bytes: readonly number[];
  offset: number;
  /** Format id this signature points to. Matches a handler id or a sub-type. */
  format: string;
}

const ascii = (s: string): number[] => Array.from(s, (c) => c.charCodeAt(0));

export const SIGNATURES: readonly Signature[] = [
  { bytes: ascii("%PDF-"), offset: 0, format: "pdf" },
  { bytes: [0x89, ...ascii("PNG"), 0x0d, 0x0a, 0x1a, 0x0a], offset: 0, format: "png" },
  { bytes: [0xff, 0xd8, 0xff], offset: 0, format: "jpeg" },
  { bytes: ascii("GIF87a"), offset: 0, format: "gif" },
  { bytes: ascii("GIF89a"), offset: 0, format: "gif" },
  { bytes: ascii("RIFF"), offset: 0, format: "riff" }, // WAV or WebP, disambiguated below
  { bytes: ascii("WEBP"), offset: 8, format: "webp" },
  { bytes: ascii("WAVE"), offset: 8, format: "wav" },
  { bytes: ascii("ID3"), offset: 0, format: "mp3" },
  { bytes: [0xff, 0xfb], offset: 0, format: "mp3" }, // MPEG frame sync, no ID3 tag
  { bytes: ascii("OggS"), offset: 0, format: "ogg" },
  { bytes: ascii("fLaC"), offset: 0, format: "flac" },
  { bytes: ascii("ftyp"), offset: 4, format: "mp4" }, // MP4, M4A, MOV, and AAC variants
  { bytes: [0x1a, 0x45, 0xdf, 0xa3], offset: 0, format: "matroska" }, // MKV and WebM
  { bytes: ascii("RIFF"), offset: 0, format: "avi-candidate" },
  { bytes: [0x50, 0x4b, 0x03, 0x04], offset: 0, format: "zip" }, // ZIP and OOXML
  { bytes: [0x50, 0x4b, 0x05, 0x06], offset: 0, format: "zip" }, // empty ZIP
  { bytes: [0x52, 0x61, 0x72, 0x21, 0x1a, 0x07], offset: 0, format: "rar" },
  { bytes: [0x37, 0x7a, 0xbc, 0xaf, 0x27, 0x1c], offset: 0, format: "7z" },
  { bytes: [0x42, 0x4d], offset: 0, format: "bmp" },
  { bytes: [0x00, 0x00, 0x01, 0x00], offset: 0, format: "ico" },
  { bytes: ascii("glTF"), offset: 0, format: "glb" },
  { bytes: [0x7b], offset: 0, format: "json-candidate" }, // "{"
  { bytes: [0x5b], offset: 0, format: "json-candidate" }, // "["
  { bytes: ascii("{\\rtf"), offset: 0, format: "rtf" },
];

/** Bytes needed to evaluate every signature above. */
export const MAX_SIGNATURE_BYTES = 16;

/** True if `head` starts with `bytes` at `offset`. */
export function matchesAt(head: Uint8Array, bytes: readonly number[], offset: number): boolean {
  if (head.length < offset + bytes.length) return false;
  for (let i = 0; i < bytes.length; i++) {
    if (head[offset + i] !== bytes[i]) return false;
  }
  return true;
}
