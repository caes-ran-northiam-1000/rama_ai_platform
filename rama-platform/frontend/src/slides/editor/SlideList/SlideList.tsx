import { memo, useMemo, type CSSProperties, type MouseEvent } from 'react';
import {
  closestCenter,
  DndContext,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core';
import {
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { getSlideTitle } from '../../core/selectors';
import type { Slide, Size, Theme } from '../../core/types';
import { actions, useDeck, useDeckStore, useUiStore } from '../../store';
import { SlideStage } from '../Canvas/SlideStage';

const THUMB_W = 176;

interface ThumbProps {
  slide: Slide;
  index: number;
  title: string;
  size: Size;
  theme: Theme;
  active: boolean;
  selected: boolean;
}

const SlideThumb = memo(function SlideThumb({ slide, index, title, size, theme, active, selected }: ThumbProps) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: slide.id });
  const k = THUMB_W / size.w;

  const onClick = (e: MouseEvent) => {
    const ui = useUiStore.getState();
    if (e.shiftKey && ui.activeSlideId) {
      const order = useDeckStore.getState().deck?.slides.map((s) => s.id) ?? [];
      const a = order.indexOf(ui.activeSlideId);
      const b = order.indexOf(slide.id);
      const [lo, hi] = a < b ? [a, b] : [b, a];
      ui.selectSlides(order.slice(lo, hi + 1), 'replace');
    } else if (e.metaKey || e.ctrlKey) {
      ui.selectSlides([slide.id], 'toggle');
      ui.setActiveSlide(slide.id);
    } else {
      ui.setActiveSlide(slide.id);
    }
  };

  const style: CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : slide.hidden ? 0.55 : 1,
  };

  return (
    <li ref={setNodeRef} style={style} className={`sl-thumb${active ? ' is-active' : ''}${selected ? ' is-selected' : ''}`}>
      <div
        {...attributes}
        {...listeners}
        role="button"
        tabIndex={0}
        className="sl-thumb__btn"
        aria-label={`Slide ${index + 1}: ${title}`}
        aria-current={active ? 'true' : undefined}
        onClick={onClick}
      >
        <span className="sl-thumb__num">{index + 1}</span>
        <span className="sl-thumb__frame" style={{ width: THUMB_W, height: size.h * k }}>
          <span className="sl-thumb__scale" style={{ width: size.w, height: size.h, transform: `scale(${k})` }}>
            <SlideStage slide={slide} theme={theme} size={size} />
          </span>
        </span>
        {slide.hidden && <span className="sl-thumb__badge">Hidden</span>}
      </div>
      <div className="sl-thumb__actions">
        <button
          type="button"
          title="Duplicate slide"
          aria-label="Duplicate slide"
          onClick={() => actions.slides.duplicateSlides([slide.id])}
        >
          ⧉
        </button>
        <button
          type="button"
          title="Delete slide"
          aria-label="Delete slide"
          onClick={() => actions.slides.deleteSlides([slide.id])}
        >
          ✕
        </button>
      </div>
    </li>
  );
});

export function SlideList() {
  const deck = useDeck();
  const activeId = useUiStore((s) => s.activeSlideId);
  const selectedSlideIds = useUiStore((s) => s.selectedSlideIds);
  const slides = useMemo(() => deck?.slides ?? [], [deck]);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  if (!deck) return null;

  const onDragEnd = ({ active, over }: DragEndEvent) => {
    if (!over || active.id === over.id) return;
    const activeKey = String(active.id);
    const overKey = String(over.id);
    const ids = slides.map((s) => s.id);
    const from = ids.indexOf(activeKey);
    const to = ids.indexOf(overKey);
    if (from < 0 || to < 0) return;

    const moving = selectedSlideIds.includes(activeKey) && selectedSlideIds.length > 1 ? [...selectedSlideIds] : [activeKey];
    if (moving.length === 1) {
      actions.slides.reorderSlide(from, to);
      return;
    }
    const rest = slides.filter((s) => !moving.includes(s.id));
    const overPos = rest.findIndex((s) => s.id === overKey);
    if (overPos < 0) return;
    actions.slides.moveSlides(moving, overPos + (to > from ? 1 : 0));
  };

  return (
    <div className="sl-slides">
      <div className="sl-slides__head">
        <strong>Slides</strong>
        <span className="sl-muted">{slides.length}</span>
        <button type="button" className="sl-btn sl-btn--small" onClick={() => actions.slides.addSlide({ template: 'title-content' })}>
          + New
        </button>
      </div>

      <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
        <SortableContext items={slides.map((s) => s.id)} strategy={verticalListSortingStrategy}>
          <ol className="sl-slides__list">
            {slides.map((slide, i) => (
              <SlideThumb
                key={slide.id}
                slide={slide}
                index={i}
                title={getSlideTitle(slide, i)}
                size={deck.size}
                theme={deck.theme}
                active={slide.id === activeId}
                selected={selectedSlideIds.includes(slide.id)}
              />
            ))}
          </ol>
        </SortableContext>
      </DndContext>
    </div>
  );
}
