import type { TextElement } from '../../core/types';
import { TextBodyOptions } from '../shared/TextBodyOptions';
import type { ElementInspectorProps } from '../types';

export function TextInspector({ elements }: ElementInspectorProps<TextElement>) {
  return <TextBodyOptions elements={elements} />;
}
