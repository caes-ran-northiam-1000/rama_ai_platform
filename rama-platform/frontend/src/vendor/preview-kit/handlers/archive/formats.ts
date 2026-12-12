export type ArchiveFormat = "zip" | "rar" | "7z";

const SIGNATURES: readonly { format: ArchiveFormat; bytes: readonly number[] }[] = [
  { format: "zip", bytes: [0x50, 0x4b, 0x03, 0x04] },
  { format: "rar", bytes: [0x52, 0x61, 0x72, 0x21, 0x1a, 0x07] },
  { format: "7z", bytes: [0x37, 0x7a, 0xbc, 0xaf, 0x27, 0x1c] },
];

export function detectArchiveFormat(buffer: ArrayBuffer, name: string): ArchiveFormat | null {
  const head = new Uint8Array(buffer, 0, Math.min(8, buffer.byteLength));
  for (const sig of SIGNATURES) {
    if (sig.bytes.every((b, i) => head[i] === b)) return sig.format;
  }
  const ext = name.split(".").pop()?.toLowerCase();
  if (ext === "zip" || ext === "rar" || ext === "7z") return ext;
  return null;
}
