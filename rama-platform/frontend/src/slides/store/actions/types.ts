import type { Recipe } from '../../core/history';
import type { Deck, Id, Slide, SlideElement } from '../../core/types';
import type { UiStore } from '../uiStore';

/** Read-only snapshot handed to every mutation creator. */
export interface ActionContext {
  readonly deck: Deck;
  /** Active slide id */
  readonly slideId: Id | null;
  /** Selected element ids on the active slide */
  readonly selection: readonly Id[];
  /** Selected slide ids in the slide list */
  readonly slideSelection: readonly Id[];
  readonly clipboard: readonly SlideElement[];
  readonly pasteCount: number;
}

export interface Mutation {
  label: string;
  /** MUST use a block body and return nothing (Immer treats a returned value as a replacement). */
  recipe: Recipe<Deck>;
  /** Consecutive mutations with the same key inside mergeWindowMs become one undo step. */
  mergeKey?: string;
  mergeWindowMs?: number;
  /** Runs after the deck updates: select things, switch tools, etc. */
  after?: (ui: UiStore) => void;
}

export interface MutationOptions {
  label?: string;
  mergeKey?: string;
  mergeWindowMs?: number;
}

export type MutationCreator = (ctx: ActionContext, ...args: never[]) => Mutation | null;

/** Strips `ctx` from each creator. Bound actions return true if the deck changed. */
export type Bound<T> = {
  [K in keyof T]: T[K] extends (ctx: ActionContext, ...args: infer A) => Mutation | null
    ? (...args: A) => boolean
    : never;
};

export const noop: Recipe<Deck> = () => undefined;

export function activeSlide(ctx: ActionContext): Slide | undefined {
  return ctx.slideId ? ctx.deck.slides.find((s) => s.id === ctx.slideId) : undefined;
}

/** Assigns patch values onto a draft. `undefined` removes the key (for optional props). */
export function assignPatch(target: object, patch: object): void {
  const t = target as Record<string, unknown>;
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined) delete t[key];
    else t[key] = value;
  }
}

export const round2 = (n: number): number => Math.round(n * 100) / 100;
