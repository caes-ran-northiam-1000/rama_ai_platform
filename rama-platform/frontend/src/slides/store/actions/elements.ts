import {
  cloneElements,
  createImage,
  createLine,
  createShape,
  createText,
  createTextBody,
  createId,
  type ImageOptions,
  type LineOptions,
  type ShapeOptions,
  type TextOptions,
} from '../../core/factories';
import {
  alignBoxes,
  distributeBoxes,
  getBoundsOfElements,
  normalizeAngle,
  type AlignMode,
  type Box,
} from '../../core/geometry';
import {
  expandToGroups,
  getSelectableElements,
  reorderElements,
  type ZOrderOp,
} from '../../core/selectors';
import type {
  Deck,
  ElementAnimation,
  ElementPatch,
  ElementType,
  Id,
  Point,
  ShapeKind,
  Slide,
  SlideElement,
  TextBody,
  TextMarks,
  TextStyle,
} from '../../core/types';
import {
  activeSlide,
  assignPatch,
  noop,
  round2,
  type ActionContext,
  type Mutation,
  type MutationOptions,
} from './types';

/* ───────────── internals ───────────── */

function withSlide(d: Deck, slideId: Id, fn: (s: Slide) => void): void {
  const s = d.slides.find((x) => x.id === slideId);
  if (s) fn(s);
}

interface Targets {
  slide: Slide;
  ids: ReadonlySet<Id>;
  /** In z-order */
  elements: SlideElement[];
}

/** Explicit ids, or the current selection. Groups expand; locked elements can be skipped. */
function resolve(
  ctx: ActionContext,
  ids: readonly Id[] | undefined,
  o: { skipLocked?: boolean; groups?: boolean } = {},
): Targets | null {
  const slide = activeSlide(ctx);
  if (!slide) return null;
  const base = ids ?? ctx.selection;
  const set = o.groups === false ? new Set(base) : expandToGroups(slide, base);
  const elements = slide.elements.filter((e) => set.has(e.id) && !(o.skipLocked && e.locked));
  if (elements.length === 0) return null;
  return { slide, ids: new Set(elements.map((e) => e.id)), elements };
}

function insert(ctx: ActionContext, elements: SlideElement[], label: string, edit = false): Mutation | null {
  const slide = activeSlide(ctx);
  if (!slide || elements.length === 0) return null;
  const slideId = slide.id;
  const ids = elements.map((e) => e.id);
  return {
    label,
    recipe(d) {
      withSlide(d, slideId, (s) => {
        s.elements.push(...elements);
      });
    },
    after(ui) {
      ui.setTool('select');
      ui.select(ids, 'replace');
      const first = ids[0];
      if (edit && first) ui.setEditing(first);
    },
  };
}

function centered(ctx: ActionContext, w: number, h: number) {
  const { w: W, h: H } = ctx.deck.size;
  return { x: Math.round((W - w) / 2), y: Math.round((H - h) / 2), w, h };
}

function unitsOf(elements: readonly SlideElement[]): Map<string, SlideElement[]> {
  const map = new Map<string, SlideElement[]>();
  for (const el of elements) {
    const key = el.groupId ?? el.id;
    const list = map.get(key);
    if (list) list.push(el);
    else map.set(key, [el]);
  }
  return map;
}

type Delta = { dx: number; dy: number };

function shift(t: Targets, deltas: ReadonlyMap<Id, Delta>, label: string, opts: MutationOptions = {}): Mutation | null {
  if (deltas.size === 0) return null;
  const slideId = t.slide.id;
  return {
    label: opts.label ?? label,
    mergeKey: opts.mergeKey,
    mergeWindowMs: opts.mergeWindowMs,
    recipe(d) {
      withSlide(d, slideId, (s) => {
        for (const el of s.elements) {
          const delta = deltas.get(el.id);
          if (!delta) continue;
          el.x = round2(el.x + delta.dx);
          el.y = round2(el.y + delta.dy);
        }
      });
    },
  };
}

/* ───────────── creating ───────────── */

export function addText(ctx: ActionContext, opts: TextOptions = {}): Mutation | null {
  return insert(ctx, [createText({ ...centered(ctx, 640, 120), ...opts })], 'Add text', true);
}

const SQUARE_KINDS: ReadonlySet<ShapeKind> = new Set(['star', 'heart', 'cross', 'pentagon', 'hexagon', 'diamond', 'ellipse']);

export function addShape(ctx: ActionContext, kind: ShapeKind = 'rect', opts: Partial<ShapeOptions> = {}): Mutation | null {
  const box = SQUARE_KINDS.has(kind) ? centered(ctx, 280, 280) : centered(ctx, 360, 220);
  return insert(ctx, [createShape({ ...box, kind, ...opts })], 'Add shape');
}

export function addImage(ctx: ActionContext, assetId: Id, opts: Partial<Omit<ImageOptions, 'assetId'>> = {}): Mutation | null {
  const meta = ctx.deck.assets[assetId];
  const nw = meta?.width ?? 640;
  const nh = meta?.height ?? 400;
  const { w: W, h: H } = ctx.deck.size;
  const k = Math.min((W * 0.6) / nw, (H * 0.6) / nh, 1);
  const w = Math.round(nw * k);
  const h = Math.round(nh * k);
  return insert(ctx, [createImage({ ...centered(ctx, w, h), ...opts, assetId })], 'Add image');
}

export function addLine(ctx: ActionContext, opts: LineOptions = {}): Mutation | null {
  return insert(ctx, [createLine({ ...centered(ctx, 400, 0), ...opts })], 'Add line');
}

/** Adds copies (fresh ids, groups preserved) of existing elements to the active slide. */
export function addElements(ctx: ActionContext, elements: readonly SlideElement[]): Mutation | null {
  return insert(ctx, cloneElements(elements), 'Add elements');
}

/* ───────────── editing properties ───────────── */

export function updateElement(
  ctx: ActionContext,
  id: Id,
  patch: ElementPatch,
  opts: MutationOptions = {},
): Mutation | null {
  const slide = activeSlide(ctx);
  if (!slide || !slide.elements.some((e) => e.id === id)) return null;
  const slideId = slide.id;
  const keys = Object.keys(patch).sort().join(',');
  return {
    label: opts.label ?? 'Edit element',
    mergeKey: opts.mergeKey ?? `el:${id}:${keys}`,
    mergeWindowMs: opts.mergeWindowMs,
    recipe(d) {
      withSlide(d, slideId, (s) => {
        const el = s.elements.find((e) => e.id === id);
        if (el) assignPatch(el, patch);
      });
    },
  };
}

/**
 * Applies one patch to many elements (default: selection). Locked elements are included
 * so `{ locked: false }` works. Pass `types` to avoid writing fields a type doesn't have.
 */
export function updateElements(
  ctx: ActionContext,
  patch: ElementPatch,
  opts: MutationOptions & { ids?: readonly Id[]; types?: readonly ElementType[] } = {},
): Mutation | null {
  const t = resolve(ctx, opts.ids);
  if (!t) return null;
  const types = opts.types ? new Set<ElementType>(opts.types) : null;
  const slideId = t.slide.id;
  const keys = Object.keys(patch).sort().join(',');
  return {
    label: opts.label ?? 'Edit elements',
    mergeKey: opts.mergeKey ?? `els:${keys}`,
    mergeWindowMs: opts.mergeWindowMs,
    recipe(d) {
      withSlide(d, slideId, (s) => {
        for (const el of s.elements) {
          if (t.ids.has(el.id) && (!types || types.has(el.type))) assignPatch(el, patch);
        }
      });
    },
  };
}

/** Replaces a text box's rich-text body. Typing merges into one undo step per pause. */
export function setTextBody(ctx: ActionContext, id: Id, body: TextBody): Mutation | null {
  const slide = activeSlide(ctx);
  const el = slide?.elements.find((e) => e.id === id);
  if (!slide || !el || (el.type !== 'text' && el.type !== 'shape')) return null;
  const slideId = slide.id;
  return {
    label: 'Edit text',
    mergeKey: `text:${id}`,
    mergeWindowMs: 1500,
    recipe(d) {
      withSlide(d, slideId, (s) => {
        const target = s.elements.find((e) => e.id === id);
        if (target && (target.type === 'text' || target.type === 'shape')) target.body = body;
      });
    },
  };
}

/** Box-level text style (font, size, align...). Shapes without text get a body on demand. */
export function updateTextStyle(ctx: ActionContext, patch: Partial<TextStyle>, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids);
  if (!t || !t.elements.some((e) => e.type === 'text' || e.type === 'shape')) return null;
  const slideId = t.slide.id;
  return {
    label: 'Text style',
    mergeKey: `tstyle:${Object.keys(patch).sort().join(',')}`,
    mergeWindowMs: 800,
    recipe(d) {
      withSlide(d, slideId, (s) => {
        for (const el of s.elements) {
          if (!t.ids.has(el.id) || (el.type !== 'text' && el.type !== 'shape')) continue;
          if (!el.body) el.body = createTextBody('', { align: 'center', verticalAlign: 'middle', color: '#ffffff' });
          assignPatch(el.body.style, patch);
        }
      });
    },
  };
}

/** Applies run-level marks (bold, color, link...) to ALL text in the targets. `undefined` clears a mark. */
export function applyTextMarks(ctx: ActionContext, marks: Partial<TextMarks>, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids);
  if (!t) return null;
  const slideId = t.slide.id;
  return {
    label: 'Format text',
    mergeKey: `marks:${Object.keys(marks).sort().join(',')}`,
    mergeWindowMs: 800,
    recipe(d) {
      withSlide(d, slideId, (s) => {
        for (const el of s.elements) {
          if (!t.ids.has(el.id) || (el.type !== 'text' && el.type !== 'shape') || !el.body) continue;
          for (const p of el.body.paragraphs) for (const run of p.runs) assignPatch(run, marks);
        }
      });
    },
  };
}

/* ───────────── transforming ───────────── */

type Geometry = { x?: number; y?: number; w?: number; h?: number; rotation?: number };

/**
 * Absolute geometry per element. Use this for drag / resize / rotate: compute the
 * result from the gesture's START snapshot each frame, then call with
 * { mergeKey: 'drag' } and finish with deckStore.seal() on pointerup.
 */
export function transform(
  ctx: ActionContext,
  changes: Readonly<Record<Id, Geometry>>,
  opts: MutationOptions = {},
): Mutation | null {
  const slide = activeSlide(ctx);
  if (!slide) return null;
  const valid = slide.elements.filter((e) => changes[e.id] && !e.locked).map((e) => e.id);
  if (valid.length === 0) return null;
  const set = new Set(valid);
  const slideId = slide.id;
  const num = (v: number | undefined): v is number => typeof v === 'number' && Number.isFinite(v);
  return {
    label: opts.label ?? 'Transform',
    mergeKey: opts.mergeKey ?? 'transform',
    mergeWindowMs: opts.mergeWindowMs,
    recipe(d) {
      withSlide(d, slideId, (s) => {
        for (const el of s.elements) {
          if (!set.has(el.id)) continue;
          const c = changes[el.id];
          if (!c) continue;
          if (num(c.x)) el.x = round2(c.x);
          if (num(c.y)) el.y = round2(c.y);
          if (num(c.w)) el.w = round2(Math.max(0, c.w));
          if (num(c.h)) el.h = round2(Math.max(0, c.h));
          if (num(c.rotation)) el.rotation = round2(normalizeAngle(c.rotation));
        }
      });
    },
  };
}

export function moveBy(
  ctx: ActionContext,
  dx: number,
  dy: number,
  ids?: readonly Id[],
  opts: MutationOptions = {},
): Mutation | null {
  if (!dx && !dy) return null;
  const t = resolve(ctx, ids, { skipLocked: true });
  if (!t) return null;
  const deltas = new Map<Id, Delta>(t.elements.map((e) => [e.id, { dx, dy }]));
  return shift(t, deltas, 'Move', { mergeKey: 'move', mergeWindowMs: 600, ...opts });
}

/** Arrow-key nudging. Holding the key merges into one undo step. */
export function nudge(ctx: ActionContext, dx: number, dy: number, ids?: readonly Id[]): Mutation | null {
  return moveBy(ctx, dx, dy, ids, { label: 'Nudge', mergeKey: 'nudge', mergeWindowMs: 600 });
}

export function rotateBy(ctx: ActionContext, degrees: number, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids, { skipLocked: true });
  if (!t || !degrees) return null;
  const slideId = t.slide.id;
  return {
    label: 'Rotate',
    mergeKey: 'rotate-by',
    mergeWindowMs: 600,
    recipe(d) {
      withSlide(d, slideId, (s) => {
        for (const el of s.elements) if (t.ids.has(el.id)) el.rotation = round2(normalizeAngle(el.rotation + degrees));
      });
    },
  };
}

/** Mirrors the target set around its shared center and toggles each element's flip flag. */
export function flip(ctx: ActionContext, axis: 'x' | 'y', ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids, { skipLocked: true });
  if (!t) return null;
  const bounds = getBoundsOfElements(t.elements);
  if (!bounds) return null;
  const cx = bounds.x + bounds.w / 2;
  const cy = bounds.y + bounds.h / 2;
  const multi = t.elements.length > 1;
  const slideId = t.slide.id;
  return {
    label: axis === 'x' ? 'Flip horizontal' : 'Flip vertical',
    recipe(d) {
      withSlide(d, slideId, (s) => {
        for (const el of s.elements) {
          if (!t.ids.has(el.id)) continue;
          if (multi) {
            if (axis === 'x') el.x = round2(el.x + 2 * (cx - (el.x + el.w / 2)));
            else el.y = round2(el.y + 2 * (cy - (el.y + el.h / 2)));
          }
          if (axis === 'x') el.flipX = !el.flipX;
          else el.flipY = !el.flipY;
          el.rotation = round2(normalizeAngle(-el.rotation));
        }
      });
    },
  };
}

/** Aligns to each other, or to the slide (always the slide when only one unit is selected). Groups move as one. */
export function align(
  ctx: ActionContext,
  mode: AlignMode,
  opts: { ids?: readonly Id[]; to?: 'selection' | 'slide' } = {},
): Mutation | null {
  const t = resolve(ctx, opts.ids, { skipLocked: true });
  if (!t) return null;
  const units = unitsOf(t.elements);
  const boxes: Box[] = [];
  for (const [key, els] of units) {
    const rect = getBoundsOfElements(els);
    if (rect) boxes.push({ id: key, rect });
  }
  const toSlide = opts.to === 'slide' || boxes.length === 1;
  const reference = toSlide ? { x: 0, y: 0, w: ctx.deck.size.w, h: ctx.deck.size.h } : undefined;
  const deltas = new Map<Id, Delta>();
  for (const m of alignBoxes(boxes, mode, reference)) {
    if (Math.abs(m.dx) < 1e-6 && Math.abs(m.dy) < 1e-6) continue;
    for (const el of units.get(m.id) ?? []) deltas.set(el.id, { dx: m.dx, dy: m.dy });
  }
  return shift(t, deltas, 'Align');
}

/** Equal gaps between 3+ units; the outer two stay put. */
export function distribute(ctx: ActionContext, axis: 'horizontal' | 'vertical', ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids, { skipLocked: true });
  if (!t) return null;
  const units = unitsOf(t.elements);
  const boxes: Box[] = [];
  for (const [key, els] of units) {
    const rect = getBoundsOfElements(els);
    if (rect) boxes.push({ id: key, rect });
  }
  const deltas = new Map<Id, Delta>();
  for (const m of distributeBoxes(boxes, axis)) {
    if (Math.abs(m.dx) < 1e-6 && Math.abs(m.dy) < 1e-6) continue;
    for (const el of units.get(m.id) ?? []) deltas.set(el.id, { dx: m.dx, dy: m.dy });
  }
  return shift(t, deltas, 'Distribute');
}

/* ───────────── structure ───────────── */

export function deleteElements(ctx: ActionContext, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids, { skipLocked: true });
  if (!t) return null;
  const slideId = t.slide.id;
  return {
    label: t.ids.size === 1 ? 'Delete element' : 'Delete elements',
    recipe(d) {
      withSlide(d, slideId, (s) => {
        s.elements = s.elements.filter((e) => !t.ids.has(e.id));
      });
    },
    after(ui) {
      ui.setEditing(null);
    },
  };
}

export function duplicateElements(
  ctx: ActionContext,
  ids?: readonly Id[],
  offset: Point = { x: 24, y: 24 },
): Mutation | null {
  const t = resolve(ctx, ids);
  if (!t) return null;
  const clones = cloneElements(t.elements, offset);
  const newIds = clones.map((c) => c.id);
  const slideId = t.slide.id;
  return {
    label: 'Duplicate',
    recipe(d) {
      withSlide(d, slideId, (s) => {
        s.elements.push(...clones);
      });
    },
    after(ui) {
      ui.select(newIds, 'replace');
    },
  };
}

export function copyElements(ctx: ActionContext, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids);
  if (!t) return null;
  const snapshot = structuredClone(t.elements);
  return {
    label: 'Copy',
    recipe: noop,
    after(ui) {
      ui.setClipboard(snapshot);
    },
  };
}

export function cutElements(ctx: ActionContext, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids, { skipLocked: true });
  if (!t) return null;
  const snapshot = structuredClone(t.elements);
  const slideId = t.slide.id;
  return {
    label: 'Cut',
    recipe(d) {
      withSlide(d, slideId, (s) => {
        s.elements = s.elements.filter((e) => !t.ids.has(e.id));
      });
    },
    after(ui) {
      ui.setClipboard(snapshot);
      ui.setEditing(null);
    },
  };
}

/** Pastes with a growing offset so repeated pastes don't stack. `inPlace` keeps coordinates. */
export function pasteElements(ctx: ActionContext, opts: { inPlace?: boolean } = {}): Mutation | null {
  const slide = activeSlide(ctx);
  if (!slide || ctx.clipboard.length === 0) return null;
  const step = opts.inPlace ? 0 : (ctx.pasteCount + 1) * 24;
  const clones = cloneElements(ctx.clipboard, { x: step, y: step });
  const ids = clones.map((c) => c.id);
  const slideId = slide.id;
  return {
    label: 'Paste',
    recipe(d) {
      withSlide(d, slideId, (s) => {
        s.elements.push(...clones);
      });
    },
    after(ui) {
      ui.select(ids, 'replace');
      if (!opts.inPlace) ui.bumpPaste();
    },
  };
}

export function reorder(ctx: ActionContext, op: ZOrderOp, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids);
  if (!t) return null;
  const next = reorderElements(t.slide.elements, t.ids, op);
  if (next.every((e, i) => e === t.slide.elements[i])) return null;
  const order = next.map((e) => e.id);
  const slideId = t.slide.id;
  const labels: Record<ZOrderOp, string> = {
    front: 'Bring to front',
    back: 'Send to back',
    forward: 'Bring forward',
    backward: 'Send backward',
  };
  return {
    label: labels[op],
    recipe(d) {
      withSlide(d, slideId, (s) => {
        const byId = new Map(s.elements.map((e) => [e.id, e]));
        s.elements = order.flatMap((id) => {
          const e = byId.get(id);
          return e ? [e] : [];
        });
      });
    },
  };
}

/** Groups 2+ elements under one new groupId and makes them contiguous in z-order. */
export function group(ctx: ActionContext, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids, { skipLocked: true });
  if (!t || t.ids.size < 2) return null;
  const groupId = createId();
  const slideId = t.slide.id;
  return {
    label: 'Group',
    recipe(d) {
      withSlide(d, slideId, (s) => {
        let top = -1;
        s.elements.forEach((e, i) => {
          if (t.ids.has(e.id)) {
            e.groupId = groupId;
            top = i;
          }
        });
        const members = s.elements.filter((e) => t.ids.has(e.id));
        const rest = s.elements.filter((e) => !t.ids.has(e.id));
        const at = s.elements.slice(0, top + 1).filter((e) => !t.ids.has(e.id)).length;
        s.elements = [...rest.slice(0, at), ...members, ...rest.slice(at)];
      });
    },
  };
}

export function ungroup(ctx: ActionContext, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids);
  if (!t || !t.elements.some((e) => e.groupId)) return null;
  const slideId = t.slide.id;
  return {
    label: 'Ungroup',
    recipe(d) {
      withSlide(d, slideId, (s) => {
        for (const e of s.elements) if (t.ids.has(e.id)) delete e.groupId;
      });
    },
  };
}

/** Moves elements (groups intact) to another slide, keeping their ids. */
export function moveToSlide(ctx: ActionContext, targetSlideId: Id, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids, { skipLocked: true });
  if (!t || targetSlideId === t.slide.id || !ctx.deck.slides.some((s) => s.id === targetSlideId)) return null;
  const moved = t.elements;
  const fromId = t.slide.id;
  return {
    label: 'Move to slide',
    recipe(d) {
      const from = d.slides.find((s) => s.id === fromId);
      const to = d.slides.find((s) => s.id === targetSlideId);
      if (!from || !to) return;
      from.elements = from.elements.filter((e) => !t.ids.has(e.id));
      to.elements.push(...moved);
    },
    after(ui) {
      ui.select([], 'replace');
    },
  };
}

/* ───────────── visibility & locking ───────────── */

export function setLocked(ctx: ActionContext, locked: boolean, ids?: readonly Id[]): Mutation | null {
  return updateElements(ctx, { locked }, { ids, label: locked ? 'Lock' : 'Unlock', mergeKey: 'lock' });
}

export function setHidden(ctx: ActionContext, hidden: boolean, ids?: readonly Id[]): Mutation | null {
  return updateElements(ctx, { hidden }, { ids, label: hidden ? 'Hide' : 'Show', mergeKey: 'hide' });
}

/* ───────────── animation ───────────── */

type AnimationInput = Omit<ElementAnimation, 'order'> & { order?: number };

/** Sets (or with null, removes) an animation. A missing `order` appends after the slide's last step. */
export function setAnimation(ctx: ActionContext, animation: AnimationInput | null, ids?: readonly Id[]): Mutation | null {
  const t = resolve(ctx, ids, { groups: false });
  if (!t) return null;
  let next = Math.max(-1, ...t.slide.elements.map((e) => e.animation?.order ?? -1));
  const slideId = t.slide.id;
  return {
    label: animation ? 'Add animation' : 'Remove animation',
    recipe(d) {
      withSlide(d, slideId, (s) => {
        for (const el of s.elements) {
          if (!t.ids.has(el.id)) continue;
          if (animation === null) delete el.animation;
          else el.animation = { ...animation, order: animation.order ?? ++next };
        }
      });
    },
  };
}

/** Rewrites animation order to match `orderedIds` (animation pane drag-and-drop). */
export function reorderAnimations(ctx: ActionContext, orderedIds: readonly Id[]): Mutation | null {
  const slide = activeSlide(ctx);
  if (!slide) return null;
  const slideId = slide.id;
  return {
    label: 'Reorder animations',
    recipe(d) {
      withSlide(d, slideId, (s) => {
        orderedIds.forEach((id, index) => {
          const el = s.elements.find((e) => e.id === id);
          if (el?.animation) el.animation.order = index;
        });
      });
    },
  };
}

/* ───────────── selection & text search ───────────── */

export function selectAll(ctx: ActionContext): Mutation | null {
  const slide = activeSlide(ctx);
  if (!slide) return null;
  const ids = getSelectableElements(slide).map((e) => e.id);
  return {
    label: 'Select all',
    recipe: noop,
    after(ui) {
      ui.select(ids, 'replace');
    },
  };
}

/** Find & replace inside text runs (matches that span differently formatted runs are skipped). */
export function replaceText(
  ctx: ActionContext,
  find: string,
  replacement: string,
  opts: { caseSensitive?: boolean; scope?: 'slide' | 'deck' } = {},
): Mutation | null {
  if (!find) return null;
  const re = new RegExp(find.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), opts.caseSensitive ? 'g' : 'gi');
  const slides = opts.scope === 'deck' ? ctx.deck.slides : ([activeSlide(ctx)].filter(Boolean) as Slide[]);
  const slideIds = new Set(slides.map((s) => s.id));
  const hasMatch = slides.some((s) =>
    s.elements.some(
      (el) =>
        (el.type === 'text' || el.type === 'shape') &&
        el.body?.paragraphs.some((p) => p.runs.some((r) => r.text.search(re) !== -1)),
    ),
  );
  if (!hasMatch) return null;
  return {
    label: 'Replace text',
    recipe(d) {
      for (const s of d.slides) {
        if (!slideIds.has(s.id)) continue;
        for (const el of s.elements) {
          if ((el.type !== 'text' && el.type !== 'shape') || !el.body) continue;
          for (const p of el.body.paragraphs) {
            for (const run of p.runs) {
              const next = run.text.replace(re, () => replacement);
              if (next !== run.text) run.text = next;
            }
          }
        }
      }
    },
  };
}
