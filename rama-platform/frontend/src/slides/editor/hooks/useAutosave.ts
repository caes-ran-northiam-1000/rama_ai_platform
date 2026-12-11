import { useCallback, useEffect, useRef, useState } from 'react';
import type { SlidesStorage } from '../../adapters/storage/StorageAdapter';
import { useDeckStore } from '../../store';
import type { SaveStatus } from '../EditorContext';

export interface AutosaveApi {
  status: SaveStatus;
  flush: () => Promise<void>;
}

const isDirty = (): boolean => {
  const s = useDeckStore.getState();
  return s.revision !== s.savedRevision;
};

/**
 * Debounced save driven by deckStore.revision. Saves never overlap: if edits arrive
 * mid-save, another save runs right after. Flushes when the tab is hidden or closed.
 */
export function useAutosave(storage: SlidesStorage, delayMs: number): AutosaveApi {
  const [status, setStatus] = useState<SaveStatus>('idle');
  const flushRef = useRef<() => Promise<void>>(async () => undefined);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let inFlight: Promise<void> | null = null;
    let pending = false;
    let alive = true;

    const run = (): Promise<void> => {
      clearTimeout(timer);
      if (inFlight) {
        pending = true;
        return inFlight;
      }
      inFlight = (async () => {
        do {
          pending = false;
          const { deck, revision, savedRevision } = useDeckStore.getState();
          if (!deck || revision === savedRevision) break;
          if (alive) setStatus('saving');
          try {
            await storage.saveDeck(deck);
            useDeckStore.getState().markSaved(revision);
          } catch (err) {
            console.error('[autosave] save failed', err);
            if (alive) setStatus('error');
            return;
          }
        } while (pending);
      })().finally(() => {
        inFlight = null;
        if (alive) setStatus(isDirty() ? 'dirty' : 'saved');
      });
      return inFlight;
    };

    flushRef.current = run;

    const schedule = () => {
      if (alive) setStatus('dirty');
      clearTimeout(timer);
      timer = setTimeout(() => void run(), delayMs);
    };

    const unsubscribe = useDeckStore.subscribe((s) => s.revision, schedule);

    const onHidden = () => {
      if (document.visibilityState === 'hidden') void run();
    };
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (isDirty()) {
        void run();
        e.preventDefault();
        e.returnValue = '';
      }
    };

    document.addEventListener('visibilitychange', onHidden);
    window.addEventListener('pagehide', onHidden);
    window.addEventListener('beforeunload', onBeforeUnload);

    return () => {
      alive = false;
      clearTimeout(timer);
      unsubscribe();
      document.removeEventListener('visibilitychange', onHidden);
      window.removeEventListener('pagehide', onHidden);
      window.removeEventListener('beforeunload', onBeforeUnload);
    };
  }, [storage, delayMs]);

  const flush = useCallback(() => flushRef.current(), []);
  return { status, flush };
}
