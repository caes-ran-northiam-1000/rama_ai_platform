import { memo } from 'react';
import { fillToCss } from '../../core/selectors';
import type { Id, Size, Slide, TextBody, Theme } from '../../core/types';
import { useAssetResolver } from '../assetCache';
import { ElementRenderer } from './ElementRenderer';

export interface SlideStageProps {
  slide: Slide;
  theme: Theme;
  size: Size;
  interactive?: boolean;
  editingId?: Id | null;
  onCommitText?: (id: Id, body: TextBody) => void;
  onEndEdit?: () => void;
}

/**
 * One slide at logical size, positioned at (0, 0) of its parent. The canvas and the
 * thumbnails both render through this component, so they always match.
 */
export const SlideStage = memo(function SlideStage({
  slide,
  theme,
  size,
  interactive = false,
  editingId = null,
  onCommitText,
  onEndEdit,
}: SlideStageProps) {
  const resolve = useAssetResolver();
  return (
    <div
      data-slide-id={slide.id}
      style={{
        position: 'absolute',
        left: 0,
        top: 0,
        width: size.w,
        height: size.h,
        overflow: 'hidden',
        background: fillToCss(slide.background, theme, resolve),
      }}
    >
      {slide.elements.map((el) =>
        interactive || !el.hidden ? (
          <ElementRenderer
            key={el.id}
            el={el}
            theme={theme}
            interactive={interactive}
            editing={editingId === el.id}
            onCommitText={onCommitText}
            onEndEdit={onEndEdit}
          />
        ) : null,
      )}
    </div>
  );
});
