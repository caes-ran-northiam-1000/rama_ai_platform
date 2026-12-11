import type { CreateDeckOptions } from '../../core/factories';
import type { AssetMeta, Deck, DeckSummary, Id } from '../../core/types';

export type StorageErrorCode = 'not-found' | 'quota' | 'invalid' | 'unavailable' | 'unknown';

export class StorageError extends Error {
  readonly code: StorageErrorCode;
  constructor(code: StorageErrorCode, message: string, options?: { cause?: unknown }) {
    super(message, options);
    this.name = 'StorageError';
    this.code = code;
  }
}

export interface StorageChange {
  type: 'saved' | 'deleted';
  deckId: Id;
  /** 'remote' = another tab or window changed it */
  source: 'local' | 'remote';
}

export interface StorageUsage {
  usage: number;
  quota: number;
  persisted: boolean;
}

/**
 * The only thing the editor, presenter and shell know about persistence.
 * Implement it over REST, Firebase, etc. and nothing else changes.
 */
export interface SlidesStorage {
  readonly kind: string;

  /** Newest first. */
  listDecks(): Promise<DeckSummary[]>;
  /** Migrates and validates. Throws StorageError('not-found' | 'invalid'). */
  loadDeck(id: Id): Promise<Deck>;
  saveDeck(deck: Deck): Promise<void>;
  createDeck(options?: CreateDeckOptions): Promise<Deck>;
  duplicateDeck(id: Id): Promise<Deck>;
  /** Also deletes asset blobs that no other deck references. */
  deleteDeck(id: Id): Promise<void>;
  setThumbnail(id: Id, dataUrl: string): Promise<void>;

  putAsset(meta: AssetMeta, blob: Blob): Promise<void>;
  getAssetBlob(id: Id): Promise<Blob | null>;
  deleteAsset(id: Id): Promise<void>;
  /** Deletes blobs no deck references (ignores assets newer than a minute). Returns the count. */
  pruneOrphanAssets(): Promise<number>;

  /** Parses a .deck / deck JSON string, stores it (new id if the id exists) and returns the deck id. */
  importJson(text: string): Promise<Id>;

  subscribe(listener: (change: StorageChange) => void): () => void;
  getUsage(): Promise<StorageUsage | null>;
  close(): void;
}
