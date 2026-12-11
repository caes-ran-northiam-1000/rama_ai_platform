import { useEffect } from 'react';
import type { SlidesStorage } from '../../adapters/storage/StorageAdapter';
import { useDeckStore } from '../../store';
import { assetCache } from '../assetCache';

/** Loads any asset blob the deck references but the cache doesn't have yet. */
export function useAssetLoader(storage: SlidesStorage): void {
  const assetKey = useDeckStore((s) => (s.deck ? Object.keys(s.deck.assets).join('|') : ''));

  useEffect(() => {
    if (!assetKey) return;
    let alive = true;
    for (const id of assetKey.split('|')) {
      if (!id || assetCache.has(id)) continue;
      storage
        .getAssetBlob(id)
        .then((blob) => {
          if (alive && blob) assetCache.set(id, URL.createObjectURL(blob));
        })
        .catch((err) => console.warn('[assets] could not load', id, err));
    }
    return () => {
      alive = false;
    };
  }, [assetKey, storage]);
}
