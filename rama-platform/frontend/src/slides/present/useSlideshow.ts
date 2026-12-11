import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { getAnimationSteps } from '../core/selectors';
import type { Deck, Slide } from '../core/types';
import { createShowChannel, type Blackout, type ShowChannel, type ShowState } from './channel';
import { useNow } from './hooks';

interface Core {
  pos: number;
  step: number;
  direction: 1 | -1;
  blackout: Blackout;
  finished: boolean;
  paused: boolean;
  startedAt: number;
}

export interface UseSlideshowOptions {
  deck: Deck;
  /** Deck slide index to start from (hidden slides are skipped forward). */
  startAt?: number;
  channel?: ShowChannel | null;
  loop?: boolean;
  onFinish?: () => void;
}

export interface Slideshow {
  /** Deck indices of the slides that are presented (non-hidden). */
  order: readonly number[];
  pos: number;
  /** Deck slide index of the current slide. */
  index: number;
  slide: Slide;
  nextSlide: Slide | undefined;
  /** 1-based deck slide number. */
  slideNumber: number;
  total: number;
  step: number;
  stepCount: number;
  direction: 1 | -1;
  blackout: Blackout;
  finished: boolean;
  paused: boolean;
  startedAt: number;
  isFirst: boolean;
  isLast: boolean;
  next: () => void;
  prev: () => void;
  first: () => void;
  last: () => void;
  goToIndex: (deckIndex: number) => void;
  toggleBlackout: (kind: 'black' | 'white') => void;
  togglePaused: () => void;
  resetTimer: () => void;
}

const toShow = (c: Core, order: readonly number[]): ShowState => ({
  index: order[c.pos] ?? 0,
  step: c.step,
  blackout: c.blackout,
  finished: c.finished,
  paused: c.paused,
  startedAt: c.startedAt,
});

const sig = (s: ShowState): string =>
  `${s.index}|${s.step}|${s.blackout}|${s.finished}|${s.paused}|${s.startedAt}`;

/** Creates (and closes) a BroadcastChannel for a deck. Returns null while disabled or not yet ready. */
export function useShowChannel(deckId: string, enabled = true): ShowChannel | null {
  const [channel, setChannel] = useState<ShowChannel | null>(null);
  useEffect(() => {
    if (!enabled) {
      setChannel(null);
      return;
    }
    const c = createShowChannel(deckId);
    setChannel(c);
    return () => {
      c.close();
      setChannel(null);
    };
  }, [deckId, enabled]);
  return channel;
}

export function useSlideshow({ deck, startAt = 0, channel = null, loop = false, onFinish }: UseSlideshowOptions): Slideshow {
  const order = useMemo(() => {
    const visible = deck.slides.flatMap((s, i) => (s.hidden ? [] : [i]));
    return visible.length ? visible : deck.slides.map((_, i) => i);
  }, [deck.slides]);
  const counts = useMemo(
    () => order.map((i) => getAnimationSteps(deck.slides[i]!).length),
    [order, deck.slides],
  );

  const orderRef = useRef(order);
  const countsRef = useRef(counts);
  const loopRef = useRef(loop);
  const finishRef = useRef(onFinish);
  orderRef.current = order;
  countsRef.current = counts;
  loopRef.current = loop;
  finishRef.current = onFinish;

  const [s, setS] = useState<Core>(() => {
    const p = order.findIndex((i) => i >= startAt);
    return {
      pos: Math.max(0, p === -1 ? order.length - 1 : p),
      step: 0,
      direction: 1,
      blackout: null,
      finished: false,
      paused: false,
      startedAt: Date.now(),
    };
  });
  const sRef = useRef(s);
  sRef.current = s;

  /* ───── navigation ───── */

  const advanceSlide = (c: Core): Core => {
    const len = orderRef.current.length;
    if (c.pos < len - 1) return { ...c, pos: c.pos + 1, step: 0, direction: 1 };
    if (loopRef.current) return { ...c, pos: 0, step: 0, direction: 1 };
    return { ...c, finished: true };
  };

  const next = useCallback(() => {
    setS((c) => {
      if (c.finished) return c;
      if (c.blackout) return { ...c, blackout: null };
      if (c.step < (countsRef.current[c.pos] ?? 0)) return { ...c, step: c.step + 1, direction: 1 };
      return advanceSlide(c);
    });
  }, []);

  const prev = useCallback(() => {
    setS((c) => {
      if (c.finished) return { ...c, finished: false };
      if (c.blackout) return { ...c, blackout: null };
      if (c.step > 0) return { ...c, step: c.step - 1, direction: -1 };
      if (c.pos > 0) return { ...c, pos: c.pos - 1, step: countsRef.current[c.pos - 1] ?? 0, direction: -1 };
      return c;
    });
  }, []);

  const goToPos = useCallback((pos: number) => {
    setS((c) => {
      const p = Math.max(0, Math.min(pos, orderRef.current.length - 1));
      return { ...c, pos: p, step: 0, direction: p >= c.pos ? 1 : -1, finished: false, blackout: null };
    });
  }, []);

  const first = useCallback(() => goToPos(0), [goToPos]);
  const last = useCallback(() => goToPos(orderRef.current.length - 1), [goToPos]);
  const goToIndex = useCallback(
    (deckIndex: number) => {
      const o = orderRef.current;
      const p = o.findIndex((i) => i >= deckIndex);
      goToPos(p === -1 ? o.length - 1 : p);
    },
    [goToPos],
  );

  const toggleBlackout = useCallback((kind: 'black' | 'white') => {
    setS((c) => ({ ...c, blackout: c.blackout === kind ? null : kind }));
  }, []);
  const togglePaused = useCallback(() => setS((c) => ({ ...c, paused: !c.paused })), []);
  const resetTimer = useCallback(() => setS((c) => ({ ...c, startedAt: Date.now() })), []);

  /* ───── auto-advance ───── */

  const autoMs = deck.slides[order[s.pos] ?? 0]?.autoAdvanceMs ?? null;
  useEffect(() => {
    if (!autoMs || s.paused || s.finished || s.blackout) return;
    const t = setTimeout(() => setS((c) => advanceSlide(c)), autoMs);
    return () => clearTimeout(t);
  }, [autoMs, s.pos, s.paused, s.finished, s.blackout]);

  useEffect(() => {
    if (s.finished) finishRef.current?.();
  }, [s.finished]);

  /* ───── multi-window sync ───── */

  const lastSig = useRef('');

  useEffect(() => {
    if (!channel) return;
    // Don't publish our initial state over a window that is already presenting.
    lastSig.current = sig(toShow(sRef.current, orderRef.current));

    const offState = channel.subscribe((st) => {
      const key = sig(st);
      if (key === lastSig.current) return;
      lastSig.current = key;
      setS((c) => {
        const o = orderRef.current;
        let p = o.findIndex((i) => i >= st.index);
        if (p === -1) p = o.length - 1;
        return {
          pos: Math.max(0, p),
          step: Math.min(st.step, countsRef.current[p] ?? 0),
          direction: p >= c.pos ? 1 : -1,
          blackout: st.blackout,
          finished: st.finished,
          paused: st.paused,
          startedAt: st.startedAt,
        };
      });
    });
    const offJoin = channel.onPeerJoin(() => channel.publish(toShow(sRef.current, orderRef.current)));
    channel.requestState();
    return () => {
      offState();
      offJoin();
    };
  }, [channel]);

  useEffect(() => {
    if (!channel) return;
    const state = toShow(s, order);
    const key = sig(state);
    if (key === lastSig.current) return;
    lastSig.current = key;
    channel.publish(state);
  }, [s, channel, order]);

  /* ───── result ───── */

  const index = order[s.pos] ?? 0;
  const nextIndex = order[s.pos + 1];

  return {
    order,
    pos: s.pos,
    index,
    slide: deck.slides[index]!,
    nextSlide: nextIndex === undefined ? undefined : deck.slides[nextIndex],
    slideNumber: index + 1,
    total: deck.slides.length,
    step: s.step,
    stepCount: counts[s.pos] ?? 0,
    direction: s.direction,
    blackout: s.blackout,
    finished: s.finished,
    paused: s.paused,
    startedAt: s.startedAt,
    isFirst: s.pos === 0 && s.step === 0,
    isLast: s.pos === order.length - 1 && s.step >= (counts[s.pos] ?? 0),
    next,
    prev,
    first,
    last,
    goToIndex,
    toggleBlackout,
    togglePaused,
    resetTimer,
  };
}

/** Milliseconds since the (shared) show timer started. */
export function useElapsed(startedAt: number): number {
  const now = useNow(1000);
  return Math.max(0, now - startedAt);
}
