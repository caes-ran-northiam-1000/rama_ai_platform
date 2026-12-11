/** Public API for the portable slides editor module. Host apps import only here. */
export * from './core/types';
export * from './core/schema';
export * from './core/factories';
export * from './core/geometry';
export * from './core/history';
export * from './core/selectors';
export * from './store';
export * from './elements';
export * from './themes';
export * from './present';
export * from './adapters';
export { SlidesEditor } from './editor/EditorLayout';
export type { SlidesEditorProps } from './editor/EditorLayout';
export { SlidesDeckList } from './editor/DeckList';
export type { SlidesDeckListProps } from './editor/DeckList';
