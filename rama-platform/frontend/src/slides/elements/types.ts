import type { ComponentType } from 'react';
import type { Id, Size, SlideElement, TextBody, Theme } from '../core/types';

export interface ElementViewProps<T extends SlideElement = SlideElement> {
  el: T;
  theme: Theme;
  /** Editor and thumbnails: hidden elements are dimmed instead of omitted. */
  interactive: boolean;
  editing: boolean;
  resolveAsset: (id: Id) => string | undefined;
  onCommitText?: (id: Id, body: TextBody) => void;
  onEndEdit?: () => void;
}

export interface ElementInspectorProps<T extends SlideElement = SlideElement> {
  /** Every selected element of this type (never empty). */
  elements: readonly T[];
}

export interface ElementDefinition<T extends SlideElement = SlideElement> {
  type: T['type'];
  label: string;
  icon: string;
  View: ComponentType<ElementViewProps<T>>;
  Inspector?: ComponentType<ElementInspectorProps<T>>;
  /** Factory with defaults. Overrides win. */
  create: (overrides?: Partial<Omit<T, 'type'>>) => T;
  defaultSize: (slide: Size) => Size;
  /** Resize keeps aspect ratio by default (images). */
  keepAspect?: boolean;
  getText?: (el: T) => string;
  isTextEditable?: (el: T) => boolean;
  getAssetIds?: (el: T) => Id[];
}
