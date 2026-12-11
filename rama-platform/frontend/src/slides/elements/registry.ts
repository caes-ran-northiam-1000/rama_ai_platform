import type { ElementOf, ElementType, Id, Size, SlideElement } from '../core/types';
import { imageElement } from './image';
import { lineElement } from './line';
import { shapeElement } from './shape';
import { textElement } from './text';
import type { ElementDefinition } from './types';

type DefinitionMap = { [K in ElementType]: ElementDefinition<ElementOf<K>> };

const registry: DefinitionMap = {
  text: textElement,
  shape: shapeElement,
  image: imageElement,
  line: lineElement,
};

export function getElementDefinition<T extends ElementType>(type: T): DefinitionMap[T] {
  return registry[type];
}

export const listElementDefinitions = (): ElementDefinition<SlideElement>[] =>
  Object.values(registry) as unknown as ElementDefinition<SlideElement>[];

/**
 * Replace the definition of an existing type (custom renderer, extra inspector).
 * A brand-new type also needs: the union in core/types.ts and a zod schema in core/schema.ts.
 */
export function registerElement<T extends ElementType>(def: ElementDefinition<ElementOf<T>>): void {
  (registry as unknown as Record<string, unknown>)[def.type] = def;
}

export function createElement<T extends ElementType>(
  type: T,
  overrides?: Partial<Omit<ElementOf<T>, 'type'>>,
): ElementOf<T> {
  return getElementDefinition(type).create(overrides) as ElementOf<T>;
}

export function getDefaultElementSize(type: ElementType, slide: Size): Size {
  return getElementDefinition(type).defaultSize(slide);
}

export function isElementTextEditable(el: SlideElement): boolean {
  const def = getElementDefinition(el.type) as unknown as ElementDefinition<SlideElement>;
  return def.isTextEditable?.(el) ?? false;
}

export function getElementPlainText(el: SlideElement): string {
  const def = getElementDefinition(el.type) as unknown as ElementDefinition<SlideElement>;
  return def.getText?.(el) ?? '';
}

export function getElementAssetIds(el: SlideElement): Id[] {
  const def = getElementDefinition(el.type) as unknown as ElementDefinition<SlideElement>;
  return def.getAssetIds?.(el) ?? [];
}
