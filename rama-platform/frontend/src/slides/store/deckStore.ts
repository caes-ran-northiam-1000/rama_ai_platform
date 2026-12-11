import { create } from 'zustand';
import { subscribeWithSelector } from 'zustand/middleware';
import {
  canRedo as historyCanRedo,
  canUndo as historyCanUndo,
  commit,
  createHistory,
  jumpTo as historyJumpTo,
  redo as historyRedo,
  redoLabel as historyRedoLabel,
  seal as historySeal,
  undo as historyUndo,
  undoLabel as historyUndoLabel,
  type History,
  type Recipe,
} from '../core/history';
import type { Deck } from '../core/types';
import type { Mutation } from './actions/types';
import { useUiStore } from './uiStore';

export interface DeckState {
  history: History<Deck> | null;
  /** Mirror of history.present for cheap selectors */
  deck: Deck | null;
  /** Increments on every change (commit, undo, redo). Autosave keys off this. */
  revision: number;
  savedRevision: number;
  lastSavedAt: number | null;
  canUndo: boolean;
  canRedo: boolean;
  undoLabel: string | null;
  redoLabel: string | null;
}

export interface DeckActions {
  /** Opens a deck: fresh history, selection reset, first slide active. */
  load: (deck: Deck, opts?: { historyLimit?: number }) => void;
  unload: () => void;
  /** Applies a mutation. Returns true if the deck actually changed. */
  dispatch: (mutation: Mutation) => boolean;
  /** Ends the current merge run: call on pointerup, blur, or drag end. */
  seal: () => void;
  undo: () => void;
  redo: () => void;
  jumpTo: (index: number) => void;
  /** Pass the revision captured BEFORE an async save so edits made mid-save stay dirty. */
  markSaved: (revision?: number) => void;
}

export type DeckStore = DeckState & DeckActions;

const EMPTY: DeckState = {
  history: null,
  deck: null,
  revision: 0,
  savedRevision: 0,
  lastSavedAt: null,
  canUndo: false,
  canRedo: false,
  undoLabel: null,
  redoLabel: null,
};

function view(h: History<Deck>) {
  return {
    history: h,
    deck: h.present,
    canUndo: historyCanUndo(h),
    canRedo: historyCanRedo(h),
    undoLabel: historyUndoLabel(h),
    redoLabel: historyRedoLabel(h),
  };
}

/** Stamps updatedAt on the present without adding a history entry. */
function touch(h: History<Deck>, now: number): History<Deck> {
  return h.present.updatedAt === now ? h : { ...h, present: { ...h.present, updatedAt: now } };
}

/** Keeps UI state valid after any deck change (deleted slides, undone adds...). */
function syncUi(prev: Deck | null, next: Deck): void {
  const ui = useUiStore.getState();
  const slideIds = new Set(next.slides.map((s) => s.id));

  let activeId = ui.activeSlideId;
  if (!activeId || !slideIds.has(activeId)) {
    const prevIndex = prev && activeId ? prev.slides.findIndex((s) => s.id === activeId) : 0;
    const fallback = next.slides[Math.min(Math.max(prevIndex, 0), next.slides.length - 1)]?.id ?? null;
    ui.setActiveSlide(fallback);
    activeId = fallback;
  }

  const slideSel = ui.selectedSlideIds.filter((id) => slideIds.has(id));
  if (slideSel.length !== ui.selectedSlideIds.length) {
    ui.selectSlides(slideSel.length ? slideSel : activeId ? [activeId] : [], 'replace');
  }

  const slide = activeId ? next.slides.find((s) => s.id === activeId) : undefined;
  const elementIds = new Set(slide?.elements.map((e) => e.id));
  const keep = ui.selectedIds.filter((id) => elementIds.has(id));
  if (keep.length !== ui.selectedIds.length) ui.select(keep, 'replace');
  if (ui.editingElementId && !elementIds.has(ui.editingElementId)) ui.setEditing(null);
}

export const useDeckStore = create<DeckStore>()(
  subscribeWithSelector((set, get) => {
    /** Publishes a new history and returns the previous deck. */
    const publish = (next: History<Deck>): Deck | null => {
      const prev = get().deck;
      set((s) => ({ ...view(touch(next, Date.now())), revision: s.revision + 1 }));
      return prev;
    };

    const step = (fn: (h: History<Deck>) => History<Deck>) => {
      const h = get().history;
      if (!h) return;
      const next = fn(h);
      if (next === h) return;
      const prev = publish(next);
      const deck = get().deck;
      if (deck) syncUi(prev, deck);
    };

    return {
      ...EMPTY,

      load: (deck, opts) => {
        set({ ...EMPTY, ...view(createHistory(deck, { limit: opts?.historyLimit })) });
        const ui = useUiStore.getState();
        ui.reset();
        ui.setActiveSlide(deck.slides[0]?.id ?? null);
      },

      unload: () => {
        set({ ...EMPTY });
        useUiStore.getState().reset();
      },

      dispatch: (mutation) => {
        const h = get().history;
        if (!h) return false;
        // Block body on purpose: a returned value would replace the draft in Immer.
        const recipe: Recipe<Deck> = (draft) => {
          mutation.recipe(draft);
        };
        const next = commit(h, recipe, {
          label: mutation.label,
          mergeKey: mutation.mergeKey,
          mergeWindowMs: mutation.mergeWindowMs,
        });
        const changed = next !== h;
        const prev = changed ? publish(next) : get().deck;
        mutation.after?.(useUiStore.getState());
        const deck = get().deck;
        if (deck) syncUi(prev, deck);
        return changed;
      },

      seal: () => {
        const h = get().history;
        if (!h) return;
        const next = historySeal(h);
        if (next !== h) set({ history: next });
      },

      undo: () => step(historyUndo),
      redo: () => step(historyRedo),
      jumpTo: (index) => step((h) => historyJumpTo(h, index)),

      markSaved: (revision) =>
        set((s) => ({ savedRevision: revision ?? s.revision, lastSavedAt: Date.now() })),
    };
  }),
);

/* ───────────── plain helpers (usable outside React) ───────────── */

export const selectIsDirty = (s: DeckState): boolean => s.revision !== s.savedRevision;

export function getDeck(): Deck | null {
  return useDeckStore.getState().deck;
}

export function requireDeck(): Deck {
  const deck = useDeckStore.getState().deck;
  if (!deck) throw new Error('No deck is loaded. Call deckStore.load(deck) first.');
  return deck;
}
