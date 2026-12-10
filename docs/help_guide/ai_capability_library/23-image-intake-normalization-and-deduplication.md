# Image intake: validate, normalize, strip metadata and deduplicate

**Status:** Reference implementation supplied; explicitly unrun.

## Purpose
Browser-side intake validates bytes rather than trusting extensions, applies image orientation, downsizes large images, re-encodes to remove EXIF/GPS metadata, flattens transparency, and uses a perceptual hash to detect near-duplicates. SVG is rejected because it can carry script.

## Rama integration review
Use the existing asset upload pipeline and backend byte sniffer. The source explicitly notes that WebP must be added to the server-side magic-byte table before end-to-end WebP uploads work. Verify memory use, browser support, color/quality behavior, and animated GIF first-frame handling. Do not add a parallel asset store.

## Required proof
Test EXIF/GPS removal, orientation, malformed files, decompression/size limits, file count, duplicate thresholds, WebP upload, Safari fallback and cleanup of decoded image resources.

## Source
The full original implementation remains in builder_codes2.md, section 3 of its multimodal module group. Treat all paths and helper names as illustrative until matched to current source.

## Portability
This capability can help other AI systems when adapted to their own permission, privacy, persistence, evaluation and operational contracts. A proposal is not an implementation or authorization.

## Key implementation excerpt from the source

This is the core image normalization path from the supplied TypeScript example.

~~~ts
export async function prepareImage(file: File, o: IntakeOptions = {}): Promise<PreparedImage> {
  const target = o.target ?? 'photo', maxEdge = o.maxEdge ?? 2048
  if (file.size > MAX_IN) throw new IntakeFailure('too_large')
  const type = sniffImageType(new Uint8Array(await file.slice(0, 16).arrayBuffer()))
  if (!type) throw new IntakeFailure('unsupported')
  const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' })
  const scale = Math.min(1, maxEdge / Math.max(bmp.width, bmp.height))
  const w = Math.max(1, Math.round(bmp.width * scale))
  const h = Math.max(1, Math.round(bmp.height * scale))
  const canvas = makeCanvas(w, h)
  const ctx = canvas.getContext('2d') as Ctx
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, w, h)
  ctx.drawImage(bmp, 0, 0, w, h)
  let blob = target === 'document'
    ? await encode(canvas, 'image/png', 1)
    : await encode(canvas, 'image/webp', 0.86)
  if (target === 'photo' && blob.type !== 'image/webp') {
    blob = await encode(canvas, 'image/jpeg', 0.86)
  }
  const hash = await dHash(bmp)
  bmp.close()
  const ext = blob.type === 'image/png' ? 'png' : blob.type === 'image/webp' ? 'webp' : 'jpg'
  const stem = file.name.replace(/\\.[^.]+$/, '').replace(/[^\\w.-]+/g, '_').slice(0, 60) || 'image'
  return { blob, name: `${stem}.${ext}`, mime: blob.type,
    width: w, height: h, bytesIn: file.size, bytesOut: blob.size, hash, warnings }
}
~~~

The full source additionally defines the perceptual hash, sequential multi-file preparation, duplicate threshold and paste/drop/file-picker hooks. Preserve its input-size/count limits and add the backend WebP magic-byte check before enabling WebP uploads.
