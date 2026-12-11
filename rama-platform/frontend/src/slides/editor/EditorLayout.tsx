import { useCallback, useEffect, useMemo, useState } from 'react';
import './editor.css';
import { createAssetMeta, createId } from '../core/factories';
import { serializeDeck, type EmbeddedAsset } from '../core/schema';
import { getSlideTitle } from '../core/selectors';
import type { Deck, Id } from '../core/types';
import type { SlidesStorage } from '../adapters/storage/StorageAdapter';
import { createThumbnail } from '../adapters';
import { actions, requireDeck, useActiveSlide, useActiveSlideIndex, useDeck, useDeckStore, useScale, useUiStore } from '../store';
import { assetCache } from './assetCache';
import { EditorContext, useEditorContext, type EditorContextValue, type EditorFeatures, type SaveStatus } from './EditorContext';
import { SlideCanvas } from './Canvas/SlideCanvas';
import { Dialogs } from './Dialogs';
import { SlideList } from './SlideList/SlideList';
import { Inspector } from './Inspector/Inspector';
import { Toolbar } from './Toolbar/Toolbar';
import { useAssetLoader } from './hooks/useAssetLoader';
import { useAutosave } from './hooks/useAutosave';
import { useShortcuts } from './hooks/useShortcuts';

/* ───────────── public API ───────────── */

export interface SlidesEditorProps {
  deckId: Id;
  storage: SlidesStorage;
  autosaveMs?: number;
  features?: Partial<EditorFeatures>;
  onExit?: () => void;
  onPresent?: (slideIndex: number) => void;
  onOpenDeck?: (deckId: Id) => void;
}

type LoadState = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready' };

export function SlidesEditor({ deckId, storage, autosaveMs = 800, features, onExit, onPresent, onOpenDeck }: SlidesEditorProps) {
  const [load, setLoad] = useState<LoadState>({ status: 'loading' });

  useEffect(() => {
    let alive = true;
    setLoad({ status: 'loading' });
    storage
      .loadDeck(deckId)
      .then((deck) => {
        if (!alive) return;
        useDeckStore.getState().load(deck);
        setLoad({ status: 'ready' });
      })
      .catch((err: unknown) => {
        if (alive) setLoad({ status: 'error', message: err instanceof Error ? err.message : 'Could not open this deck.' });
      });
    return () => {
      alive = false;
    };
  }, [deckId, storage]);

  useEffect(
    () => () => {
      useDeckStore.getState().unload();
      assetCache.clear();
    },
    [],
  );

  if (load.status === 'loading') {
    return <div className="sl-screen" role="status">Opening deck…</div>;
  }
  if (load.status === 'error') {
    return (
      <div className="sl-screen" role="alert">
        <h2>Couldn't open this deck</h2>
        <p>{load.message}</p>
        {onExit && <button type="button" className="sl-btn" onClick={onExit}>Back to decks</button>}
      </div>
    );
  }
  return (
    <EditorShell
      key={deckId}
      storage={storage}
      autosaveMs={autosaveMs}
      features={features}
      onExit={onExit}
      onPresent={onPresent}
      onOpenDeck={onOpenDeck}
    />
  );
}

/* ───────────── helpers ───────────── */

async function readImageSize(file: Blob): Promise<{ w: number; h: number }> {
  try {
    const bmp = await createImageBitmap(file);
    const size = { w: bmp.width, h: bmp.height };
    bmp.close();
    return size;
  } catch {
    return { w: 640, h: 400 };
  }
}

async function insertImageFile(storage: SlidesStorage, file: File): Promise<void> {
  if (!file.type.startsWith('image/')) throw new Error('Only image files can be inserted.');
  const dims = await readImageSize(file);
  const id = createId();
  const meta = createAssetMeta({
    id,
    name: file.name,
    mime: file.type,
    bytes: file.size,
    width: dims.w,
    height: dims.h,
  });
  await storage.putAsset(meta, file);
  assetCache.set(id, URL.createObjectURL(file));
  actions.deck.addAsset(meta);
  actions.elements.addImage(id);
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.onerror = () => reject(r.error);
    r.readAsDataURL(blob);
  });
}

function download(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function exportDeckJson(storage: SlidesStorage): Promise<void> {
  const deck: Deck = requireDeck();
  const embeddedAssets: Record<Id, EmbeddedAsset> = {};
  for (const id of Object.keys(deck.assets)) {
    const blob = await storage.getAssetBlob(id);
    if (blob) embeddedAssets[id] = { mime: blob.type || deck.assets[id]!.mime, dataUrl: await blobToDataUrl(blob) };
  }
  const json = serializeDeck(deck, { pretty: true, embeddedAssets });
  const name = (deck.title || 'presentation').replace(/[^\w\- ]+/g, '').trim() || 'presentation';
  download(new Blob([json], { type: 'application/json' }), `${name}.deck`);
}

/* ───────────── shell ───────────── */

interface ShellProps {
  storage: SlidesStorage;
  autosaveMs: number;
  features?: Partial<EditorFeatures>;
  onExit?: () => void;
  onPresent?: (slideIndex: number) => void;
  onOpenDeck?: (deckId: Id) => void;
}

function EditorShell({ storage, autosaveMs, features, onExit, onPresent, onOpenDeck }: ShellProps) {
  const deck = useDeck();
  const leftOpen = useUiStore((s) => s.leftPanelOpen);
  const rightOpen = useUiStore((s) => s.rightPanelOpen);
  const notesOpen = useUiStore((s) => s.notesOpen);

  const { status, flush } = useAutosave(storage, autosaveMs);

  useEffect(() => {
    if (status === 'dirty' || status === 'saving' || status === 'error') return;
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      const current = useDeckStore.getState().deck;
      if (!current) return;
      try {
        const thumbnail = await createThumbnail(current, (id) => storage.getAssetBlob(id));
        if (!cancelled && thumbnail) await storage.setThumbnail(current.id, thumbnail);
      } catch (error) {
        console.warn('[thumbnail] preview generation failed', error);
      }
    }, 450);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [deck?.updatedAt, status, storage]);
  useAssetLoader(storage);
  useShortcuts({
    onSave: () => void flush(),
    onPresent: (i) => onPresent?.(i),
  });

  const feats = useMemo<EditorFeatures>(
    () => ({
      exportPptx: features?.exportPptx ?? false,
      exportPdf: features?.exportPdf ?? false,
      fileSystemAccess: features?.fileSystemAccess ?? false,
    }),
    [features?.exportPptx, features?.exportPdf, features?.fileSystemAccess],
  );

  const present = useCallback((i: number) => onPresent?.(i), [onPresent]);
  const exit = useCallback(() => onExit?.(), [onExit]);

  const ctx = useMemo<EditorContextValue>(
    () => ({
      storage,
      features: feats,
      saveStatus: status as SaveStatus,
      saveNow: () => flush(),
      insertImage: (file) => insertImageFile(storage, file),
      exportJson: () => exportDeckJson(storage),
      present,
      exit,
      openDeck: (id) => onOpenDeck?.(id),
    }),
    [storage, feats, status, flush, present, exit, onOpenDeck],
  );

  useEffect(() => {
    const onDrop = (e: DragEvent) => {
      const file = [...(e.dataTransfer?.files ?? [])].find((f) => f.type.startsWith('image/'));
      if (file) {
        e.preventDefault();
        void insertImageFile(storage, file);
      }
    };
    const onDragOver = (e: DragEvent) => {
      if (e.dataTransfer?.types.includes('Files')) e.preventDefault();
    };
    window.addEventListener('drop', onDrop);
    window.addEventListener('dragover', onDragOver);
    return () => {
      window.removeEventListener('drop', onDrop);
      window.removeEventListener('dragover', onDragOver);
    };
  }, [storage]);

  if (!deck) return null;

  return (
    <EditorContext.Provider value={ctx}>
      <div className="sl-editor">
        <Toolbar />
        <div className="sl-editor__body" data-left={leftOpen} data-right={rightOpen}>
          {leftOpen && (
            <aside className="sl-editor__left">
              <SlideList />
            </aside>
          )}
          <div className="sl-editor__center">
            <SlideCanvas />
            {notesOpen && <NotesPanel />}
          </div>
          {rightOpen && (
            <aside className="sl-editor__right">
              <Inspector />
            </aside>
          )}
        </div>
        <StatusBar />
        <Dialogs />
      </div>
    </EditorContext.Provider>
  );
}

function NotesPanel() {
  const slide = useActiveSlide();
  if (!slide) return null;
  return (
    <section className="sl-notes" aria-label="Speaker notes">
      <label htmlFor="sl-notes-input">Speaker notes</label>
      <textarea
        id="sl-notes-input"
        rows={3}
        value={slide.notes}
        onChange={(e) => actions.slides.setSlideNotes(e.target.value, slide.id)}
        onBlur={() => useDeckStore.getState().seal()}
      />
    </section>
  );
}

function StatusBar() {
  const deck = useDeck();
  const index = useActiveSlideIndex();
  const slide = useActiveSlide();
  const scale = useScale();
  const selCount = useUiStore((s) => s.selectedIds.length);
  const label: Record<SaveStatus, string> = {
    idle: 'Saved',
    dirty: 'Unsaved',
    saving: 'Saving…',
    saved: 'Saved',
    error: 'Save failed',
  };
  // Consumed from context to keep the bar in sync with autosave.
  const saveStatus = useEditorContext().saveStatus;

  if (!deck) return null;
  return (
    <footer className="sl-status">
      <span>
        Slide {index + 1} of {deck.slides.length}
        {slide ? ` · ${getSlideTitle(slide, index)}` : ''}
      </span>
      <span>{selCount ? `${selCount} selected` : `${slide?.elements.length ?? 0} objects`}</span>
      <span>{Math.round(scale * 100)}%</span>
      <span className={`sl-save sl-save--${saveStatus}`}>{label[saveStatus]}</span>
    </footer>
  );
}
