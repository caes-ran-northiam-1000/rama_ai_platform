import { SlidesJsPDF as jsPDF } from '../../../lib/export/slides-runtime';
import { exportFilename, selectSlides, throwIfAborted, type ExportAdapter, type ExportContext } from './ExportAdapter';
import { createRasterizer, loadAssetsIntoCache } from './rasterize';

export interface PdfExportOptions {
  /** Render resolution multiplier. Default 1.5. */
  scale?: number;
  /** JPEG is much smaller; PNG is lossless. Default 'jpeg'. */
  format?: 'jpeg' | 'png';
  quality?: number;
}

/**
 * One page per slide, sized exactly like the slide (1px = 1/96in). Pages are images, so
 * text isn't selectable. For a text-based PDF use the browser's print dialog instead.
 */
export const pdfExporter: ExportAdapter<PdfExportOptions> = {
  id: 'pdf',
  label: 'PDF',
  extension: 'pdf',
  mime: 'application/pdf',
  description: 'One page per slide (image-based).',

  async export(ctx: ExportContext, options = {}) {
    const slides = selectSlides(ctx, false);
    if (slides.length === 0) throw new Error('There are no slides to export.');
    const { w, h } = ctx.deck.size;
    const format = options.format ?? 'jpeg';
    const orientation = w >= h ? 'landscape' : 'portrait';

    const pdf = new jsPDF({ orientation, unit: 'px', format: [w, h], hotfixes: ['px_scaling'], compress: true });
    pdf.setProperties({
      title: ctx.deck.title,
      author: ctx.deck.meta.author,
      subject: ctx.deck.meta.description,
      keywords: ctx.deck.meta.tags.join(', '),
      creator: 'Slides',
    });

    const release = await loadAssetsIntoCache(ctx);
    const rasterizer = await createRasterizer(ctx.deck);
    try {
      for (const [i, slide] of slides.entries()) {
        throwIfAborted(ctx.signal);
        ctx.onProgress?.(i, slides.length, `Slide ${i + 1}`);
        const canvas = await rasterizer.render(slide, options.scale ?? 1.5);
        const data = format === 'png' ? canvas.toDataURL('image/png') : canvas.toDataURL('image/jpeg', options.quality ?? 0.92);
        if (i > 0) pdf.addPage([w, h], orientation);
        pdf.addImage(data, format === 'png' ? 'PNG' : 'JPEG', 0, 0, w, h, undefined, 'FAST');
      }
      ctx.onProgress?.(slides.length, slides.length);
      return {
        blob: pdf.output('blob'),
        filename: exportFilename(ctx.deck, 'pdf'),
        mime: 'application/pdf',
        warnings: ['PDF pages are images, so text can’t be selected or searched.'],
      };
    } finally {
      rasterizer.dispose();
      release();
    }
  },
};
