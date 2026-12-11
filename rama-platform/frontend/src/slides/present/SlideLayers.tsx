import { useLayoutEffect, useRef, useState } from 'react';
import type { Deck, Direction, SlideTransition, TransitionType } from '../core/types';
import { SlidePlayer } from './SlidePlayer';

interface Layer { key: number; index: number }

/** Where the incoming slide starts, in % of its size, for a given direction of travel. */
const START: Record<Direction, [number, number]> = {
  left: [100, 0],
  right: [-100, 0],
  up: [0, 100],
  down: [0, -100],
};
const OPPOSITE: Record<Direction, Direction> = { left: 'right', right: 'left', up: 'down', down: 'up' };

interface Frames { in: Keyframe[]; out?: Keyframe[]; half?: boolean }

function transitionFrames(type: TransitionType, travel: Direction): Frames {
  const [x, y] = START[travel];
  const tr = (a: number, b: number) => `translate(${a}%, ${b}%)`;
  switch (type) {
    case 'fade':
      return { in: [{ opacity: 0 }, { opacity: 1 }], out: [{ opacity: 1 }, { opacity: 0 }] };
    case 'slide':
      return { in: [{ transform: tr(x, y) }, { transform: tr(0, 0) }] };
    case 'push':
      return {
        in: [{ transform: tr(x, y) }, { transform: tr(0, 0) }],
        out: [{ transform: tr(0, 0) }, { transform: tr(-x, -y) }],
      };
    case 'zoom':
      return {
        in: [{ opacity: 0, transform: 'scale(0.7)' }, { opacity: 1, transform: 'scale(1)' }],
        out: [{ opacity: 1, transform: 'scale(1)' }, { opacity: 0, transform: 'scale(1.15)' }],
      };
    case 'flip': {
      const axis = travel === 'up' || travel === 'down' ? 'rotateX' : 'rotateY';
      const sign = x + y > 0 ? 1 : -1;
      return {
        in: [{ transform: `${axis}(${90 * sign}deg)` }, { transform: `${axis}(0deg)` }],
        out: [{ transform: `${axis}(0deg)` }, { transform: `${axis}(${-90 * sign}deg)` }],
        half: true,
      };
    }
    default:
      return { in: [] };
  }
}

export interface SlideLayersProps {
  deck: Deck;
  /** Deck slide index to display */
  index: number;
  step: number;
  direction: 1 | -1;
  scale: number;
  reduceMotion: boolean;
}

/** Shows one slide and cross-animates to the next one when `index` changes. */
export function SlideLayers({ deck, index, step, direction, scale, reduceMotion }: SlideLayersProps) {
  const [layers, setLayers] = useState<Layer[]>(() => [{ key: 0, index }]);
  const counter = useRef(0);
  const shown = useRef(index);
  const pending = useRef<{ key: number; transition: SlideTransition; dir: 1 | -1 } | null>(null);
  const nodes = useRef(new Map<number, HTMLDivElement>());
  const { size, theme } = deck;

  useLayoutEffect(() => {
    if (shown.current === index) return;
    shown.current = index;
    const incoming = deck.slides[index];
    if (!incoming) return;
    const t = incoming.transition;
    const key = ++counter.current;
    if (reduceMotion || t.type === 'none' || t.durationMs <= 0) {
      setLayers([{ key, index }]);
      return;
    }
    pending.current = { key, transition: t, dir: direction };
    setLayers((prev) => [...prev.slice(-1), { key, index }]);
  }, [index, deck, direction, reduceMotion]);

  useLayoutEffect(() => {
    const p = pending.current;
    if (!p || layers.length < 2) return;
    pending.current = null;

    const inNode = nodes.current.get(p.key);
    const outNode = nodes.current.get(layers[0]!.key);
    if (!inNode) return;

    const base = p.transition.direction ?? 'left';
    const travel = p.dir === 1 ? base : OPPOSITE[base];
    const frames = transitionFrames(p.transition.type, travel);
    const d = p.transition.durationMs;
    const common = { easing: 'cubic-bezier(.4, 0, .2, 1)', fill: 'both' as FillMode };

    const anims: Animation[] = [
      inNode.animate(frames.in, { ...common, duration: frames.half ? d / 2 : d, delay: frames.half ? d / 2 : 0 }),
    ];
    if (frames.out && outNode) anims.push(outNode.animate(frames.out, { ...common, duration: frames.half ? d / 2 : d }));

    void Promise.allSettled(anims.map((a) => a.finished)).then(() => {
      // A newer transition may already be running; only the latest one cleans up.
      setLayers((cur) => (cur.length > 1 && cur[cur.length - 1]!.key === p.key ? [cur[cur.length - 1]!] : cur));
    });
  }, [layers]);

  const top = layers[layers.length - 1]!;

  return (
    <div
      style={{
        position: 'absolute',
        inset: 0,
        overflow: 'hidden',
        perspective: 2400,
        background: '#000',
      }}
    >
      {layers.map((layer, i) => {
        const slide = deck.slides[layer.index];
        if (!slide) return null;
        const isTop = layer.key === top.key;
        return (
          <div
            key={layer.key}
            ref={(n) => {
              if (n) nodes.current.set(layer.key, n);
              else nodes.current.delete(layer.key);
            }}
            style={{ position: 'absolute', inset: 0, zIndex: i, overflow: 'hidden', willChange: 'transform, opacity' }}
          >
            <div style={{ width: size.w, height: size.h, transform: `scale(${scale})`, transformOrigin: '0 0' }}>
              <SlidePlayer
                slide={slide}
                theme={theme}
                size={size}
                step={isTop ? step : Infinity}
                animate={isTop}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}
