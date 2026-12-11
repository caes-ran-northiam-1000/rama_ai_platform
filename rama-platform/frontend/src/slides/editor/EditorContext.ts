import { createContext, useContext } from 'react';
import type { SlidesStorage } from '../adapters/storage/StorageAdapter';
import type { Id } from '../core/types';

export type SaveStatus = 'idle' | 'dirty' | 'saving' | 'saved' | 'error';

export interface EditorFeatures {
  exportPptx: boolean;
  exportPdf: boolean;
  fileSystemAccess: boolean;
}

export interface EditorContextValue {
  storage: SlidesStorage;
  features: EditorFeatures;
  saveStatus: SaveStatus;
  saveNow: () => Promise<void>;
  insertImage: (file: File) => Promise<void>;
  exportJson: () => Promise<void>;
  present: (slideIndex: number) => void;
  exit: () => void;
  openDeck: (deckId: Id) => void;
}

export const EditorContext = createContext<EditorContextValue | null>(null);

export function useEditorContext(): EditorContextValue {
  const ctx = useContext(EditorContext);
  if (!ctx) throw new Error('useEditorContext must be used inside <SlidesEditor>.');
  return ctx;
}
