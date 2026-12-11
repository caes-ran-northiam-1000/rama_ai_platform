import { openDB, type DBSchema, type IDBPDatabase } from 'idb';
import { createDeck as makeDeck, createId, type CreateDeckOptions } from '../../core/factories';
import {
  checkDeckIntegrity,
  deserializeDeckFile,
  repairDeck,
  safeParseDeck,
} from '../../core/schema';
import { CURRENT_SCHEMA_VERSION, type AssetMeta, type Deck, type DeckSummary, type Fill, type Id } from '../../core/types';
import { getAssetUsage } from '../../core/selectors';
import { dataUrlToBlob } from '../blobs';
import {
  StorageError,
  type SlidesStorage,
  type StorageChange,
  type StorageUsage,
} from './StorageAdapter';

export interface IndexedDbStorageOptions {
  dbName?: string;
  /** Raise only when you add stores/indexes below and extend `upgrade`. */
  version?: number;
  /** Notify other tabs through BroadcastChannel. Default true. */
  broadcast?: boolean;
}

interface SummaryRecord extends DeckSummary {
  /** For reference counting asset blobs without loading whole decks. */
  assetIds: Id[];
}

interface AssetRecord {
  id: Id;
  meta: AssetMeta;
  mime: string;
  /** Stored as bytes: more reliable than Blobs across browsers. */
  data: ArrayBuffer;
}

interface SlidesDB extends DBSchema {
  decks: { key: Id; value: Deck; indexes: { 'by-updated': number } };
  summaries: { key: Id; value: SummaryRecord; indexes: { 'by-updated': number } };
  assets: { key: Id; value: AssetRecord };
}

const ORPHAN_GRACE_MS = 60_000;

function summarize(deck: Deck, thumbnail?: string): SummaryRecord {
  return {
    id: deck.id,
    title: deck.title,
    createdAt: deck.createdAt,
    updatedAt: deck.updatedAt,
    slideCount: deck.slides.length,
    assetIds: Object.keys(deck.assets),
    ...(thumbnail ? { thumbnail } : {}),
  };
}

function toPublic(rec: SummaryRecord): DeckSummary {
  const { assetIds: _assetIds, ...summary } = rec;
  return summary;
}

function toStorageError(err: unknown): StorageError {
  if (err instanceof StorageError) return err;
  const name = err instanceof DOMException || err instanceof Error ? err.name : '';
  const message = err instanceof Error ? err.message : 'Storage operation failed.';
  if (name === 'QuotaExceededError') return new StorageError('quota', 'The device is out of storage space.', { cause: err });
  if (name === 'InvalidStateError' || name === 'SecurityError' || name === 'VersionError') {
    return new StorageError('unavailable', 'Local storage is unavailable in this browser context.', { cause: err });
  }
  return new StorageError('unknown', message, { cause: err });
}

export function createIndexedDbStorage(options: IndexedDbStorageOptions = {}): SlidesStorage {
  const dbName = options.dbName ?? 'slides-app';
  const version = options.version ?? 1;
  const listeners = new Set<(c: StorageChange) => void>();

  const channel =
    options.broadcast !== false && typeof BroadcastChannel !== 'undefined'
      ? new BroadcastChannel(`${dbName}:changes`)
      : null;
  if (channel) {
    channel.onmessage = (e: MessageEvent<Omit<StorageChange, 'source'>>) => {
      listeners.forEach((l) => l({ ...e.data, source: 'remote' }));
    };
  }

  const emit = (type: StorageChange['type'], deckId: Id) => {
    listeners.forEach((l) => l({ type, deckId, source: 'local' }));
    try {
      channel?.postMessage({ type, deckId });
    } catch {
      /* channel closed */
    }
  };

  let dbp: Promise<IDBPDatabase<SlidesDB>> | null = null;
  const open = (): Promise<IDBPDatabase<SlidesDB>> => {
    dbp ??= openDB<SlidesDB>(dbName, version, {
      upgrade(db) {
        if (!db.objectStoreNames.contains('decks')) {
          db.createObjectStore('decks', { keyPath: 'id' }).createIndex('by-updated', 'updatedAt');
        }
        if (!db.objectStoreNames.contains('summaries')) {
          db.createObjectStore('summaries', { keyPath: 'id' }).createIndex('by-updated', 'updatedAt');
        }
        if (!db.objectStoreNames.contains('assets')) {
          db.createObjectStore('assets', { keyPath: 'id' });
        }
      },
      blocking() {
        // Another tab wants to upgrade: let go so it can proceed.
        void dbp?.then((d) => d.close());
        dbp = null;
      },
      terminated() {
        dbp = null;
      },
    }).catch((err) => {
      dbp = null;
      throw toStorageError(err);
    });
    return dbp;
  };

  const guard = async <T>(fn: (db: IDBPDatabase<SlidesDB>) => Promise<T>): Promise<T> => {
    try {
      return await fn(await open());
    } catch (err) {
      throw toStorageError(err);
    }
  };

  /** Brings the summaries store back in line with the decks store. */
  async function rebuildSummaries(db: IDBPDatabase<SlidesDB>): Promise<void> {
    const tx = db.transaction(['decks', 'summaries'], 'readwrite');
    const [deckKeys, summaryKeys] = await Promise.all([
      tx.objectStore('decks').getAllKeys(),
      tx.objectStore('summaries').getAllKeys(),
    ]);
    const have = new Set(summaryKeys);
    const want = new Set(deckKeys);
    for (const key of summaryKeys) if (!want.has(key)) await tx.objectStore('summaries').delete(key);
    for (const key of deckKeys) {
      if (have.has(key)) continue;
      const deck = await tx.objectStore('decks').get(key);
      if (deck) await tx.objectStore('summaries').put(summarize(deck));
    }
    await tx.done;
  }

  const storage: SlidesStorage = {
    kind: 'indexeddb',

    listDecks: () =>
      guard(async (db) => {
        const [initialSummaries, count] = await Promise.all([db.getAll('summaries'), db.count('decks')]);
        let summaries = initialSummaries;
        if (summaries.length !== count) {
          await rebuildSummaries(db);
          summaries = await db.getAll('summaries');
        }
        return summaries.sort((a, b) => b.updatedAt - a.updatedAt).map(toPublic);
      }),

    loadDeck: (id) =>
      guard(async (db) => {
        const raw = await db.get('decks', id);
        if (!raw) throw new StorageError('not-found', 'This deck no longer exists on this device.');
        const parsed = safeParseDeck(raw);
        if (!parsed.ok) throw new StorageError('invalid', parsed.error.message, { cause: parsed.error });
        // Persist migrations so they only run once.
        if (raw.schemaVersion !== CURRENT_SCHEMA_VERSION) await storage.saveDeck(parsed.value);
        return parsed.value;
      }),

    saveDeck: (deck) =>
      guard(async (db) => {
        if (!deck.id) throw new StorageError('invalid', 'A deck needs an id to be saved.');
        const tx = db.transaction(['decks', 'summaries'], 'readwrite');
        const prev = await tx.objectStore('summaries').get(deck.id);
        await Promise.all([
          tx.objectStore('decks').put(deck),
          tx.objectStore('summaries').put(summarize(deck, prev?.thumbnail)),
          tx.done,
        ]);
        emit('saved', deck.id);
      }),

    createDeck: async (opts?: CreateDeckOptions) => {
      const deck = makeDeck(opts);
      await storage.saveDeck(deck);
      return deck;
    },

    duplicateDeck: async (id) => {
      const source = await storage.loadDeck(id);
      const now = Date.now();
      // Asset ids are shared; blobs are reference-counted through the summaries.
      const copy: Deck = { ...structuredClone(source), id: createId(), title: `${source.title} (copy)`, createdAt: now, updatedAt: now };
      await storage.saveDeck(copy);
      return copy;
    },

    deleteDeck: (id) =>
      guard(async (db) => {
        const tx = db.transaction(['decks', 'summaries', 'assets'], 'readwrite');
        const summaries = tx.objectStore('summaries');
        const target = await summaries.get(id);
        await tx.objectStore('decks').delete(id);
        await summaries.delete(id);
        if (target) {
          const stillUsed = new Set((await summaries.getAll()).flatMap((s) => s.assetIds));
          for (const assetId of target.assetIds) {
            if (!stillUsed.has(assetId)) await tx.objectStore('assets').delete(assetId);
          }
        }
        await tx.done;
        emit('deleted', id);
      }),

    setThumbnail: (id, dataUrl) =>
      guard(async (db) => {
        const tx = db.transaction('summaries', 'readwrite');
        const rec = await tx.store.get(id);
        if (rec) await tx.store.put({ ...rec, thumbnail: dataUrl });
        await tx.done;
      }),

    putAsset: (meta, blob) =>
      guard(async (db) => {
        const data = await blob.arrayBuffer();
        await db.put('assets', { id: meta.id, meta, mime: blob.type || meta.mime, data });
      }),

    getAssetBlob: (id) =>
      guard(async (db) => {
        const rec = await db.get('assets', id);
        return rec ? new Blob([rec.data], { type: rec.mime }) : null;
      }),

    deleteAsset: (id) => guard((db) => db.delete('assets', id)),

    pruneOrphanAssets: () =>
      guard(async (db) => {
        const tx = db.transaction(['summaries', 'assets'], 'readwrite');
        const used = new Set((await tx.objectStore('summaries').getAll()).flatMap((s) => s.assetIds));
        const now = Date.now();
        let removed = 0;
        let cursor = await tx.objectStore('assets').openCursor();
        while (cursor) {
          const rec = cursor.value;
          if (!used.has(rec.id) && now - rec.meta.createdAt > ORPHAN_GRACE_MS) {
            await cursor.delete();
            removed++;
          }
          cursor = await cursor.continue();
        }
        await tx.done;
        return removed;
      }),

    importJson: async (text) => {
      let parsed: ReturnType<typeof deserializeDeckFile>;
      try {
        parsed = deserializeDeckFile(text);
      } catch (err) {
        throw new StorageError('invalid', err instanceof Error ? err.message : 'Not a valid deck file.', { cause: err });
      }
      const integrity = checkDeckIntegrity(parsed.deck);
      const dangling = integrity.find((issue) => issue.code === 'missing-asset');
      if (dangling) throw new StorageError('invalid', dangling.message);

      let deck = integrity.some((issue) => issue.code === 'duplicate-id') ? repairDeck(parsed.deck) : parsed.deck;
      const exists = await guard((db) => db.getKey('decks', deck.id));
      if (exists !== undefined) deck = { ...deck, id: createId(), title: `${deck.title} (imported)` };

      // Asset ids are global to this IndexedDB database. Never overwrite an existing
      // asset with different bytes: remap the imported id and update every reference.
      const usedAssetIds = new Set(getAssetUsage(deck).keys());
      const assetIdMap = new Map<Id, Id>();
      const assetWrites: Array<{ meta: AssetMeta; blob: Blob }> = [];
      const assets: Record<Id, AssetMeta> = {};
      for (const [assetId, meta] of Object.entries(deck.assets)) {
        const embedded = parsed.embeddedAssets[assetId];
        const blob = embedded ? dataUrlToBlob(embedded.dataUrl) : null;
        const existing = await guard((db) => db.get('assets', assetId));
        let nextId = assetId;

        if (blob && existing) {
          const incoming = new Uint8Array(await blob.arrayBuffer());
          const stored = new Uint8Array(existing.data);
          const identical = incoming.length === stored.length && incoming.every((byte, index) => byte === stored[index]);
          if (!identical) nextId = createId();
        } else if (!blob && !existing && usedAssetIds.has(assetId)) {
          throw new StorageError('invalid', `The deck references image asset "${meta.name}" but the file does not contain its data.`);
        }

        assetIdMap.set(assetId, nextId);
        const nextMeta = { ...meta, id: nextId };
        assets[nextId] = nextMeta;
        if (blob && (!existing || nextId !== assetId)) assetWrites.push({ meta: nextMeta, blob });
      }

      const remapFill = (fill: Fill): Fill =>
        fill.type === 'image' ? { ...fill, assetId: assetIdMap.get(fill.assetId) ?? fill.assetId } : fill;
      deck = {
        ...deck,
        assets,
        slides: deck.slides.map((slide) => ({
          ...slide,
          background: remapFill(slide.background),
          elements: slide.elements.map((element) => {
            if (element.type === 'image') {
              return { ...element, assetId: assetIdMap.get(element.assetId) ?? element.assetId };
            }
            if (element.type === 'text' || element.type === 'shape') {
              return { ...element, fill: remapFill(element.fill) };
            }
            return element;
          }),
        })),
      };

      for (const item of assetWrites) await storage.putAsset(item.meta, item.blob);
      await storage.saveDeck({ ...deck, updatedAt: Date.now() });
      return deck.id;
    },

    subscribe(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },

    async getUsage(): Promise<StorageUsage | null> {
      if (!navigator.storage?.estimate) return null;
      const [est, persisted] = await Promise.all([
        navigator.storage.estimate(),
        navigator.storage.persisted?.() ?? Promise.resolve(false),
      ]);
      return { usage: est.usage ?? 0, quota: est.quota ?? 0, persisted };
    },

    close() {
      listeners.clear();
      channel?.close();
      void dbp?.then((d) => d.close());
      dbp = null;
    },
  };

  return storage;
}
