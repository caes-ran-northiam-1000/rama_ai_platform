import { createText } from '../../core/factories';
import { fillToCss, getBodyText } from '../../core/selectors';
import type { TextElement } from '../../core/types';
import { BodyLayer } from '../shared/richText';
import { boxStyle, strokeCss } from '../shared/style';
import type { ElementDefinition, ElementViewProps } from '../types';
import { TextInspector } from './Inspector';

function TextElementView({ el, theme, interactive, editing, resolveAsset, onCommitText, onEndEdit }: ElementViewProps<TextElement>) {
  return (
    <div
      data-el-id={el.id}
      style={{
        ...boxStyle(el, theme, interactive),
        background: fillToCss(el.fill, theme, resolveAsset),
        border: el.stroke ? strokeCss(el.stroke, theme) : undefined,
        borderRadius: el.cornerRadius,
      }}
    >
      <BodyLayer
        id={el.id}
        body={el.body}
        theme={theme}
        editing={editing}
        box={{ w: el.w, h: el.h }}
        onCommit={onCommitText}
        onEnd={onEndEdit}
      />
    </div>
  );
}

export const textElement: ElementDefinition<TextElement> = {
  type: 'text',
  label: 'Text box',
  icon: 'T',
  View: TextElementView,
  Inspector: TextInspector,
  create: (overrides) => createText(overrides),
  defaultSize: () => ({ w: 640, h: 120 }),
  getText: (el) => getBodyText(el.body),
  isTextEditable: () => true,
};
