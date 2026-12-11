import { clamp } from '../../core/geometry';
import { getAssetUsage, getUnusedAssetIds } from '../../core/selectors';
import type {
  AssetMeta,
  DeckMeta,
  DeckSettings,
  Id,
  SlideElement,
  Size,
  TextBody,
} from '../../core/types';
import { round2, type ActionContext, type Mutation } from './types';

export function setTitle(_ctx: ActionContext, title: string): Mutation {
  const next = title.slice(0, 500);
  return {
    label: 'Rename presentation',
    mergeKey: 'deck-title',
    mergeWindowMs: 2000,
    recipe(d) {
      d.title = next;
    },
  };
}

export function updateSettings(_ctx: ActionContext, patch: Partial<DeckSettings>): Mutation {
  return {
    label: 'Presentation settings',
    mergeKey: 'deck-settings',
    mergeWindowMs: 800,
    recipe(d) {
      for (const [k, v] of Object.entries(patch)) {
        if (v !== undefined) (d.settings as Record<string, unknown>)[k] = v;
      }
    },
  };
}

export function updateMeta(_ctx: ActionContext, patch: Partial<DeckMeta>): Mutation {
  return {
    label: 'Edit details',
    mergeKey: 'deck-meta',
    mergeWindowMs: 2000,
    recipe(d) {
      for (const [k, v] of Object.entries(patch)) {
        if (v !== undefined) (d.meta as Record<string, unknown>)[k] = v;
      }
    },
  };
}

/* ───────────── slide size ───────────── */

function scaleBody(body: TextBody, k: number): void {
  body.style.fontSize = round2(body.style.fontSize * k);
  body.style.letterSpacing = round2(body.style.letterSpacing * k);
  body.padding = round2(body.padding * k);
  for (const p of body.paragraphs) {
    if (p.spaceBefore !== undefined) p.spaceBefore = round2(p.spaceBefore * k);
    if (p.spaceAfter !== undefined) p.spaceAfter = round2(p.spaceAfter * k);
    for (const run of p.runs) {
      if (run.fontSize !== undefined) run.fontSize = round2(run.fontSize * k);
      if (run.letterSpacing !== undefined) run.letterSpacing = round2(run.letterSpacing * k);
    }
  }
}

function scaleElement(el: SlideElement, k: number, ox: number, oy: number): void {
  el.x = round2(el.x * k + ox);
  el.y = round2(el.y * k + oy);
  el.w = round2(el.w * k);
  el.h = round2(el.h * k);
  if ('cornerRadius' in el) el.cornerRadius = round2(el.cornerRadius * k);
  if (el.stroke) el.stroke.width = round2(el.stroke.width * k);
  if (el.shadow) {
    el.shadow.x = round2(el.shadow.x * k);
    el.shadow.y = round2(el.shadow.y * k);
    el.shadow.blur = round2(el.shadow.blur * k);
    if (el.shadow.spread !== undefined) el.shadow.spread = round2(el.shadow.spread * k);
  }
  if ((el.type === 'text' || el.type === 'shape') && el.body) scaleBody(el.body, k);
}

/**
 * Changes the slide size. With scaleContent (default) everything is scaled uniformly
 * by min(sx, sy) and centered, so aspect ratios and type sizes stay proportional.
 */
export function setSize(
  ctx: ActionContext,
  size: Size,
  opts: { scaleContent?: boolean } = {},
): Mutation | null {
  const w = Math.round(clamp(size.w, 64, 20_000));
  const h = Math.round(clamp(size.h, 64, 20_000));
  const { w: ow, h: oh } = ctx.deck.size;
  if (w === ow && h === oh) return null;
  const scale = opts.scaleContent !== false;
  const k = Math.min(w / ow, h / oh);
  const ox = (w - ow * k) / 2;
  const oy = (h - oh * k) / 2;
  return {
    label: 'Change slide size',
    recipe(d) {
      d.size = { w, h };
      if (!scale) return;
      for (const slide of d.slides) for (const el of slide.elements) scaleElement(el, k, ox, oy);
    },
  };
}

/* ───────────── assets (metadata only; blobs live in the storage adapter) ───────────── */

export function addAsset(_ctx: ActionContext, meta: AssetMeta): Mutation {
  return {
    label: 'Add asset',
    recipe(d) {
      d.assets[meta.id] = meta;
    },
  };
}

/** Refuses to remove an asset still in use unless `force`. Delete the blob in your storage adapter too. */
export function removeAsset(ctx: ActionContext, id: Id, opts: { force?: boolean } = {}): Mutation | null {
  if (!(id in ctx.deck.assets)) return null;
  if (!opts.force && getAssetUsage(ctx.deck).has(id)) return null;
  return {
    label: 'Remove asset',
    recipe(d) {
      delete d.assets[id];
    },
  };
}

export function pruneUnusedAssets(ctx: ActionContext): Mutation | null {
  const unused = getUnusedAssetIds(ctx.deck);
  if (unused.length === 0) return null;
  return {
    label: 'Remove unused assets',
    recipe(d) {
      for (const id of unused) delete d.assets[id];
    },
  };
}
