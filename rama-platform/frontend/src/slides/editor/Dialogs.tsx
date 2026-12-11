import { useEffect, useMemo, useState, type MouseEvent } from 'react';
import { searchDeck } from '../core/selectors';
import { actions, useDeckStore, useUiStore } from '../store';
import { SHORTCUTS } from './hooks/useShortcuts';

export function Dialogs() {
  const dialog = useUiStore((s) => s.dialog);

  useEffect(() => {
    if (!dialog) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        useUiStore.getState().closeDialog();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [dialog]);

  if (!dialog) return null;

  const onBackdrop = (e: MouseEvent<HTMLDivElement>) => {
    if (e.target === e.currentTarget) useUiStore.getState().closeDialog();
  };

  return (
    <div className="sl-dialog-backdrop" onMouseDown={onBackdrop}>
      <div role="dialog" aria-modal="true" className="sl-dialog">
        <div className="sl-dialog__head">
          <h2>{dialog === 'search' ? 'Find & replace' : dialog === 'shortcuts' ? 'Keyboard shortcuts' : 'Dialog'}</h2>
          <button type="button" className="sl-btn" aria-label="Close" onClick={() => useUiStore.getState().closeDialog()}>
            ✕
          </button>
        </div>
        {dialog === 'search' && <SearchDialog />}
        {dialog === 'shortcuts' && <ShortcutsDialog />}
      </div>
    </div>
  );
}

function SearchDialog() {
  const query = useUiStore((s) => s.searchQuery);
  const setQuery = useUiStore((s) => s.setSearchQuery);
  const deck = useDeckStore((s) => s.deck);
  const [replacement, setReplacement] = useState('');
  const hits = useMemo(() => (deck ? searchDeck(deck, query) : []), [deck, query]);

  const go = (slideId: string, elementId: string | null) => {
    const ui = useUiStore.getState();
    ui.setActiveSlide(slideId);
    if (elementId) ui.select([elementId], 'replace');
    ui.closeDialog();
  };

  return (
    <div className="sl-dialog__body">
      <input
        autoFocus
        className="sl-input"
        value={query}
        placeholder="Search text and notes"
        onChange={(e) => setQuery(e.target.value)}
      />
      <div className="sl-row">
        <input
          className="sl-input"
          value={replacement}
          placeholder="Replace with"
          onChange={(e) => setReplacement(e.target.value)}
        />
        <button
          type="button"
          className="sl-btn"
          disabled={!query}
          onClick={() => actions.elements.replaceText(query, replacement, { scope: 'deck' })}
        >
          Replace all
        </button>
      </div>
      {query && hits.length === 0 && <p className="sl-muted">No matches.</p>}
      <ul className="sl-hits">
        {hits.slice(0, 100).map((h, i) => (
          <li key={i}>
            <button type="button" onClick={() => go(h.slideId, h.elementId)}>
              <strong>
                Slide {h.slideIndex + 1}
                {h.elementId === null ? ' · notes' : ''}
              </strong>
              <span>{h.snippet}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ShortcutsDialog() {
  return (
    <table className="sl-shortcuts">
      <tbody>
        {SHORTCUTS.map((s) => (
          <tr key={s.keys}>
            <td><kbd>{s.keys}</kbd></td>
            <td>{s.action}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
