import { useSyncExternalStore } from 'react';
import type { Id } from '../core/types';

/*
 * Maps asset ids to object URLs so <img> and CSS backgrounds can render blobs
 * synchronously. Revokes URLs when they're replaced or cleared.
 */

const urls = new Map<Id, string>();
const listeners = new Set<() => void>();
let version = 0;

function emit() {
  version += 1;
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export const assetCache = {
  get: (id: Id): string | undefined => urls.get(id),
  has: (id: Id): boolean => urls.has(id),
  set(id: Id, url: string): void {
    const prev = urls.get(id);
    if (prev && prev !== url) URL.revokeObjectURL(prev);
    urls.set(id, url);
    emit();
  },
  delete(id: Id): void {
    const prev = urls.get(id);
    if (prev) URL.revokeObjectURL(prev);
    urls.delete(id);
    emit();
  },
  clear(): void {
    for (const url of urls.values()) URL.revokeObjectURL(url);
    urls.clear();
    emit();
  },
};

/** Re-renders when any asset finishes loading. Returns a stable resolver. */
export function useAssetResolver(): (id: Id) => string | undefined {
  useSyncExternalStore(subscribe, () => version, () => version);
  return assetCache.get;
}
