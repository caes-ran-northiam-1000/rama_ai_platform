import type { Deck, Id } from '../../core/types';
import { sanitizeFilename } from '../blobs';
import {
  exportFilename,
  selectSlides,
  throwIfAborted,
  type ExportAdapter,
  type ExportContext,
} from './ExportAdapter';
import { canvasToBlob, createRasterizer, loadAssetsIntoCache } from './rasterize';
import { createZip } from './zip';

export interface PngExportOptions {
  /** Multiplier of the slide's logical size. Default 1 (1920x1080 for a 16:9 deck). */
  scale?: number;
}

export const pngExporter: ExportAdapter<PngExportOptions> = {
  id: 'png',
  label: 'Images (PNG)',
  extension: 'png',
  mime: 'image/png',
  description: 'One PNG for a single slide, or a .zip with one PNG per slide.',

  async export(ctx: ExportContext, options = {}) {
    const slides = selectSlides(ctx, false);
    if (slides.length === 0) throw new Error('There are no slides to export.');
    const release = await loadAssetsIntoCache(ctx);
    const rasterizer = await createRasterizer(ctx.deck);
    try {
      const files: { name: string; blob: Blob }[] = [];
      for (const [i, slide] of slides.entries()) {
        throwIfAborted(ctx.signal);
        ctx.onProgress?.(i, slides.length, `Slide ${i + 1}`);
        const canvas = await rasterizer.render(slide, options.scale ?? 1);
        const n = String(ctx.deck.slides.indexOf(slide) + 1).padStart(3, '0');
        files.push({ name: `${sanitizeFilename(ctx.deck.title)}-${n}.png`, blob: await canvasToBlob(canvas) });
      }
      ctx.onProgress?.(slides.length, slides.length);

      if (files.length === 1) {
        const only = files[0]!;
        return { blob: only.blob, filename: only.name, mime: 'image/png', warnings: [] };
      }
      const entries = await Promise.all(
        files.map(async (f) => ({ name: f.name, data: new Uint8Array(await f.blob.arrayBuffer()) })),
      );
      return {
        blob: createZip(entries),
        filename: exportFilename(ctx.deck, 'zip', '-slides'),
        mime: 'application/zip',
        warnings: [],
      };
    } finally {
      rasterizer.dispose();
      release();
    }
  },
};

/** Small JPEG data URL of the first slide, for deck-list previews. Pass to storage.setThumbnail. */
export async function createThumbnail(
  deck: Deck,
  getAssetBlob: (id: Id) => Promise<Blob | null>,
  width = 320,
): Promise<string | null> {
  const slide = deck.slides.find((s) => !s.hidden) ?? deck.slides[0];
  if (!slide) return null;
  const release = await loadAssetsIntoCache({ deck, getAssetBlob });
  const rasterizer = await createRasterizer(deck);
  try {
    const canvas = await rasterizer.render(slide, width / deck.size.w);
    return canvas.toDataURL('image/jpeg', 0.8);
  } finally {
    rasterizer.dispose();
    release();
  }
}
