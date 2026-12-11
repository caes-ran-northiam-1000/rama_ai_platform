import { useEffect, useState } from 'react';
import type { SlidesStorage } from '../adapters/storage/StorageAdapter';
import type { Deck, Id } from '../core/types';
import { assetCache } from '../editor/assetCache';
import { ensureDeckFonts } from '../themes/applyTheme';

export type DeckLoad =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; deck: Deck };

/** Loads a deck plus its image blobs and fonts, so the first frame is complete. */
export function useDeckLoader(storage: SlidesStorage, deckId: Id): DeckLoad {
  const [state, setState] = useState<DeckLoad>({ status: 'loading' });

  useEffect(() => {
    let alive = true;
    setState({ status: 'loading' });
    (async () => {
      try {
        const deck = await storage.loadDeck(deckId);
        await Promise.all(
          Object.keys(deck.assets).map(async (id) => {
            if (assetCache.has(id)) return;
            try {
              const blob = await storage.getAssetBlob(id);
              if (blob) assetCache.set(id, URL.createObjectURL(blob));
            } catch (err) {
              console.warn('[present] asset failed to load', id, err);
            }
          }),
        );
        await ensureDeckFonts(deck);
        if (alive) setState({ status: 'ready', deck });
      } catch (err) {
        if (alive) setState({ status: 'error', message: err instanceof Error ? err.message : 'Could not open this deck.' });
      }
    })();
    return () => {
      alive = false;
    };
  }, [storage, deckId]);

  useEffect(() => () => assetCache.clear(), []);

  return state;
}
