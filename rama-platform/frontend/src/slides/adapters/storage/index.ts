export * from './StorageAdapter';
export { createIndexedDbStorage } from './indexedDb';
export type { IndexedDbStorageOptions } from './indexedDb';
export {
  isFileSystemAccessSupported,
  openDeckFile,
  saveDeckToFile,
  getLinkedFileName,
  unlinkDeckFile,
} from './fileSystem';
export type { SaveFileResult } from './fileSystem';
