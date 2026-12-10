/** Raster formats the exporters can embed. */
export type RasterType = 'png' | 'jpg' | 'gif'

export interface SniffedImage {
  type: RasterType
  width: number
  height: number
}

/** Reads type and pixel size from file headers. Returns null for anything unsupported. */
export function sniffImage(bytes: Uint8Array): SniffedImage | null {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  if (bytes.length >= 24 && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47) {
    return { type: 'png', width: view.getUint32(16), height: view.getUint32(20) }
  }
  if (bytes.length >= 10 && bytes[0] === 0x47 && bytes[1] === 0x49 && bytes[2] === 0x46) {
    return { type: 'gif', width: view.getUint16(6, true), height: view.getUint16(8, true) }
  }
  if (bytes.length >= 4 && bytes[0] === 0xff && bytes[1] === 0xd8) {
    return sniffJpeg(bytes, view)
  }
  return null
}

function sniffJpeg(bytes: Uint8Array, view: DataView): SniffedImage | null {
  let i = 2
  while (i + 9 < bytes.length) {
    if (bytes[i] !== 0xff) {
      i += 1
      continue
    }
    const marker = bytes[i + 1]
    if (marker === 0xff) {
      i += 1
      continue
    }
    const isStartOfFrame = marker >= 0xc0 && marker <= 0xcf && marker !== 0xc4 && marker !== 0xc8 && marker !== 0xcc
    if (isStartOfFrame) {
      return { type: 'jpg', height: view.getUint16(i + 5), width: view.getUint16(i + 7) }
    }
    i += 2 + view.getUint16(i + 2)
  }
  return null
}

export function base64ToBytes(base64: string): Uint8Array {
  const binary = atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
  return bytes
}

export function bytesToBase64(bytes: Uint8Array): string {
  let binary = ''
  const chunk = 0x8000
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk))
  }
  return btoa(binary)
}

export function decodeDataUrl(src: string): { mime: string; bytes: Uint8Array } | null {
  const match = /^data:([^;,]+)(;base64)?,([\s\S]*)$/.exec(src.trim())
  if (!match || !match[2]) return null
  return { mime: match[1].toLowerCase(), bytes: base64ToBytes(match[3]) }
}

export function dataUrlFor(type: RasterType, bytes: Uint8Array): string {
  const mime = type === 'jpg' ? 'image/jpeg' : `image/${type}`
  return `data:${mime};base64,${bytesToBase64(bytes)}`
}

/** Scales a box to fit inside maxWidth x maxHeight without enlarging past natural size. */
export function fitBox(width: number, height: number, maxWidth: number, maxHeight: number): { width: number; height: number } {
  const scale = Math.min(maxWidth / width, maxHeight / height, 1)
  return {
    width: Math.round(width * scale * 100) / 100,
    height: Math.round(height * scale * 100) / 100,
  }
}
