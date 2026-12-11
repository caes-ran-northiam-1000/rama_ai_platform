import { memo, type ComponentType } from 'react';
import type { Id, SlideElement, TextBody, Theme } from '../core/types';
import { useAssetResolver } from '../editor/assetCache';
import { getElementDefinition } from './registry';
import type { ElementViewProps } from './types';
import { safeLinkHref } from './shared/safeLink';

export interface ElementRendererProps {
  el: SlideElement;
  theme: Theme;
  /** true in the editor and thumbnails: dims hidden elements instead of omitting them */
  interactive?: boolean;
  editing?: boolean;
  onCommitText?: (id: Id, body: TextBody) => void;
  onEndEdit?: () => void;
}

function ElementRendererBase({ el, theme, interactive = false, editing = false, onCommitText, onEndEdit }: ElementRendererProps) {
  const resolveAsset = useAssetResolver();
  const View = getElementDefinition(el.type).View as unknown as ComponentType<ElementViewProps>;
  const link = interactive ? undefined : safeLinkHref(el.link);
  return (
    <>
      <View
        el={el}
        theme={theme}
        interactive={interactive}
        editing={editing}
        resolveAsset={resolveAsset}
        onCommitText={onCommitText}
        onEndEdit={onEndEdit}
      />
      {link && (
        <a
          href={link}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={el.name || el.altText || 'Open linked content'}
          title={el.name || 'Open link'}
          onClick={(event) => event.stopPropagation()}
          style={{
            position: 'absolute',
            left: el.x,
            top: el.y,
            width: el.w,
            height: el.h,
            transform: `rotate(${el.rotation}deg) scale(${el.flipX ? -1 : 1}, ${el.flipY ? -1 : 1})`,
            transformOrigin: '50% 50%',
            opacity: 0,
            pointerEvents: 'auto',
            cursor: 'pointer',
            zIndex: 2,
          }}
        />
      )}
    </>
  );
}

export const ElementRenderer = memo(ElementRendererBase);
