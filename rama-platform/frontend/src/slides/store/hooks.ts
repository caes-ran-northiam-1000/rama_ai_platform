import { useMemo } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { getSelectionBounds, getDeckStats, getSlideTitles } from '../core/selectors';
import { getElementsByIds } from '../core/selectors';
import type { Deck, Id, Rect, Slide, SlideElement } from '../core/types';
import { selectIsDirty, useDeckStore } from './deckStore';
import { selectScale, useUiStore } from './uiStore';

const EMPTY_ELEMENTS: readonly SlideElement[] = [];
const EMPTY_TITLES: readonly string[] = [];

export const useDeck = (): Deck | null => useDeckStore((s) => s.deck);
export const useSlideCount = (): number => useDeckStore((s) => s.deck?.slides.length ?? 0);
export const useIsDirty = (): boolean => useDeckStore(selectIsDirty);
export const useScale = (): number => useUiStore(selectScale);

export function useActiveSlide(): Slide | null {
  const id = useUiStore((s) => s.activeSlideId);
  return useDeckStore((s) => (id ? (s.deck?.slides.find((x) => x.id === id) ?? null) : null));
}

export function useActiveSlideIndex(): number {
  const id = useUiStore((s) => s.activeSlideId);
  return useDeckStore((s) => (id && s.deck ? s.deck.slides.findIndex((x) => x.id === id) : -1));
}

/** Selected elements in z-order. Re-renders only when the slide or selection changes. */
export function useSelectedElements(): readonly SlideElement[] {
  const ids = useUiStore((s) => s.selectedIds);
  const slide = useActiveSlide();
  return useMemo(() => (slide && ids.length ? getElementsByIds(slide, ids) : EMPTY_ELEMENTS), [slide, ids]);
}

/** The single selected element, or null for none / several. */
export function useSelectedElement(): SlideElement | null {
  const els = useSelectedElements();
  return els.length === 1 ? (els[0] ?? null) : null;
}

export const useIsSelected = (id: Id): boolean => useUiStore((s) => s.selectedIds.includes(id));
export const useIsEditing = (id: Id): boolean => useUiStore((s) => s.editingElementId === id);

export function useSelectionBounds(): Rect | null {
  const ids = useUiStore((s) => s.selectedIds);
  const slide = useActiveSlide();
  return useMemo(() => (slide && ids.length ? getSelectionBounds(slide, ids) : null), [slide, ids]);
}

export function useSlideTitles(): readonly string[] {
  return useDeckStore((s) => (s.deck ? getSlideTitles(s.deck) : EMPTY_TITLES));
}

export function useDeckStats() {
  const deck = useDeck();
  return useMemo(() => (deck ? getDeckStats(deck) : null), [deck]);
}

export function useHistoryState() {
  return useDeckStore(
    useShallow((s) => ({
      canUndo: s.canUndo,
      canRedo: s.canRedo,
      undoLabel: s.undoLabel,
      redoLabel: s.redoLabel,
    })),
  );
}
