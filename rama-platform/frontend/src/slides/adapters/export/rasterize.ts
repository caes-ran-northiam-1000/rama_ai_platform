import { createElement } from 'react';
import { flushSync } from 'react-dom';
import { createRoot, type Root } from 'react-dom/client';
import { toCanvas } from 'html-to-image';
import type { Deck, Id, Slide } from '../../core/types';
import { assetCache } from '../../editor/assetCache';
import { SlideStage } from '../../editor/Canvas/SlideStage';
import { ensureDeckFonts } from '../../themes/applyTheme';
import { throwIfAborted, type ExportContext } from './ExportAdapter';

const MAX_SIDE = 8192;
const frame = () => new Promise<void>((r) => requestAnimationFrame(() => r()));

/** Makes sure every asset blob has an object URL for the renderer. Release when done. */
export async function loadAssetsIntoCache(ctx: Pick<ExportContext, 'deck' | 'getAssetBlob' | 'signal'>): Promise<() => void> {
  const added = new Map<Id, string>();
  await Promise.all(
    Object.keys(ctx.deck.assets).map(async (id) => {
      if (assetCache.has(id)) return;
      const blob = await ctx.getAssetBlob(id);
      throwIfAborted(ctx.signal);
      if (!blob) return;
      const url = URL.createObjectURL(blob);
      assetCache.set(id, url);
      added.set(id, url);
    }),
  );
  return () => {
    for (const [id, url] of added) if (assetCache.get(id) === url) assetCache.delete(id);
  };
}

export interface Rasterizer {
  render(slide: Slide, scale?: number): Promise<HTMLCanvasElement>;
  dispose(): void;
}

const isSafari = (): boolean => /^((?!chrome|android).)*safari/i.test(navigator.userAgent);

/** Renders slides through the same SlideStage the editor uses, in an offscreen host. */
export async function createRasterizer(deck: Deck): Promise<Rasterizer> {
  await ensureDeckFonts(deck);
  const { w, h } = deck.size;

  const host = document.createElement('div');
  host.setAttribute('aria-hidden', 'true');
  Object.assign(host.style, {
    position: 'fixed',
    left: '-100000px',
    top: '0',
    width: `${w}px`,
    height: `${h}px`,
    pointerEvents: 'none',
  });
  document.body.appendChild(host);
  const root: Root = createRoot(host);
  let warmed = !isSafari();

  return {
    async render(slide, scale = 1) {
      flushSync(() => {
        root.render(createElement(SlideStage, { slide, theme: deck.theme, size: deck.size }));
      });
      const imgs = [...host.querySelectorAll('img')];
      await Promise.all(imgs.map((img) => img.decode().catch(() => undefined)));
      await frame();
      await frame();

      const pixelRatio = Math.max(0.1, Math.min(scale, MAX_SIDE / Math.max(w, h)));
      const node = host.firstElementChild as HTMLElement;
      const opts = { width: w, height: h, pixelRatio, style: { transform: 'none' } };
      if (!warmed) {
        // Safari drops images on the first foreignObject render.
        await toCanvas(node, opts).catch(() => undefined);
        warmed = true;
      }
      return toCanvas(node, opts);
    },
    dispose() {
      root.unmount();
      host.remove();
    },
  };
}

export const canvasToBlob = (canvas: HTMLCanvasElement, type = 'image/png', quality?: number): Promise<Blob> =>
  new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('Could not encode the image.'))), type, quality),
  );
