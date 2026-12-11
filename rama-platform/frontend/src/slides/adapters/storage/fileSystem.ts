import { openDB } from 'idb';
import type { Deck, Id } from '../../core/types';
import { downloadBlob, sanitizeFilename } from '../blobs';
import { serializeDeckWithAssets } from '../export/json';
import type { SlidesStorage } from './StorageAdapter';

/* Minimal typings: the File System Access API isn't in every TS lib version. */
interface WritableLike {
  write(data: Blob | string): Promise<void>;
  close(): Promise<void>;
}
interface FileHandleLike {
  kind: 'file';
  name: string;
  getFile(): Promise<File>;
  createWritable(): Promise<WritableLike>;
  queryPermission?(d: { mode: 'read' | 'readwrite' }): Promise<PermissionState>;
  requestPermission?(d: { mode: 'read' | 'readwrite' }): Promise<PermissionState>;
}
interface PickerWindow {
  showOpenFilePicker?: (o: unknown) => Promise<FileHandleLike[]>;
  showSaveFilePicker?: (o: unknown) => Promise<FileHandleLike>;
}

const picker = (): PickerWindow => window as unknown as PickerWindow;
const FILE_TYPES = [{ description: 'Slides deck', accept: { 'application/json': ['.deck', '.json'] } }];

export const isFileSystemAccessSupported = (): boolean =>
  typeof window !== 'undefined' && 'showSaveFilePicker' in window && 'showOpenFilePicker' in window;

/* ───────────── remembered handles ───────────── */

const handleDb = () =>
  openDB('slides-file-handles', 1, {
    upgrade(db) {
      db.createObjectStore('handles');
    },
  });

async function rememberHandle(deckId: Id, handle: FileHandleLike): Promise<void> {
  try {
    await (await handleDb()).put('handles', handle, deckId);
  } catch {
    /* private mode: saving still works, it just asks again next time */
  }
}

async function recallHandle(deckId: Id): Promise<FileHandleLike | null> {
  try {
    return ((await (await handleDb()).get('handles', deckId)) as FileHandleLike | undefined) ?? null;
  } catch {
    return null;
  }
}

export async function unlinkDeckFile(deckId: Id): Promise<void> {
  try {
    await (await handleDb()).delete('handles', deckId);
  } catch {
    /* ignore */
  }
}

/** Name of the file this deck is linked to, if any. */
export async function getLinkedFileName(deckId: Id): Promise<string | null> {
  return (await recallHandle(deckId))?.name ?? null;
}

async function ensureWritable(handle: FileHandleLike): Promise<boolean> {
  const opts = { mode: 'readwrite' as const };
  if (!handle.queryPermission) return true;
  if ((await handle.queryPermission(opts)) === 'granted') return true;
  return (await handle.requestPermission?.(opts)) === 'granted';
}

const isAbort = (e: unknown): boolean => e instanceof DOMException && e.name === 'AbortError';

/* ───────────── open ───────────── */

function pickWithInput(): Promise<File | null> {
  return new Promise((resolve) => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.deck,.json,application/json';
    input.onchange = () => resolve(input.files?.[0] ?? null);
    input.oncancel = () => resolve(null);
    input.click();
  });
}

/** Lets the user pick a .deck file, imports it and links the file for later "Save". Null if cancelled. */
export async function openDeckFile(storage: SlidesStorage): Promise<{ deckId: Id; fileName: string } | null> {
  let file: File | null;
  let handle: FileHandleLike | null = null;
  if (isFileSystemAccessSupported()) {
    try {
      handle = (await picker().showOpenFilePicker!({ types: FILE_TYPES, multiple: false }))[0] ?? null;
      file = handle ? await handle.getFile() : null;
    } catch (e) {
      if (isAbort(e)) return null;
      throw e;
    }
  } else {
    file = await pickWithInput();
  }
  if (!file) return null;
  const deckId = await storage.importJson(await file.text());
  if (handle) await rememberHandle(deckId, handle);
  return { deckId, fileName: file.name };
}

/* ───────────── save ───────────── */

export type SaveFileResult = 'saved' | 'downloaded' | 'cancelled';

/**
 * Writes the deck (with embedded images) to its linked file. Prompts for a location the
 * first time or when `saveAs` is set. Without the File System Access API it downloads.
 */
export async function saveDeckToFile(
  storage: SlidesStorage,
  deck: Deck,
  opts: { saveAs?: boolean } = {},
): Promise<SaveFileResult> {
  const json = await serializeDeckWithAssets(deck, (id) => storage.getAssetBlob(id), { pretty: false });
  const filename = `${sanitizeFilename(deck.title)}.deck`;

  if (!isFileSystemAccessSupported()) {
    downloadBlob(new Blob([json], { type: 'application/json' }), filename);
    return 'downloaded';
  }

  let handle = opts.saveAs ? null : await recallHandle(deck.id);
  if (handle && !(await ensureWritable(handle))) handle = null;

  if (!handle) {
    try {
      handle = await picker().showSaveFilePicker!({ suggestedName: filename, types: FILE_TYPES });
    } catch (e) {
      if (isAbort(e)) return 'cancelled';
      throw e;
    }
    await rememberHandle(deck.id, handle);
  }

  const writable = await handle.createWritable();
  try {
    await writable.write(json);
  } finally {
    await writable.close();
  }
  return 'saved';
}
