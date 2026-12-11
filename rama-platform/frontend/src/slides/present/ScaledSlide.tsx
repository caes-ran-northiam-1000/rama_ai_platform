import { memo, useRef } from 'react';
import type { Deck, Slide } from '../core/types';
import { useElementSize } from './hooks';
import { SlidePlayer } from './SlidePlayer';

/** A slide that fills the width of its parent, for previews and thumbnails. */
export const ScaledSlide = memo(function ScaledSlide({
  deck,
  slide,
  step = Infinity,
  className,
}: {
  deck: Deck;
  slide: Slide;
  step?: number;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const { w } = useElementSize(ref);
  const { size, theme } = deck;
  const scale = w > 0 ? w / size.w : 0;

  return (
    <div
      ref={ref}
      className={className}
      style={{ position: 'relative', width: '100%', aspectRatio: `${size.w} / ${size.h}`, overflow: 'hidden', background: '#000' }}
    >
      {scale > 0 && (
        <div style={{ position: 'absolute', left: 0, top: 0, width: size.w, height: size.h, transform: `scale(${scale})`, transformOrigin: '0 0' }}>
          <SlidePlayer slide={slide} theme={theme} size={size} step={step} animate={false} />
        </div>
      )}
    </div>
  );
});
