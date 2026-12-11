import {
  cloneSlide,
  createSlide,
  createSlideFromTemplate,
  type SlideTemplate,
} from '../../core/factories';
import { clamp } from '../../core/geometry';
import type { Fill, Id, Slide, SlideTransition } from '../../core/types';
import { assignPatch, type ActionContext, type Mutation, type MutationOptions } from './types';

type SlideProps = Partial<Omit<Slide, 'id' | 'elements'>>;

function resolveIds(ctx: ActionContext, ids?: readonly Id[]): Id[] {
  const list = ids && ids.length ? ids : ctx.slideSelection;
  if (list.length) return [...list];
  return ctx.slideId ? [ctx.slideId] : [];
}

function insertIndex(ctx: ActionContext, afterId?: Id): number {
  const ref = afterId ?? ctx.slideId;
  const i = ref ? ctx.deck.slides.findIndex((s) => s.id === ref) : -1;
  return i === -1 ? ctx.deck.slides.length : i + 1;
}

/** Adds a slide after `afterId` (default: the active slide) and makes it active. */
export function addSlide(
  ctx: ActionContext,
  opts: { template?: SlideTemplate; afterId?: Id; slide?: Slide } = {},
): Mutation {
  const slide = opts.slide ?? createSlideFromTemplate(opts.template ?? 'title-content', ctx.deck.size);
  const index = insertIndex(ctx, opts.afterId);
  return {
    label: 'Add slide',
    recipe(d) {
      d.slides.splice(index, 0, slide);
    },
    after(ui) {
      ui.setActiveSlide(slide.id);
    },
  };
}

/** Inserts copies (fresh ids) of slides from elsewhere, e.g. another deck. */
export function importSlides(ctx: ActionContext, slides: readonly Slide[], atIndex?: number): Mutation | null {
  if (slides.length === 0) return null;
  const clones = slides.map(cloneSlide);
  const index = clamp(atIndex ?? insertIndex(ctx), 0, ctx.deck.slides.length);
  return {
    label: slides.length === 1 ? 'Import slide' : 'Import slides',
    recipe(d) {
      d.slides.splice(index, 0, ...clones);
    },
    after(ui) {
      const first = clones[0];
      if (first) ui.setActiveSlide(first.id);
      ui.selectSlides(clones.map((s) => s.id), 'replace');
    },
  };
}

export function duplicateSlides(ctx: ActionContext, ids?: readonly Id[]): Mutation | null {
  const set = new Set(resolveIds(ctx, ids));
  const originals = ctx.deck.slides.filter((s) => set.has(s.id));
  if (originals.length === 0) return null;

  let last = -1;
  ctx.deck.slides.forEach((s, i) => {
    if (set.has(s.id)) last = i;
  });
  const clones = originals.map(cloneSlide);

  return {
    label: originals.length === 1 ? 'Duplicate slide' : 'Duplicate slides',
    recipe(d) {
      d.slides.splice(last + 1, 0, ...clones);
    },
    after(ui) {
      const first = clones[0];
      if (first) ui.setActiveSlide(first.id);
      ui.selectSlides(clones.map((s) => s.id), 'replace');
    },
  };
}

/** Deleting every slide leaves one blank slide. Active slide is re-picked by the store. */
export function deleteSlides(ctx: ActionContext, ids?: readonly Id[]): Mutation | null {
  const set = new Set(resolveIds(ctx, ids));
  if (!ctx.deck.slides.some((s) => set.has(s.id))) return null;
  return {
    label: set.size === 1 ? 'Delete slide' : 'Delete slides',
    recipe(d) {
      d.slides = d.slides.filter((s) => !set.has(s.id));
      if (d.slides.length === 0) d.slides.push(createSlide());
    },
  };
}

/**
 * Moves slides as a block. `toIndex` is the insertion position in the list
 * AFTER the moving slides are removed (0 = start, rest.length = end).
 */
export function moveSlides(ctx: ActionContext, ids: readonly Id[], toIndex: number): Mutation | null {
  const set = new Set(ids);
  const moving = ctx.deck.slides.filter((s) => set.has(s.id));
  if (moving.length === 0) return null;
  const rest = ctx.deck.slides.filter((s) => !set.has(s.id));
  const at = clamp(toIndex, 0, rest.length);
  const order = [...rest.slice(0, at), ...moving, ...rest.slice(at)].map((s) => s.id);
  if (order.every((id, i) => id === ctx.deck.slides[i]?.id)) return null;
  return {
    label: moving.length === 1 ? 'Move slide' : 'Move slides',
    recipe(d) {
      const byId = new Map(d.slides.map((s) => [s.id, s]));
      d.slides = order.flatMap((id) => {
        const s = byId.get(id);
        return s ? [s] : [];
      });
    },
  };
}

/** arrayMove semantics (what dnd-kit hands you): from -> to. */
export function reorderSlide(ctx: ActionContext, from: number, to: number): Mutation | null {
  const n = ctx.deck.slides.length;
  if (from === to || from < 0 || to < 0 || from >= n || to >= n) return null;
  return {
    label: 'Reorder slide',
    recipe(d) {
      const [moved] = d.slides.splice(from, 1);
      if (moved) d.slides.splice(to, 0, moved);
    },
  };
}

export function updateSlides(
  ctx: ActionContext,
  patch: SlideProps,
  opts: MutationOptions & { ids?: readonly Id[] } = {},
): Mutation | null {
  const set = new Set(resolveIds(ctx, opts.ids));
  if (!ctx.deck.slides.some((s) => set.has(s.id))) return null;
  return {
    label: opts.label ?? 'Update slide',
    mergeKey: opts.mergeKey,
    mergeWindowMs: opts.mergeWindowMs,
    recipe(d) {
      for (const s of d.slides) if (set.has(s.id)) assignPatch(s, patch);
    },
  };
}

export function setSlideBackground(ctx: ActionContext, background: Fill, ids?: readonly Id[]): Mutation | null {
  return updateSlides(ctx, { background }, { ids, label: 'Slide background', mergeKey: 'slide-bg', mergeWindowMs: 800 });
}

export function setSlideTransition(ctx: ActionContext, transition: SlideTransition, ids?: readonly Id[]): Mutation | null {
  return updateSlides(ctx, { transition: { ...transition } }, { ids, label: 'Slide transition' });
}

export function applyTransitionToAll(ctx: ActionContext, transition: SlideTransition): Mutation {
  return {
    label: 'Apply transition to all',
    recipe(d) {
      for (const s of d.slides) s.transition = { ...transition };
      d.settings.defaultTransition = { ...transition };
    },
  };
}

/** If any target is visible, hides them all; otherwise shows them all. */
export function toggleSlidesHidden(ctx: ActionContext, ids?: readonly Id[]): Mutation | null {
  const set = new Set(resolveIds(ctx, ids));
  const targets = ctx.deck.slides.filter((s) => set.has(s.id));
  if (targets.length === 0) return null;
  const hide = targets.some((s) => !s.hidden);
  return updateSlides(ctx, { hidden: hide }, { ids: [...set], label: hide ? 'Hide slide' : 'Show slide' });
}

export function setAutoAdvance(ctx: ActionContext, ms: number | null, ids?: readonly Id[]): Mutation | null {
  const value = ms === null ? null : clamp(Math.round(ms), 0, 3_600_000);
  return updateSlides(ctx, { autoAdvanceMs: value }, { ids, label: 'Auto-advance' });
}

export function setSlideNotes(ctx: ActionContext, notes: string, slideId?: Id): Mutation | null {
  const id = slideId ?? ctx.slideId;
  if (!id) return null;
  return updateSlides(ctx, { notes: notes.slice(0, 100_000) }, {
    ids: [id], label: 'Edit notes', mergeKey: `notes:${id}`, mergeWindowMs: 2000,
  });
}

/** Empty or whitespace-only names are removed so the title falls back to slide content. */
export function renameSlide(ctx: ActionContext, name: string, slideId?: Id): Mutation | null {
  const id = slideId ?? ctx.slideId;
  if (!id) return null;
  const trimmed = name.trim().slice(0, 200);
  return updateSlides(ctx, { name: trimmed || undefined }, { ids: [id], label: 'Rename slide' });
}
