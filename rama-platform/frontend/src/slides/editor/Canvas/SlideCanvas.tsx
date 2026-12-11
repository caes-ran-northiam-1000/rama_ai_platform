import { useCallback, useEffect, useMemo, useRef, type PointerEvent as ReactPointerEvent } from 'react';
import {
  computeSnap,
  elementsInRect,
  getBoundsOfElements,
  getElementBounds,
  hitTest,
  lockAxis,
  normalizeRect,
  rectCenter,
  resizeRect,
  rotateByPointer,
  screenToSlide,
  snapToGrid as snapValue,
  translateRect,
  type Guide,
  type ResizeHandle,
} from '../../core/geometry';
import { expandToGroups } from '../../core/selectors';
import { hasTextBody, type Id, type Point, type Size, type SlideElement, type TextBody } from '../../core/types';
import {
  actions,
  selectScale,
  useActiveSlide,
  useDeck,
  useDeckStore,
  useScale,
  useUiStore,
} from '../../store';
import { usePointerDrag, type PointerLike } from '../hooks/usePointerDrag';
import { SelectionBox } from './SelectionBox';
import { SlideStage } from './SlideStage';
import { useCanvasScale } from './useCanvasScale';

/** Live snapshot of editor state. Gesture handlers read this instead of closing over stale values. */
function live() {
  const deck = useDeckStore.getState().deck;
  const ui = useUiStore.getState();
  const slide = deck?.slides.find((s) => s.id === ui.activeSlideId) ?? null;
  return { deck, ui, slide };
}

const SQUARE_KINDS = new Set(['star', 'heart', 'cross', 'pentagon', 'hexagon', 'diamond', 'ellipse']);

export function SlideCanvas() {
  const deck = useDeck();
  const slide = useActiveSlide();
  const scale = useScale();
  const pan = useUiStore((s) => s.pan);
  const selectedIds = useUiStore((s) => s.selectedIds);
  const editingId = useUiStore((s) => s.editingElementId);
  const guides = useUiStore((s) => s.guides);
  const marquee = useUiStore((s) => s.marquee);
  const tool = useUiStore((s) => s.tool);
  const showGrid = useUiStore((s) => s.showGrid);
  const gridSize = useUiStore((s) => s.gridSize);

  const size: Size = deck?.size ?? { w: 1920, h: 1080 };
  const containerRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const begin = usePointerDrag();
  useCanvasScale(containerRef, size);

  /** Screen point -> slide coordinates, using the stage's transformed rect. */
  const toSlide = useCallback((p: { clientX: number; clientY: number }): Point => {
    const rect = stageRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return screenToSlide({ x: p.clientX, y: p.clientY }, rect, selectScale(useUiStore.getState()));
  }, []);

  /* ───────────── pan & zoom ───────────── */

  const startPan = (e: PointerLike) => {
    const start = useUiStore.getState().pan;
    begin(e, {
      onMove(ev, origin) {
        useUiStore.getState().setPan({
          x: start.x + ev.clientX - origin.x,
          y: start.y + ev.clientY - origin.y,
        });
      },
    });
  };

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      const ui = useUiStore.getState();
      e.preventDefault();
      if (e.ctrlKey || e.metaKey) {
        if (e.deltaY < 0) ui.zoomIn();
        else ui.zoomOut();
      } else if (e.shiftKey) {
        ui.panBy(-(e.deltaX || e.deltaY), 0);
      } else {
        ui.panBy(-e.deltaX, -e.deltaY);
      }
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  /* ───────────── creating ───────────── */

  const createAt = (kind: 'text' | 'shape' | 'line', p: Point) => {
    const ui = useUiStore.getState();
    if (kind === 'text') {
      actions.elements.addText({ x: p.x - 320, y: p.y - 60 });
    } else if (kind === 'shape') {
      const [w, h] = SQUARE_KINDS.has(ui.drawShapeKind) ? [280, 280] : [360, 220];
      actions.elements.addShape(ui.drawShapeKind, { x: p.x - w / 2, y: p.y - h / 2 });
    } else {
      actions.elements.addLine({ x: p.x - 200, y: p.y });
    }
  };

  /* ───────────── element press → move ───────────── */

  const startMove = (e: PointerLike) => {
    const { slide: current, ui } = live();
    if (!current) return;
    const movingIds = new Set(ui.selectedIds);
    const moving = current.elements.filter((el) => movingIds.has(el.id) && !el.locked);
    const bounds = getBoundsOfElements(moving);
    if (!bounds) return;

    const start = new Map(moving.map((el) => [el.id, { x: el.x, y: el.y }]));
    const others = current.elements
      .filter((el) => !movingIds.has(el.id) && !el.hidden && !el.locked)
      .map(getElementBounds);

    begin(e, {
      onDown: () => ui.setInteraction('moving'),
      onMove(ev, origin) {
        const live2 = live();
        const scaleNow = selectScale(live2.ui);
        let dx = (ev.clientX - origin.x) / scaleNow;
        let dy = (ev.clientY - origin.y) / scaleNow;
        if (ev.shiftKey) ({ x: dx, y: dy } = lockAxis({ x: dx, y: dy }));

        let guideLines: Guide[] = [];
        const snapping = !ev.altKey;
        if (snapping && live2.ui.snapToGrid && live2.ui.gridSize > 0) {
          const r = translateRect(bounds, dx, dy);
          dx += snapValue(r.x, live2.ui.gridSize) - r.x;
          dy += snapValue(r.y, live2.ui.gridSize) - r.y;
        }
        if (snapping && live2.ui.snapToObjects) {
          const r = translateRect(bounds, dx, dy);
          const result = computeSnap(r, others, {
            threshold: live2.ui.snapThreshold / scaleNow,
            canvas: live2.deck?.size,
          });
          dx += result.dx;
          dy += result.dy;
          guideLines = result.guides;
        }
        live2.ui.setGuides(live2.ui.showSmartGuides ? guideLines : []);

        const changes: Record<Id, { x: number; y: number }> = {};
        for (const [id, s] of start) changes[id] = { x: s.x + dx, y: s.y + dy };
        actions.elements.transform(changes, { label: 'Move', mergeKey: 'drag', mergeWindowMs: 30_000 });
      },
      onUp() {
        useUiStore.getState().setGuides([]);
        useUiStore.getState().setInteraction('idle');
        useDeckStore.getState().seal();
      },
    });
  };

  const startResize = (handle: ResizeHandle, e: PointerLike) => {
    const { slide: current, ui } = live();
    const id = ui.selectedIds[0];
    const el = current?.elements.find((x) => x.id === id);
    if (!el || el.locked || !id) return;
    const startRect = { x: el.x, y: el.y, w: el.w, h: el.h };
    const rotation = el.rotation;
    const isImage = el.type === 'image';

    begin(e, {
      onDown: () => ui.setInteraction('resizing'),
      onMove(ev, origin) {
        const s = selectScale(useUiStore.getState());
        const d = { x: (ev.clientX - origin.x) / s, y: (ev.clientY - origin.y) / s };
        const r = resizeRect(startRect, handle, d, {
          rotation,
          keepAspect: ev.shiftKey || isImage,
          fromCenter: ev.altKey,
          minSize: 8,
        });
        actions.elements.transform({ [id]: r }, { label: 'Resize', mergeKey: 'resize', mergeWindowMs: 30_000 });
      },
      onUp() {
        useUiStore.getState().setInteraction('idle');
        useDeckStore.getState().seal();
      },
    });
  };

  const startRotate = (e: PointerLike) => {
    const { slide: current, ui } = live();
    const id = ui.selectedIds[0];
    const el = current?.elements.find((x) => x.id === id);
    if (!el || el.locked || !id) return;
    const center = rectCenter(el);
    const startRot = el.rotation;
    const startPointer = toSlide(e);

    begin(e, {
      onDown: () => ui.setInteraction('rotating'),
      onMove(ev) {
        const angle = rotateByPointer(center, startPointer, toSlide(ev), startRot, {
          snapStep: ev.shiftKey ? 15 : undefined,
        });
        actions.elements.transform({ [id]: { rotation: angle } }, { label: 'Rotate', mergeKey: 'rotate', mergeWindowMs: 30_000 });
      },
      onUp() {
        useUiStore.getState().setInteraction('idle');
        useDeckStore.getState().seal();
      },
    });
  };

  const startMarquee = (e: PointerLike, origin: Point) => {
    const ui = useUiStore.getState();
    const additive = e.shiftKey;
    const base = additive ? [...ui.selectedIds] : [];
    if (!additive) ui.clearSelection();

    begin(e, {
      onDown: () => ui.setInteraction('marquee'),
      onMove(ev) {
        const cur = toSlide(ev);
        const rect = normalizeRect(origin, cur);
        useUiStore.getState().setMarquee(rect);
        const current = live().slide;
        if (!current) return;
        const hits = elementsInRect(current.elements, rect).map((el) => el.id);
        useUiStore.getState().select([...base, ...hits], 'replace');
      },
      onUp() {
        useUiStore.getState().setMarquee(null);
        useUiStore.getState().setInteraction('idle');
      },
    });
  };

  /* ───────────── pointer dispatch ───────────── */

  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    const { slide: current, ui } = live();
    if (!current) return;

    if (e.button === 1 || ui.tool === 'hand') {
      e.preventDefault();
      startPan(e);
      return;
    }
    if (e.button !== 0) return;
    if ((e.target as HTMLElement).closest('[data-editing="true"]')) return;

    const p = toSlide(e);
    if (ui.tool !== 'select') {
      createAt(ui.tool === 'text' || ui.tool === 'shape' || ui.tool === 'line' ? ui.tool : 'text', p);
      return;
    }

    const hit = hitTest(current.elements, p, { includeLocked: true });
    if (!hit) {
      startMarquee(e, p);
      return;
    }

    const groupIds = expandToGroups(current, [hit.id]);

    if (e.shiftKey) {
      ui.select([...groupIds], 'toggle');
      return;
    }
    if (!ui.selectedIds.includes(hit.id)) ui.select([...groupIds], 'replace');

    const editable = hit.type === 'text' || (hit.type === 'shape' && !!hit.body);
    if (e.detail === 2 && editable && !hit.locked) {
      ui.setEditing(hit.id);
      return;
    }
    if (!hit.locked) startMove(e);
  };

  const commitText = useCallback((id: Id, body: TextBody) => {
    actions.elements.setTextBody(id, body);
  }, []);

  const endEdit = useCallback(() => {
    useUiStore.getState().setEditing(null);
    useDeckStore.getState().seal();
  }, []);

  /* ───────────── selection overlay ───────────── */

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const selected: SlideElement[] = useMemo(
    () => (slide ? slide.elements.filter((e) => selectedSet.has(e.id)) : []),
    [slide, selectedSet],
  );
  const single = selected.length === 1 ? (selected[0] ?? null) : null;
  const overlay = single
    ? { rect: { x: single.x, y: single.y, w: single.w, h: single.h }, rotation: single.rotation }
    : (() => {
        const b = getBoundsOfElements(selected);
        return b ? { rect: b, rotation: 0 } : null;
      })();
  const canTransform = !!single && !single.locked;
  const handles = canTransform && !editingId;

  const cursor = tool === 'hand' ? 'grab' : tool === 'select' ? 'default' : 'crosshair';

  return (
    <div
      ref={containerRef}
      className="sl-canvas"
      data-tool={tool}
      style={{ cursor, touchAction: 'none' }}
      onPointerDown={onPointerDown}
    >
      <div className="sl-canvas__viewport" style={{ transform: `translate(${pan.x}px, ${pan.y}px)` }}>
        <div className="sl-canvas__sheet" style={{ width: size.w * scale, height: size.h * scale }}>
          <div
            ref={stageRef}
            className="sl-canvas__stage"
            style={{ width: size.w, height: size.h, transform: `scale(${scale})` }}
          >
            {deck && slide ? (
              <SlideStage
                slide={slide}
                theme={deck.theme}
                size={size}
                interactive
                editingId={editingId}
                onCommitText={commitText}
                onEndEdit={endEdit}
              />
            ) : (
              <div className="sl-canvas__empty">No slide selected</div>
            )}

            {showGrid && (
              <div
                className="sl-grid"
                aria-hidden
                style={{ backgroundSize: `${gridSize}px ${gridSize}px` }}
              />
            )}

            {guides.map((g, i) => (
              <div
                key={i}
                className="sl-guide"
                aria-hidden
                style={
                  g.axis === 'x'
                    ? { left: g.position, top: g.start, width: 1 / scale, height: g.end - g.start }
                    : { top: g.position, left: g.start, height: 1 / scale, width: g.end - g.start }
                }
              />
            ))}

            {marquee && (
              <div
                className="sl-marquee"
                aria-hidden
                style={{
                  left: marquee.x,
                  top: marquee.y,
                  width: marquee.w,
                  height: marquee.h,
                  borderWidth: 1 / scale,
                }}
              />
            )}

            {overlay && editingId === null && (
              <SelectionBox
                rect={overlay.rect}
                rotation={overlay.rotation}
                scale={scale}
                handles={handles}
                rotatable={canTransform}
                onResizeStart={startResize}
                onRotateStart={startRotate}
              />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
