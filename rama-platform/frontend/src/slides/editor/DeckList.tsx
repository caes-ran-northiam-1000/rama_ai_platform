import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { SlidesStorage } from '../adapters/storage/StorageAdapter';
import type { DeckSummary, Id } from '../core/types';
import { ContextMenu } from './ContextMenu';
import './deck-list.css';

export interface SlidesDeckListProps {
  storage: SlidesStorage;
  autoCreate?: boolean;
  onOpen: (id: Id) => void;
  onPresent: (id: Id) => void;
  onPresentWithNotes?: (id: Id) => void;
}

type AsyncStatus = 'loading' | 'ready' | 'error';

export function SlidesDeckList({ storage, autoCreate = false, onOpen, onPresent, onPresentWithNotes }: SlidesDeckListProps) {
  const [decks, setDecks] = useState<DeckSummary[]>([]);
  const [status, setStatus] = useState<AsyncStatus>('loading');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<'updated' | 'created' | 'title'>('updated');
  const importRef = useRef<HTMLInputElement>(null);
  const autoCreateHandled = useRef(false);
  const mounted = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const rows = await storage.listDecks();
      if (!mounted.current) return;
      setDecks(rows);
      setStatus('ready');
      setError('');
    } catch (cause) {
      if (!mounted.current) return;
      setStatus('error');
      setError(cause instanceof Error ? cause.message : 'Could not load your decks.');
    }
  }, [storage]);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    const unsubscribe = storage.subscribe((change) => {
      if (change.source === 'remote' || change.source === 'local') void refresh();
    });
    return () => {
      mounted.current = false;
      unsubscribe();
    };
  }, [refresh, storage]);

  useEffect(() => {
    if (!autoCreate || autoCreateHandled.current) return;
    autoCreateHandled.current = true;
    let alive = true;
    setBusy('create');
    storage.createDeck({ title: 'Untitled presentation' })
      .then((deck) => {
        if (alive) onOpen(deck.id);
      })
      .catch((cause: unknown) => {
        if (!alive) return;
        setError(cause instanceof Error ? cause.message : 'Could not create a new deck.');
        setStatus('error');
      })
      .finally(() => {
        if (alive) setBusy(null);
      });
    return () => { alive = false; };
  }, [autoCreate, onOpen, storage]);

  const visibleDecks = useMemo(() => {
    const term = query.trim().toLocaleLowerCase();
    return [...decks]
      .filter((deck) => !term || deck.title.toLocaleLowerCase().includes(term))
      .sort((a, b) => {
        if (sort === 'title') return a.title.localeCompare(b.title);
        return sort === 'created' ? b.createdAt - a.createdAt : b.updatedAt - a.updatedAt;
      });
  }, [decks, query, sort]);

  const createDeck = async () => {
    setBusy('create');
    setError('');
    try {
      const deck = await storage.createDeck({ title: 'Untitled presentation' });
      onOpen(deck.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not create a deck.');
    } finally {
      setBusy(null);
    }
  };

  const duplicateDeck = async (id: Id) => {
    setBusy(id);
    try {
      await storage.duplicateDeck(id);
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not duplicate this deck.');
    } finally {
      setBusy(null);
    }
  };

  const deleteDeck = async (deck: DeckSummary) => {
    const confirmed = window.confirm(`Delete “${deck.title}”? This cannot be undone.`);
    if (!confirmed) return;
    setBusy(deck.id);
    try {
      await storage.deleteDeck(deck.id);
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not delete this deck.');
    } finally {
      setBusy(null);
    }
  };

  const importDeck = async (file: File | undefined) => {
    if (!file) return;
    setBusy('import');
    setError('');
    try {
      const id = await storage.importJson(await file.text());
      onOpen(id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The selected file could not be imported.');
    } finally {
      setBusy(null);
      if (importRef.current) importRef.current.value = '';
    }
  };

  const formatDate = (value: number) => new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(value);

  return (
    <div className="sl-decks">
      <section className="sl-decks__hero">
        <div>
          <p className="sl-decks__eyebrow">Your workspace</p>
          <h2>My Presentations</h2>
          <p className="sl-decks__intro">Create a deck, shape your story, and present from anywhere.</p>
        </div>
        <div className="sl-decks__hero-actions">
          <input
            ref={importRef}
            type="file"
            accept=".deck,.json,application/json"
            hidden
            onChange={(event) => void importDeck(event.currentTarget.files?.[0])}
          />
          <button type="button" className="sl-decks__secondary" onClick={() => importRef.current?.click()} disabled={busy !== null}>
            Import deck
          </button>
          <button type="button" className="sl-decks__primary" onClick={() => void createDeck()} disabled={busy !== null}>
            {busy === 'create' ? 'Creating…' : '＋ New presentation'}
          </button>
        </div>
      </section>

      {error && (
        <div className="sl-decks__error" role="alert">
          <span>{error}</span>
          <button type="button" onClick={() => setError('')} aria-label="Dismiss error">×</button>
        </div>
      )}

      <section className="sl-decks__library" aria-label="Deck library">
        <div className="sl-decks__library-head">
          <div>
            <h3>All decks</h3>
            <span>{decks.length} {decks.length === 1 ? 'presentation' : 'presentations'}</span>
          </div>
          <div className="sl-decks__filters">
            <label className="sl-decks__search">
              <span className="sr-only">Search presentations</span>
              <span aria-hidden="true">⌕</span>
              <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search decks" />
            </label>
            <label className="sl-decks__sort">
              <span className="sr-only">Sort presentations</span>
              <select value={sort} onChange={(event) => setSort(event.target.value as typeof sort)}>
                <option value="updated">Recently updated</option>
                <option value="created">Recently created</option>
                <option value="title">Title</option>
              </select>
            </label>
          </div>
        </div>

        {status === 'loading' && <div className="sl-decks__state" role="status">Loading your decks…</div>}
        {status === 'error' && !decks.length && (
          <div className="sl-decks__state">
            <strong>Could not open your library.</strong>
            <button type="button" className="sl-decks__secondary" onClick={() => void refresh()}>Try again</button>
          </div>
        )}
        {status === 'ready' && visibleDecks.length === 0 && (
          <div className="sl-decks__empty">
            <div className="sl-decks__empty-icon" aria-hidden="true">▤</div>
            <h3>{query ? 'No matching decks' : 'Your next presentation starts here'}</h3>
            <p>{query ? 'Try a different title.' : 'Create your first deck or import an existing .deck file.'}</p>
            {!query && <button type="button" className="sl-decks__primary" onClick={() => void createDeck()}>Create your first deck</button>}
          </div>
        )}

        {visibleDecks.length > 0 && (
          <div className="sl-decks__grid">
            {visibleDecks.map((deck) => (
              <article className="sl-deck-card" key={deck.id}>
                <button type="button" className="sl-deck-card__preview" onClick={() => onOpen(deck.id)} aria-label={`Open ${deck.title}`}>
                  {deck.thumbnail ? (
                    <img src={deck.thumbnail} alt="" loading="lazy" />
                  ) : (
                    <span className="sl-deck-card__placeholder" aria-hidden="true">
                      <span>▤</span>
                      <small>{deck.slideCount} {deck.slideCount === 1 ? 'slide' : 'slides'}</small>
                    </span>
                  )}
                  <span className="sl-deck-card__count">{deck.slideCount} {deck.slideCount === 1 ? 'slide' : 'slides'}</span>
                </button>
                <div className="sl-deck-card__details">
                  <button type="button" className="sl-deck-card__title" onClick={() => onOpen(deck.id)}>{deck.title || 'Untitled presentation'}</button>
                  <p>Updated {formatDate(deck.updatedAt)}</p>
                  <div className="sl-deck-card__actions">
                    <button type="button" className="sl-decks__primary sl-decks__primary--small" onClick={() => onOpen(deck.id)}>Open</button>
                    <button type="button" className="sl-decks__secondary sl-decks__secondary--small" onClick={() => onPresent(deck.id)}>Present</button>
                    <ContextMenu
                      label="•••"
                      className="sl-deck-card__menu"
                      items={[
                        { id: 'duplicate', label: 'Make a copy', onSelect: () => void duplicateDeck(deck.id), disabled: busy !== null },
                        ...(onPresentWithNotes ? [{ id: 'presenter', label: 'Presenter console', onSelect: () => onPresentWithNotes(deck.id), disabled: busy !== null }] : []),
                        { id: 'delete', label: 'Delete deck', destructive: true, onSelect: () => void deleteDeck(deck), disabled: busy !== null, separatorBefore: true },
                      ]}
                    />
                  </div>
                </div>
                {busy === deck.id && <div className="sl-deck-card__busy" role="status">Working…</div>}
              </article>
            ))}
          </div>
        )}
      </section>
      <footer className="sl-decks__footer">Your decks are stored on this device. Export a .deck file to move them elsewhere.</footer>
    </div>
  );
}
