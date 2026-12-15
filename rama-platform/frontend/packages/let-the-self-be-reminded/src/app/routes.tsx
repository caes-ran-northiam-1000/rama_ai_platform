import { useEffect } from 'react';
import type { View } from '../features/views/types';
import { useViewStore } from '../features/views/viewStore';

/** Parses #/all, #/pinned and #/list/<id>. Returns null for anything else. */
export function parseHash(hash: string): View | null {
  const match = /^#\/(all|pinned|list\/([^/]+))$/.exec(hash.trim());
  if (!match) return null;
  if (match[1] === 'all') return { type: 'all' };
  if (match[1] === 'pinned') return { type: 'pinned' };
  if (match[2]) return { type: 'list', listId: decodeURIComponent(match[2]) };
  return null;
}

export function toHash(view: View): string {
  switch (view.type) {
    case 'all':
      return '#/all';
    case 'pinned':
      return '#/pinned';
    case 'list':
      return `#/list/${encodeURIComponent(view.listId)}`;
  }
}

/** Keeps the active view in sync with the URL hash, so views can be bookmarked and shared. */
export function useHashRoute(): void {
  useEffect(() => {
    const applyHash = () => {
      const view = parseHash(window.location.hash);
      if (view) useViewStore.getState().setView(view);
    };
    applyHash();
    window.addEventListener('hashchange', applyHash);
    const unsubscribe = useViewStore.subscribe((state) => {
      const hash = toHash(state.view);
      if (window.location.hash !== hash) {
        window.history.replaceState(null, '', hash);
      }
    });
    return () => {
      window.removeEventListener('hashchange', applyHash);
      unsubscribe();
    };
  }, []);
}
