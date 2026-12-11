import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import './present.css';
import type { SlidesStorage } from '../adapters/storage/StorageAdapter';
import type { Deck, Id } from '../core/types';
import { useFullscreen, useElementSize, useIdle, usePrefersReducedMotion, useWakeLock } from './hooks';
import { SlideLayers } from './SlideLayers';
import { SHOW_SHORTCUTS, useShowShortcuts } from './useShowShortcuts';
import { useDeckLoader } from './useDeckLoader';
import { useShowChannel, useSlideshow } from './useSlideshow';

export interface SlidesPresentProps {
  deckId: Id;
  storage: SlidesStorage;
  /** Deck slide index to start on */
  startAt?: number;
  onExit?: () => void;
  /** Sync with other windows of the same deck (presenter console). Default true. */
  sync?: boolean;
  /** Where the presenter console lives. Enables the P shortcut and button. */
  presenterUrl?: string;
}

export function SlidesPresent({ deckId, storage, startAt = 0, onExit, sync = true, presenterUrl }: SlidesPresentProps) {
  const loaded = useDeckLoader(storage, deckId);

  if (loaded.status === 'loading') return <div className="sp-screen" role="status">Loading presentation…</div>;
  if (loaded.status === 'error') {
    return (
      <div className="sp-screen" role="alert">
        <h2>Couldn’t start the presentation</h2>
        <p>{loaded.message}</p>
        {onExit && <button type="button" onClick={onExit}>Back</button>}
      </div>
    );
  }
  return <Show deck={loaded.deck} startAt={startAt} onExit={onExit} sync={sync} presenterUrl={presenterUrl} />;
}

interface ShowProps {
  deck: Deck;
  startAt: number;
  onExit?: () => void;
  sync: boolean;
  presenterUrl?: string;
}

function Show({ deck, startAt, onExit, sync, presenterUrl }: ShowProps) {
  const channel = useShowChannel(deck.id, sync);
  const exit = () => {
    if (document.fullscreenElement) void document.exitFullscreen();
    if (onExit) onExit();
    else if (window.opener) window.close();
  };
  const show = useSlideshow({ deck, startAt, channel, loop: deck.settings.loop });

  const containerRef = useRef<HTMLDivElement>(null);
  const box = useElementSize(containerRef);
  const idle = useIdle(2500);
  const fs = useFullscreen();
  const reduceMotion = usePrefersReducedMotion();
  useWakeLock(true);

  const [laser, setLaser] = useState(false);
  const [help, setHelp] = useState(false);
  const [pointer, setPointer] = useState<{ x: number; y: number } | null>(null);

  const openPresenter = () => {
    if (presenterUrl) window.open(presenterUrl, 'slides-presenter', 'popup,width=1280,height=800');
  };

  const jump = useShowShortcuts(show, {
    onExit: () => (help ? setHelp(false) : exit()),
    onToggleFullscreen: fs.toggle,
    onOpenPresenter: presenterUrl ? openPresenter : undefined,
    onToggleLaser: () => setLaser((v) => !v),
    onToggleHelp: () => setHelp((v) => !v),
  });

  const { size } = deck;
  const scale = box.w > 0 ? Math.min(box.w / size.w, box.h / size.h) : 0;

  /* touch swipe + tap zones */
  const touchStart = useRef<{ x: number; y: number } | null>(null);
  const suppressClick = useRef(false);

  const onPointerDown = (e: ReactPointerEvent) => {
    if (e.pointerType === 'touch') touchStart.current = { x: e.clientX, y: e.clientY };
  };
  const onPointerUp = (e: ReactPointerEvent) => {
    const start = touchStart.current;
    touchStart.current = null;
    if (!start || e.pointerType !== 'touch') return;
    const dx = e.clientX - start.x;
    if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(e.clientY - start.y)) {
      suppressClick.current = true;
      if (dx < 0) show.next();
      else show.prev();
    }
  };

  const onClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest('.sp-controls, .sp-help')) return;
    if (suppressClick.current) {
      suppressClick.current = false;
      return;
    }
    if (show.finished) {
      exit();
      return;
    }
    const rect = e.currentTarget.getBoundingClientRect();
    if (e.clientX - rect.left < rect.width * 0.2) show.prev();
    else show.next();
  };

  useEffect(() => {
    if (!laser) setPointer(null);
  }, [laser]);

  const progress = show.order.length > 1 ? (show.pos / (show.order.length - 1)) * 100 : 100;

  return (
    <div
      ref={containerRef}
      className={`sp-root${idle && !help ? ' is-idle' : ''}${laser ? ' has-laser' : ''}`}
      onClick={onClick}
      onPointerDown={onPointerDown}
      onPointerUp={onPointerUp}
      onPointerMove={laser ? (e) => setPointer({ x: e.clientX, y: e.clientY }) : undefined}
    >
      {scale > 0 && (
        <div className="sp-sheet" style={{ width: size.w * scale, height: size.h * scale }}>
          <SlideLayers
            deck={deck}
            index={show.index}
            step={show.step}
            direction={show.direction}
            scale={scale}
            reduceMotion={reduceMotion}
          />
          {deck.settings.showSlideNumbers && <div className="sp-number">{show.slideNumber}</div>}
          {deck.settings.showProgressBar && (
            <div className="sp-progress" aria-hidden>
              <div style={{ width: `${progress}%` }} />
            </div>
          )}
        </div>
      )}

      {show.blackout && <div className="sp-blackout" style={{ background: show.blackout }} />}

      {show.finished && (
        <div className="sp-end" role="status">
          <p>End of slideshow</p>
          <small>Click to exit · ← to go back</small>
        </div>
      )}

      {laser && pointer && <div className="sp-laser" style={{ left: pointer.x, top: pointer.y }} />}
      {jump && <div className="sp-jump">Go to slide {jump} ↵</div>}

      {help && (
        <div className="sp-help" role="dialog" aria-label="Keyboard shortcuts">
          <h2>Shortcuts</h2>
          <table>
            <tbody>
              {SHOW_SHORTCUTS.map((s) => (
                <tr key={s.keys}>
                  <td><kbd>{s.keys}</kbd></td>
                  <td>{s.action}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="sp-controls" role="toolbar" aria-label="Slideshow controls">
        <button type="button" onClick={show.prev} aria-label="Previous" disabled={show.isFirst && !show.finished}>◀</button>
        <span aria-live="polite">
          {show.slideNumber} / {show.total}
          {show.stepCount > 0 ? ` · ${show.step}/${show.stepCount}` : ''}
        </span>
        <button type="button" onClick={show.next} aria-label="Next">▶</button>
        <button type="button" onClick={() => setLaser((v) => !v)} aria-pressed={laser} aria-label="Laser pointer">●</button>
        <button type="button" onClick={fs.toggle} aria-label={fs.active ? 'Exit fullscreen' : 'Fullscreen'}>⛶</button>
        {presenterUrl && <button type="button" onClick={openPresenter} aria-label="Open presenter console">🎤</button>}
        <button type="button" onClick={exit} aria-label="Exit slideshow">✕</button>
      </div>
    </div>
  );
}
