import type { CSSProperties } from 'react';
import type { ResizeHandle } from '../../core/geometry';
import type { Rect } from '../../core/types';
import type { PointerLike } from '../hooks/usePointerDrag';

export interface SelectionBoxProps {
  rect: Rect;
  rotation: number;
  /** Current view scale. Handles keep a constant on-screen size. */
  scale: number;
  handles: boolean;
  rotatable: boolean;
  onResizeStart: (handle: ResizeHandle, e: PointerLike) => void;
  onRotateStart: (e: PointerLike) => void;
}

const HANDLES: ResizeHandle[] = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];

const POS: Record<ResizeHandle, CSSProperties> = {
  nw: { left: 0, top: 0 },
  n: { left: '50%', top: 0 },
  ne: { left: '100%', top: 0 },
  e: { left: '100%', top: '50%' },
  se: { left: '100%', top: '100%' },
  s: { left: '50%', top: '100%' },
  sw: { left: 0, top: '100%' },
  w: { left: 0, top: '50%' },
};

const CURSOR: Record<ResizeHandle, string> = {
  n: 'ns-resize', s: 'ns-resize', e: 'ew-resize', w: 'ew-resize',
  ne: 'nesw-resize', sw: 'nesw-resize', nw: 'nwse-resize', se: 'nwse-resize',
};

export function SelectionBox({
  rect,
  rotation,
  scale,
  handles,
  rotatable,
  onResizeStart,
  onRotateStart,
}: SelectionBoxProps) {
  const hs = 10 / scale;
  const line = 1.5 / scale;
  const rotOffset = -28 / scale;

  return (
    <div
      className="sl-selbox"
      style={{
        position: 'absolute',
        left: rect.x,
        top: rect.y,
        width: rect.w,
        height: rect.h,
        transform: `rotate(${rotation}deg)`,
        transformOrigin: '50% 50%',
        outline: `${line}px solid var(--sl-accent)`,
        pointerEvents: 'none',
      }}
    >
      {rotatable && (
        <>
          <div
            style={{
              position: 'absolute',
              left: '50%',
              top: rotOffset,
              width: 1 / scale,
              height: -rotOffset,
              background: 'var(--sl-accent)',
              transform: 'translateX(-50%)',
            }}
          />
          <div
            data-rotate-handle
            role="slider"
            aria-label="Rotate"
            onPointerDown={(e) => {
              e.stopPropagation();
              onRotateStart(e);
            }}
            style={{
              position: 'absolute',
              left: '50%',
              top: rotOffset,
              width: hs * 1.2,
              height: hs * 1.2,
              transform: 'translate(-50%, -50%)',
              borderRadius: '50%',
              background: '#fff',
              border: `${line}px solid var(--sl-accent)`,
              cursor: 'grab',
              pointerEvents: 'auto',
            }}
          />
        </>
      )}

      {handles &&
        HANDLES.map((h) => (
          <div
            key={h}
            data-handle={h}
            onPointerDown={(e) => {
              e.stopPropagation();
              onResizeStart(h, e);
            }}
            style={{
              ...POS[h],
              position: 'absolute',
              width: hs,
              height: hs,
              transform: 'translate(-50%, -50%)',
              background: '#fff',
              border: `${line}px solid var(--sl-accent)`,
              borderRadius: 2 / scale,
              cursor: CURSOR[h],
              pointerEvents: 'auto',
            }}
          />
        ))}
    </div>
  );
}
