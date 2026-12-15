/** Reads an unsigned little-endian 16-bit integer; returns null when out of bounds. */
export function readUint16LE(bytes: Uint8Array, offset: number): number | null {
  if (!Number.isInteger(offset) || offset < 0 || offset + 2 > bytes.length) return null;
  return bytes[offset]! | (bytes[offset + 1]! << 8);
}

/** Reads an unsigned little-endian 32-bit integer; returns null when out of bounds. */
export function readUint32LE(bytes: Uint8Array, offset: number): number | null {
  if (!Number.isInteger(offset) || offset < 0 || offset + 4 > bytes.length) return null;
  return (bytes[offset]! | (bytes[offset + 1]! << 8) | (bytes[offset + 2]! << 16) | (bytes[offset + 3]! << 24)) >>> 0;
}

/** Concatenates byte arrays without mutating the input arrays. */
export function concatBytes(...parts: readonly Uint8Array[]): Uint8Array {
  const size = parts.reduce((sum, part) => sum + part.byteLength, 0);
  const result = new Uint8Array(size);
  let offset = 0;
  for (const part of parts) {
    result.set(part, offset);
    offset += part.byteLength;
  }
  return result;
}

/** Makes an exact ArrayBuffer copy, avoiding oversized or shared backing buffers. */
export function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return copy.buffer;
}
