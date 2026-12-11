import { applyPatches, enablePatches, produceWithPatches, type Draft, type Patch } from 'immer';

enablePatches();

/*
 * Patch-based undo/redo. Each entry stores Immer patches (tiny) instead of
 * full snapshots, so long sessions stay cheap in memory.
 */

export interface HistoryEntry {
  id: number;
  label: string;
  patches: Patch[];
  inversePatches: Patch[];
  timestamp: number;
  mergeKey?: string;
  /** Sealed entries never absorb later commits */
  sealed: boolean;
}

export interface History<T> {
  readonly present: T;
  readonly past: readonly HistoryEntry[];
  /** future[0] is the next redo */
  readonly future: readonly HistoryEntry[];
  readonly limit: number;
  readonly nextId: number;
}

export interface HistoryOptions {
  /** Max undo steps kept. Default 200 */
  limit?: number;
}

export interface CommitOptions {
  label?: string;
  /**
   * Consecutive commits sharing a mergeKey inside mergeWindowMs collapse into
   * one undo step (dragging, nudging, typing). Call seal() when a gesture ends.
   */
  mergeKey?: string;
  mergeWindowMs?: number;
  now?: number;
}

export type Recipe<T> = (draft: Draft<T>) => void;

export function createHistory<T>(initial: T, options: HistoryOptions = {}): History<T> {
  return { present: initial, past: [], future: [], limit: options.limit ?? 200, nextId: 1 };
}

const sealTop = (past: readonly HistoryEntry[]): readonly HistoryEntry[] => {
  const last = past.at(-1);
  if (!last || last.sealed) return past;
  return [...past.slice(0, -1), { ...last, sealed: true }];
};

/** Applies a mutation recipe and records it. A no-op recipe returns the same history object. */
export function commit<T>(history: History<T>, recipe: Recipe<T>, options: CommitOptions = {}): History<T> {
  const [next, patches, inversePatches] = produceWithPatches(history.present, recipe);
  if (patches.length === 0) return history;

  const now = options.now ?? Date.now();
  const last = history.past.at(-1);
  const canMerge =
    !!options.mergeKey &&
    !!last &&
    !last.sealed &&
    last.mergeKey === options.mergeKey &&
    now - last.timestamp <= (options.mergeWindowMs ?? 1000);

  if (canMerge && last) {
    const merged: HistoryEntry = {
      ...last,
      patches: [...last.patches, ...patches],
      // inverse of a sequence = reversed concatenation of inverses
      inversePatches: [...inversePatches, ...last.inversePatches],
      timestamp: now,
    };
    return { ...history, present: next, past: [...history.past.slice(0, -1), merged], future: [] };
  }

  const entry: HistoryEntry = {
    id: history.nextId,
    label: options.label ?? 'Edit',
    patches,
    inversePatches,
    timestamp: now,
    mergeKey: options.mergeKey,
    sealed: false,
  };
  const past = [...history.past, entry];
  return {
    ...history,
    present: next,
    past: past.length > history.limit ? past.slice(past.length - history.limit) : past,
    future: [],
    nextId: history.nextId + 1,
  };
}

/** Ends the current merge run (call on pointerup / blur / debounce). */
export function seal<T>(history: History<T>): History<T> {
  const past = sealTop(history.past);
  return past === history.past ? history : { ...history, past };
}

export const canUndo = (h: History<unknown>): boolean => h.past.length > 0;
export const canRedo = (h: History<unknown>): boolean => h.future.length > 0;
export const undoLabel = (h: History<unknown>): string | null => h.past.at(-1)?.label ?? null;
export const redoLabel = (h: History<unknown>): string | null => h.future[0]?.label ?? null;

export function undo<T>(history: History<T>): History<T> {
  const entry = history.past.at(-1);
  if (!entry) return history;
  return {
    ...history,
    present: applyPatches(history.present as never, entry.inversePatches) as T,
    past: sealTop(history.past.slice(0, -1)),
    future: [{ ...entry, sealed: true }, ...history.future],
  };
}

export function redo<T>(history: History<T>): History<T> {
  const entry = history.future[0];
  if (!entry) return history;
  return {
    ...history,
    present: applyPatches(history.present as never, entry.patches) as T,
    past: [...sealTop(history.past), { ...entry, sealed: true }],
    future: history.future.slice(1),
  };
}

/** Jumps so exactly `index` entries are applied (0 = original state). */
export function jumpTo<T>(history: History<T>, index: number): History<T> {
  const target = Math.max(0, Math.min(index, history.past.length + history.future.length));
  let h = history;
  while (h.past.length > target) h = undo(h);
  while (h.past.length < target) h = redo(h);
  return h;
}

/** Replaces the present and drops all history (loading a deck, remote sync). */
export function resetHistory<T>(history: History<T>, present: T): History<T> {
  return { ...history, present, past: [], future: [], nextId: 1 };
}

export const clearHistory = <T>(history: History<T>): History<T> =>
  resetHistory(history, history.present);

export interface TimelineItem {
  id: number;
  label: string;
  timestamp: number;
  /** true for the most recently applied entry */
  current: boolean;
  /** true if it has been undone */
  undone: boolean;
}

/** Flat list for a history panel UI. */
export function getTimeline(history: History<unknown>): TimelineItem[] {
  const lastApplied = history.past.at(-1)?.id;
  return [
    ...history.past.map((e) => ({ id: e.id, label: e.label, timestamp: e.timestamp, current: e.id === lastApplied, undone: false })),
    ...history.future.map((e) => ({ id: e.id, label: e.label, timestamp: e.timestamp, current: false, undone: true })),
  ];
}

/* ───────────── Optional imperative wrapper ───────────── */

/**
 * Framework-agnostic holder around the pure functions. Works directly with
 * React's useSyncExternalStore (subscribe + getSnapshot) or any other UI.
 */
export class HistoryController<T> {
  private state: History<T>;
  private readonly listeners = new Set<() => void>();

  constructor(initial: T, options?: HistoryOptions) {
    this.state = createHistory(initial, options);
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): History<T> => this.state;
  get present(): T { return this.state.present; }

  private set(next: History<T>) {
    if (next === this.state) return;
    this.state = next;
    this.listeners.forEach((l) => l());
  }

  commit = (recipe: Recipe<T>, options?: CommitOptions) => this.set(commit(this.state, recipe, options));
  undo = () => this.set(undo(this.state));
  redo = () => this.set(redo(this.state));
  seal = () => this.set(seal(this.state));
  jumpTo = (index: number) => this.set(jumpTo(this.state, index));
  reset = (present: T) => this.set(resetHistory(this.state, present));
}
