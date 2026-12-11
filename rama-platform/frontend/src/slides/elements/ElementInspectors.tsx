import type { ComponentType } from 'react';
import type { ElementType, SlideElement } from '../core/types';
import { getElementDefinition } from './registry';
import type { ElementInspectorProps } from './types';

/** Renders each selected element type's own Inspector panel. */
export function ElementTypeInspectors({ elements }: { elements: readonly SlideElement[] }) {
  const groups = new Map<ElementType, SlideElement[]>();
  for (const el of elements) {
    const list = groups.get(el.type);
    if (list) list.push(el);
    else groups.set(el.type, [el]);
  }
  return (
    <>
      {[...groups].map(([type, els]) => {
        const Panel = getElementDefinition(type).Inspector as unknown as
          | ComponentType<ElementInspectorProps<SlideElement>>
          | undefined;
        return Panel ? <Panel key={type} elements={els} /> : null;
      })}
    </>
  );
}
