import { SlidesPptxGenJS as PptxGenJS } from '../../../lib/export/slides-runtime';
import { fitRect } from '../../core/geometry';
import { bakeTheme } from '../../themes/applyTheme';
import type {
  Fill,
  ImageElement,
  Paragraph,
  ShapeElement,
  Shadow,
  Slide,
  SlideElement,
  Stroke,
  TextBody,
  TextElement,
} from '../../core/types';
import { filtersCss } from '../../elements/shared/style';
import { exportFilename, selectSlides, throwIfAborted, type ExportAdapter, type ExportContext } from './ExportAdapter';

type Opts = Record<string, unknown>;

const PX_IN = 1 / 96;
const inch = (px: number): number => Math.round(px * PX_IN * 1000) / 1000;
const pt = (px: number): number => Math.round(px * 0.75 * 100) / 100;

/* ───────────── colors ───────────── */

let colorCtx: CanvasRenderingContext2D | null = null;

/** Any CSS color -> { hex: "RRGGBB", alpha } */
function parseColor(color: string): { hex: string; alpha: number } {
  colorCtx ??= document.createElement('canvas').getContext('2d');
  if (!colorCtx) return { hex: '000000', alpha: 1 };
  colorCtx.fillStyle = '#000000';
  colorCtx.fillStyle = color;
  const v = colorCtx.fillStyle as string;
  if (v.startsWith('#')) return { hex: v.slice(1, 7).toUpperCase(), alpha: 1 };
  const m = /rgba?\(([^)]+)\)/.exec(v);
  if (!m) return { hex: '000000', alpha: 1 };
  const [r = 0, g = 0, b = 0, a = 1] = m[1]!.split(',').map((s) => Number(s.trim()));
  const hex = [r, g, b].map((n) => Math.round(n).toString(16).padStart(2, '0')).join('').toUpperCase();
  return { hex, alpha: a };
}

const primaryFont = (stack: string): string =>
  (stack.split(',')[0] ?? 'Arial').trim().replace(/^['"]|['"]$/g, '') || 'Arial';

/* ───────────── fills, lines, shadows ───────────── */

function fillOpts(fill: Fill, opacity: number, warnings: Set<string>): Opts | undefined {
  if (fill.type === 'none') return { type: 'none' };
  if (fill.type === 'solid') {
    const c = parseColor(fill.color);
    return { color: c.hex, transparency: Math.round((1 - c.alpha * opacity) * 100) };
  }
  if (fill.type === 'gradient') {
    warnings.add('Gradient fills on shapes are exported as a single color.');
    const mid = fill.stops[Math.floor(fill.stops.length / 2)] ?? fill.stops[0];
    if (!mid) return { type: 'none' };
    const c = parseColor(mid.color);
    return { color: c.hex, transparency: Math.round((1 - c.alpha * opacity) * 100) };
  }
  warnings.add('Image fills on shapes and text boxes are not exported.');
  return { type: 'none' };
}

function lineOpts(stroke: Stroke | null | undefined, opacity: number): Opts {
  if (!stroke || stroke.width <= 0) return { type: 'none' };
  const c = parseColor(stroke.color);
  return {
    color: c.hex,
    width: pt(stroke.width),
    transparency: Math.round((1 - c.alpha * opacity) * 100),
    dashType: stroke.style === 'dashed' ? 'dash' : stroke.style === 'dotted' ? 'sysDot' : 'solid',
  };
}

function shadowOpts(s: Shadow | undefined): Opts | undefined {
  if (!s) return undefined;
  const c = parseColor(s.color);
  const angle = (Math.atan2(s.y, s.x) * 180) / Math.PI;
  return {
    type: 'outer',
    color: c.hex,
    opacity: c.alpha,
    blur: pt(s.blur),
    offset: pt(Math.hypot(s.x, s.y)),
    angle: Math.round((angle + 360) % 360),
  };
}

/* ───────────── text ───────────── */

function toRuns(body: TextBody): Opts[] {
  const out: Opts[] = [];
  const s = body.style;
  body.paragraphs.forEach((p: Paragraph, pi) => {
    const last = pi === body.paragraphs.length - 1;
    const runs = p.runs.length ? p.runs : [{ text: '' }];
    runs.forEach((r, ri) => {
      const options: Opts = {
        bold: r.bold ?? (r.fontWeight ?? s.fontWeight) >= 600,
        italic: !!r.italic,
        color: parseColor(r.color ?? s.color).hex,
        fontFace: primaryFont(r.fontFamily ?? s.fontFamily),
        fontSize: Math.round(pt(r.fontSize ?? s.fontSize) * 10) / 10,
        charSpacing: pt(r.letterSpacing ?? s.letterSpacing),
      };
      if (r.underline) options.underline = { style: 'sng' };
      if (r.strike) options.strike = 'sngStrike';
      if (r.superscript) options.superscript = true;
      if (r.subscript) options.subscript = true;
      if (r.highlight) options.highlight = parseColor(r.highlight).hex;
      if (r.link) options.hyperlink = { url: r.link };

      if (ri === 0) {
        options.align = p.align ?? s.align;
        if (p.list === 'bullet') options.bullet = { indent: 24 };
        if (p.list === 'number') options.bullet = { type: 'number', indent: 24 };
        if (p.list && p.list !== 'none') options.indentLevel = Math.min(8, (p.level ?? 0) + 1);
        if (p.spaceBefore) options.paraSpaceBefore = pt(p.spaceBefore);
        if (p.spaceAfter) options.paraSpaceAfter = pt(p.spaceAfter);
      }
      if (ri === runs.length - 1 && !last) options.breakLine = true;
      out.push({ text: r.text, options });
    });
  });
  return out;
}

function textBoxOpts(el: TextElement | ShapeElement, body: TextBody, warnings: Set<string>): Opts {
  const line = body.style.lineHeight / 1.2;
  return {
    x: inch(el.x),
    y: inch(el.y),
    w: inch(el.w),
    h: inch(el.h),
    rotate: el.rotation,
    flipH: !!el.flipX,
    flipV: !!el.flipY,
    margin: pt(body.padding),
    valign: body.style.verticalAlign,
    lineSpacingMultiple: Math.max(0.5, Math.min(3, Math.round(line * 100) / 100)),
    fit: body.autoFit === 'shrink' ? 'shrink' : 'none',
    wrap: true,
    fill: fillOpts(el.fill, el.opacity, warnings),
    line: lineOpts(el.stroke, el.opacity),
    shadow: shadowOpts(el.shadow),
  };
}

/* ───────────── shapes ───────────── */

const STAR_POINTS = [4, 5, 6, 7, 8, 10, 12, 16, 24, 32];

function shapeType(pptx: PptxGenJS, el: ShapeElement): string {
  const types = pptx.ShapeType as unknown as Record<string, string>;
  const star = STAR_POINTS.reduce((a, b) => (Math.abs(b - (el.sides ?? 5)) < Math.abs(a - (el.sides ?? 5)) ? b : a));
  const name: Record<ShapeElement['kind'], string> = {
    rect: 'rect',
    'round-rect': 'roundRect',
    ellipse: 'ellipse',
    triangle: 'triangle',
    'right-triangle': 'rtTriangle',
    diamond: 'diamond',
    pentagon: 'pentagon',
    hexagon: 'hexagon',
    star: `star${star}`,
    'arrow-right': 'rightArrow',
    chevron: 'chevron',
    callout: 'wedgeRectCallout',
    heart: 'heart',
    cross: 'plus',
  };
  return types[name[el.kind]] ?? types.rect!;
}

/* ───────────── images ───────────── */

async function loadBitmap(blob: Blob): Promise<ImageBitmap | HTMLImageElement> {
  try {
    return await createImageBitmap(blob);
  } catch {
    const url = URL.createObjectURL(blob);
    try {
      const img = new Image();
      img.src = url;
      await img.decode();
      return img;
    } finally {
      URL.revokeObjectURL(url);
    }
  }
}

const natural = (src: ImageBitmap | HTMLImageElement) =>
  'naturalWidth' in src ? { w: src.naturalWidth, h: src.naturalHeight } : { w: src.width, h: src.height };

/** Applies fit, crop, filters, rounded corners and outline so PowerPoint shows the same picture. */
async function renderImage(el: ImageElement, blob: Blob): Promise<string> {
  const src = await loadBitmap(blob);
  const nat = natural(src);
  const k = Math.min(2, 2048 / Math.max(el.w, el.h, 1));
  const W = Math.max(1, Math.round(el.w * k));
  const H = Math.max(1, Math.round(el.h * k));
  const canvas = document.createElement('canvas');
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext('2d')!;
  const radius = Math.min(el.cornerRadius * k, Math.min(W, H) / 2);

  ctx.save();
  if (radius > 0 && 'roundRect' in ctx) {
    ctx.beginPath();
    ctx.roundRect(0, 0, W, H, radius);
    ctx.clip();
  }
  const filter = filtersCss(el.filters);
  if (filter) ctx.filter = filter;

  if (el.crop) {
    ctx.drawImage(src, el.crop.x * nat.w, el.crop.y * nat.h, el.crop.w * nat.w, el.crop.h * nat.h, 0, 0, W, H);
  } else if (el.fit === 'stretch') {
    ctx.drawImage(src, 0, 0, W, H);
  } else {
    const r = fitRect(nat, { x: 0, y: 0, w: W, h: H }, el.fit);
    ctx.drawImage(src, r.x, r.y, r.w, r.h);
  }
  ctx.restore();

  if (el.stroke && el.stroke.width > 0) {
    const sw = el.stroke.width * k;
    ctx.strokeStyle = el.stroke.color;
    ctx.lineWidth = sw;
    ctx.beginPath();
    ctx.roundRect(sw / 2, sw / 2, W - sw, H - sw, Math.max(0, radius - sw / 2));
    ctx.stroke();
  }
  if ('close' in src) src.close();

  const opaque = radius === 0 && !el.stroke && /jpe?g/i.test(blob.type);
  return opaque ? canvas.toDataURL('image/jpeg', 0.92) : canvas.toDataURL('image/png');
}

/** Slide background gradients and images, rendered at slide size. */
async function renderBackground(
  fill: Fill,
  size: { w: number; h: number },
  getAssetBlob: ExportContext['getAssetBlob'],
): Promise<string | null> {
  const k = Math.min(1, 1920 / Math.max(size.w, size.h));
  const W = Math.round(size.w * k);
  const H = Math.round(size.h * k);
  const canvas = document.createElement('canvas');
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext('2d')!;

  if (fill.type === 'gradient') {
    let g: CanvasGradient;
    if (fill.kind === 'radial') {
      g = ctx.createRadialGradient(W / 2, H / 2, 0, W / 2, H / 2, Math.max(W, H) / 2);
    } else {
      const a = (fill.angle * Math.PI) / 180;
      const dx = Math.sin(a);
      const dy = -Math.cos(a);
      const half = (Math.abs(W * dx) + Math.abs(H * dy)) / 2;
      g = ctx.createLinearGradient(W / 2 - dx * half, H / 2 - dy * half, W / 2 + dx * half, H / 2 + dy * half);
    }
    for (const s of fill.stops) g.addColorStop(Math.min(1, Math.max(0, s.offset)), s.color);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);
    return canvas.toDataURL('image/jpeg', 0.92);
  }
  if (fill.type === 'image') {
    const blob = await getAssetBlob(fill.assetId);
    if (!blob) return null;
    const src = await loadBitmap(blob);
    const nat = natural(src);
    if (fill.fit === 'stretch') ctx.drawImage(src, 0, 0, W, H);
    else if (fill.fit === 'tile') {
      const pattern = ctx.createPattern(src, 'repeat');
      if (pattern) {
        ctx.fillStyle = pattern;
        ctx.fillRect(0, 0, W, H);
      }
    } else {
      const r = fitRect(nat, { x: 0, y: 0, w: W, h: H }, fill.fit);
      ctx.drawImage(src, r.x, r.y, r.w, r.h);
    }
    if ('close' in src) src.close();
    return canvas.toDataURL('image/jpeg', 0.9);
  }
  return null;
}

/* ───────────── lines ───────────── */

const ARROWS: Record<string, string> = { none: 'none', arrow: 'arrow', triangle: 'triangle', circle: 'oval', diamond: 'diamond' };

/* ───────────── exporter ───────────── */

export interface PptxExportOptions {
  /** Include slides hidden from the slideshow (marked hidden in PowerPoint). Default true. */
  includeHidden?: boolean;
}

export const pptxExporter: ExportAdapter<PptxExportOptions> = {
  id: 'pptx',
  label: 'PowerPoint (.pptx)',
  extension: 'pptx',
  mime: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  description: 'Editable slides with native text, shapes and pictures.',

  async export(ctx: ExportContext, options = {}) {
    // Theme tokens like "@accent1" don't exist in PowerPoint: resolve them first.
    const deck = bakeTheme(ctx.deck);
    const baked: ExportContext = { ...ctx, deck, includeHidden: options.includeHidden ?? ctx.includeHidden ?? true };
    const slides = selectSlides(baked, true);
    if (slides.length === 0) throw new Error('There are no slides to export.');

    const warnings = new Set<string>();
    const pptx = new PptxGenJS();
    pptx.defineLayout({ name: 'DECK', width: inch(deck.size.w), height: inch(deck.size.h) });
    pptx.layout = 'DECK';
    pptx.title = deck.title;
    pptx.author = deck.meta.author;
    pptx.subject = deck.meta.description;

    for (const [i, source] of slides.entries()) {
      throwIfAborted(ctx.signal);
      ctx.onProgress?.(i, slides.length, `Slide ${i + 1}`);
      await addSlide(pptx, source, baked, warnings);
    }
    ctx.onProgress?.(slides.length, slides.length);

    if (deck.slides.some((s) => s.elements.some((e) => e.animation))) warnings.add('Element animations are not exported.');
    if (deck.slides.some((s) => s.transition.type !== 'none')) warnings.add('Slide transitions are not exported.');

    const blob = (await pptx.write({ outputType: 'blob' })) as Blob;
    return {
      blob,
      filename: exportFilename(ctx.deck, 'pptx'),
      mime: pptxExporter.mime,
      warnings: [...warnings],
    };
  },
};

async function addSlide(pptx: PptxGenJS, source: Slide, ctx: ExportContext, warnings: Set<string>): Promise<void> {
  const { deck } = ctx;
  const slide = pptx.addSlide();
  if (source.hidden) (slide as unknown as { hidden: boolean }).hidden = true;
  if (source.notes) slide.addNotes(source.notes);

  const bg = source.background;
  if (bg.type === 'solid') slide.background = { color: parseColor(bg.color).hex };
  else if (bg.type !== 'none') {
    const data = await renderBackground(bg, deck.size, ctx.getAssetBlob);
    if (data) slide.background = { data } as never;
  }

  for (const el of source.elements) {
    if (el.hidden) continue;
    throwIfAborted(ctx.signal);
    await addElement(pptx, slide, el, ctx, warnings);
  }
}

async function addElement(
  pptx: PptxGenJS,
  slide: ReturnType<PptxGenJS['addSlide']>,
  el: SlideElement,
  ctx: ExportContext,
  warnings: Set<string>,
): Promise<void> {
  const common = {
    x: inch(el.x),
    y: inch(el.y),
    w: inch(el.w),
    h: inch(el.h),
    rotate: el.rotation,
    flipH: !!el.flipX,
    flipV: !!el.flipY,
  };

  switch (el.type) {
    case 'text': {
      const opts = textBoxOpts(el, el.body, warnings);
      if (el.cornerRadius > 0) {
        opts.shape = (pptx.ShapeType as unknown as Record<string, string>).roundRect;
        opts.rectRadius = inch(el.cornerRadius);
      }
      slide.addText(toRuns(el.body) as never, opts as never);
      return;
    }

    case 'shape': {
      const type = shapeType(pptx, el);
      if (el.body) {
        const opts = textBoxOpts(el, el.body, warnings);
        opts.shape = type;
        if (el.kind === 'round-rect') opts.rectRadius = inch(el.cornerRadius || Math.min(el.w, el.h) * 0.12);
        slide.addText(toRuns(el.body) as never, opts as never);
      } else {
        const opts: Opts = {
          ...common,
          fill: fillOpts(el.fill, el.opacity, warnings),
          line: lineOpts(el.stroke, el.opacity),
          shadow: shadowOpts(el.shadow),
        };
        if (el.kind === 'round-rect') opts.rectRadius = inch(el.cornerRadius || Math.min(el.w, el.h) * 0.12);
        slide.addShape(type as never, opts as never);
      }
      return;
    }

    case 'image': {
      const blob = await ctx.getAssetBlob(el.assetId);
      if (!blob) {
        warnings.add('Some images were missing and were skipped.');
        return;
      }
      const data = await renderImage(el, blob);
      const opts: Opts = {
        ...common,
        data,
        transparency: Math.round((1 - el.opacity) * 100),
        altText: el.altText,
      };
      if (el.link) opts.hyperlink = { url: el.link };
      slide.addImage(opts as never);
      return;
    }

    case 'line': {
      slide.addShape((pptx.ShapeType as unknown as Record<string, string>).line as never, {
        ...common,
        line: {
          ...lineOpts(el.stroke, el.opacity),
          beginArrowType: ARROWS[el.startArrow],
          endArrowType: ARROWS[el.endArrow],
        },
        shadow: shadowOpts(el.shadow),
      } as never);
      return;
    }
  }
}
