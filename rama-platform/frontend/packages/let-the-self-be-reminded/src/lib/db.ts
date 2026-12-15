import type { List } from '../features/lists/types';
import type { Reminder } from '../features/reminders/types';

const DB_NAME = 'let-the-self-be-reminded';
const DB_VERSION = 1;
const STORE_NAME = 'kv';
const SNAPSHOT_KEY = 'snapshot';

export const SNAPSHOT_VERSION = 2;

export interface Snapshot {
  version: number;
  lists: List[];
  reminders: Reminder[];
  sync?: {
    deletedLists: Record<string, string>;
    deletedReminders: Record<string, string>;
  };
}

let dbPromise: Promise<IDBDatabase> | null = null;

/** IndexedDB is unavailable in some private modes and in test environments. */
export function isStorageAvailable(): boolean {
  return typeof indexedDB !== 'undefined';
}

function openDb(): Promise<IDBDatabase> {
  if (!dbPromise) {
    dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          db.createObjectStore(STORE_NAME);
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => {
        dbPromise = null;
        reject(request.error);
      };
    });
  }
  return dbPromise;
}

function run<T>(
  mode: IDBTransactionMode,
  action: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  return openDb().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const tx = db.transaction(STORE_NAME, mode);
        const request = action(tx.objectStore(STORE_NAME));
        tx.oncomplete = () => resolve(request.result);
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error ?? new Error('Transaction aborted'));
      }),
  );
}

function migrateSnapshot(value: unknown): Snapshot | null {
  if (typeof value !== 'object' || value === null) return null;
  const candidate = value as Partial<Snapshot>;
  if ((candidate.version !== 1 && candidate.version !== SNAPSHOT_VERSION) ||
      !Array.isArray(candidate.lists) || !Array.isArray(candidate.reminders)) return null;
  return {
    version: SNAPSHOT_VERSION,
    lists: candidate.lists,
    reminders: candidate.reminders,
    sync: candidate.sync ?? { deletedLists: {}, deletedReminders: {} },
  };
}

/** Reads the saved snapshot, or null if nothing is saved or storage is unavailable. */
export async function readSnapshot(key = SNAPSHOT_KEY): Promise<Snapshot | null> {
  if (!isStorageAvailable()) return null;
  const value: unknown = await run('readonly', (store) => store.get(key));
  const snapshot = migrateSnapshot(value);
  if (snapshot && (value as { version?: number }).version !== SNAPSHOT_VERSION) {
    await writeSnapshot(snapshot, key);
  }
  return snapshot;
}

/** Writes the full snapshot. Resolves immediately when storage is unavailable. */
export async function writeSnapshot(snapshot: Snapshot, key = SNAPSHOT_KEY): Promise<void> {
  if (!isStorageAvailable()) return;
  await run('readwrite', (store) => store.put(snapshot, key));
}
