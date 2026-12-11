import { useDeckStore } from '../deckStore';
import { useUiStore } from '../uiStore';
import * as deckMutations from './deck';
import * as elementMutations from './elements';
import * as slideMutations from './slides';
import * as themeMutations from './theme';
import type { ActionContext, Bound, Mutation } from './types';

export * from './types';
export { deckMutations, elementMutations, slideMutations, themeMutations };

function buildContext(): ActionContext | null {
  const deck = useDeckStore.getState().deck;
  if (!deck) return null;
  const ui = useUiStore.getState();
  return {
    deck,
    slideId: ui.activeSlideId,
    selection: ui.selectedIds,
    slideSelection: ui.selectedSlideIds,
    clipboard: ui.clipboard,
    pasteCount: ui.clipboardPastes,
  };
}

type AnyCreator = (ctx: ActionContext, ...args: unknown[]) => Mutation | null;

/** Binds mutation creators to the live stores. Each bound call returns true if the deck changed. */
export function bind<T extends object>(creators: T): Bound<T> {
  const out: Record<string, (...args: unknown[]) => boolean> = {};
  for (const [name, fn] of Object.entries(creators)) {
    if (typeof fn !== 'function') continue;
    out[name] = (...args) => {
      const ctx = buildContext();
      if (!ctx) return false;
      const mutation = (fn as AnyCreator)(ctx, ...args);
      return mutation ? useDeckStore.getState().dispatch(mutation) : false;
    };
  }
  return out as Bound<T>;
}

/**
 * actions.elements.nudge(10, 0)
 * actions.slides.addSlide({ template: 'two-column' })
 * actions.theme.setTheme(preset)
 */
export const actions = {
  deck: bind(deckMutations),
  slides: bind(slideMutations),
  elements: bind(elementMutations),
  theme: bind(themeMutations),
};

export type Actions = typeof actions;
