import { useState } from 'react';
import './present.css';
import type { SlidesStorage } from '../adapters/storage/StorageAdapter';
import { getSlideTitle } from '../core/selectors';
import type { Deck, Id } from '../core/types';
import { formatDuration, useFullscreen, useNow } from './hooks';
import { ScaledSlide } from './ScaledSlide';
import { useDeckLoader } from './useDeckLoader';
import { useShowShortcuts } from './useShowShortcuts';
import { useElapsed, useShowChannel, useSlideshow } from './useSlideshow';

export interface SlidesPresenterConsoleProps {
  deckId: Id;
  storage: SlidesStorage;
  /** URL of the audience view. Enables "Open audience window". */
  audienceUrl?: string;
  onExit?: () => void;
}

export function SlidesPresenterConsole({ deckId, storage, audienceUrl, onExit }: SlidesPresenterConsoleProps) {
  const loaded = useDeckLoader(storage, deckId);
  if (loaded.status === 'loading') return <div className="sp-screen" role="status">Loading presenter console…</div>;
  if (loaded.status === 'error') {
    return (
      <div className="sp-screen" role="alert">
        <h2>Couldn’t open the console</h2>
        <p>{loaded.message}</p>
      </div>
    );
  }
  return <Console deck={loaded.deck} audienceUrl={audienceUrl} onExit={onExit} />;
}

function Console({ deck, audienceUrl, onExit }: { deck: Deck; audienceUrl?: string; onExit?: () => void }) {
  const channel = useShowChannel(deck.id, true);
  const show = useSlideshow({ deck, channel, loop: deck.settings.loop });
  const elapsed = useElapsed(show.startedAt);
  const now = useNow(1000);
  const fs = useFullscreen();
  const [notesSize, setNotesSize] = useState(22);

  const exit = () => {
    if (onExit) onExit();
    else if (window.opener) window.close();
  };
  const openAudience = () => {
    if (audienceUrl) window.open(audienceUrl, 'slides-audience', 'popup,width=1280,height=720');
  };

  const jump = useShowShortcuts(show, { onExit: exit, onToggleFullscreen: fs.toggle });

  // "Next" preview: the next build of this slide, else the next slide.
  const hasNextBuild = show.step < show.stepCount;
  const nextSlide = hasNextBuild ? show.slide : show.nextSlide;
  const nextStep = hasNextBuild ? show.step + 1 : 0;
  const nextLabel = hasNextBuild
    ? `Next build (${show.step + 1}/${show.stepCount})`
    : show.nextSlide
      ? `Next: ${getSlideTitle(show.nextSlide, show.pos + 1)}`
      : 'End of presentation';

  return (
    <div className="spc">
      <header className="spc-bar">
        <strong className="spc-title">{deck.title}</strong>
        <span className="spc-timer" title="Elapsed">⏱ {formatDuration(elapsed)}</span>
        <button type="button" onClick={show.resetTimer}>Reset</button>
        <span className="spc-clock">{new Date(now).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
        {!channel?.supported && <span className="spc-warn">Window sync isn’t supported in this browser</span>}
        <span className="spc-spacer" />
        {audienceUrl && <button type="button" onClick={openAudience}>Open audience window</button>}
        <button type="button" onClick={fs.toggle}>{fs.active ? 'Exit fullscreen' : 'Fullscreen'}</button>
        {(onExit || window.opener) && <button type="button" onClick={exit}>Exit</button>}
      </header>

      <div className="spc-main">
        <section className="spc-current" aria-label="Current slide">
          <div className="spc-label">
            Slide {show.slideNumber} of {show.total}
            {show.stepCount > 0 ? ` · step ${show.step}/${show.stepCount}` : ''}
          </div>
          <div className="spc-frame">
            <ScaledSlide deck={deck} slide={show.slide} step={show.step} />
            {show.blackout && <div className="spc-black" style={{ background: show.blackout }}>{show.blackout} screen</div>}
            {show.finished && <div className="spc-black" style={{ background: '#000' }}>End of slideshow</div>}
          </div>
          <div className="spc-nav">
            <button type="button" onClick={show.prev}>◀ Previous</button>
            <button type="button" onClick={show.next} className="primary">Next ▶</button>
            <button type="button" onClick={() => show.toggleBlackout('black')} aria-pressed={show.blackout === 'black'}>Black</button>
            <button type="button" onClick={() => show.toggleBlackout('white')} aria-pressed={show.blackout === 'white'}>White</button>
            {show.slide.autoAdvanceMs ? (
              <button type="button" onClick={show.togglePaused} aria-pressed={show.paused}>
                {show.paused ? 'Resume auto-advance' : 'Pause auto-advance'}
              </button>
            ) : null}
            {jump && <span className="spc-jump">Go to {jump} ↵</span>}
          </div>
        </section>

        <aside className="spc-side">
          <div className="spc-next">
            <div className="spc-label">{nextLabel}</div>
            {nextSlide ? <ScaledSlide deck={deck} slide={nextSlide} step={nextStep} /> : <div className="spc-empty">—</div>}
          </div>

          <div className="spc-notes">
            <div className="spc-notes__head">
              <span className="spc-label">Notes</span>
              <span className="spc-spacer" />
              <button type="button" onClick={() => setNotesSize((s) => Math.max(12, s - 2))} aria-label="Smaller text">A−</button>
              <button type="button" onClick={() => setNotesSize((s) => Math.min(48, s + 2))} aria-label="Larger text">A+</button>
            </div>
            <div className="spc-notes__body" style={{ fontSize: notesSize }}>
              {show.slide.notes.trim() ? show.slide.notes : <em>No notes for this slide.</em>}
            </div>
          </div>
        </aside>
      </div>

      <nav className="spc-strip" aria-label="All slides">
        {show.order.map((deckIndex, p) => {
          const slide = deck.slides[deckIndex]!;
          return (
            <button
              key={slide.id}
              type="button"
              className={p === show.pos ? 'is-current' : ''}
              onClick={() => show.goToIndex(deckIndex)}
              aria-label={`Go to slide ${deckIndex + 1}: ${getSlideTitle(slide, deckIndex)}`}
              aria-current={p === show.pos ? 'true' : undefined}
            >
              <ScaledSlide deck={deck} slide={slide} />
              <span>{deckIndex + 1}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}
