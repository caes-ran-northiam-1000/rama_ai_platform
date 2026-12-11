export { useDeckStore, selectIsDirty, getDeck, requireDeck } from './deckStore';
export type { DeckState, DeckActions, DeckStore } from './deckStore';

export {
  useUiStore,
  selectScale,
  UI_PREFS_KEY,
  ZOOM_MIN,
  ZOOM_MAX,
  ZOOM_STEPS,
} from './uiStore';
export type {
  UiState,
  UiActions,
  UiStore,
  Tool,
  EditorMode,
  Interaction,
  SidePanelTab,
  Dialog,
  SelectMode,
  BooleanPref,
} from './uiStore';

export { actions, bind, deckMutations, slideMutations, elementMutations, themeMutations } from './actions';
export type { Actions, ActionContext, Mutation, MutationOptions } from './actions';
export * from './hooks';
