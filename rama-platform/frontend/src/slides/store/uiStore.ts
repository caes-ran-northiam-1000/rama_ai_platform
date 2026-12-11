import { create } from 'zustand';
import { createJSONStorage, persist, subscribeWithSelector } from 'zustand/middleware';
import type { Guide } from '../core/geometry';
import { clamp } from '../core/geometry';
import type { Id, Point, Rect, ShapeKind, SlideElement } from '../core/types';

export type Tool = 'select' | 'hand' | 'text' | 'shape' | 'line' | 'image';
export type EditorMode = 'edit' | 'sorter' | 'present';
export type Interaction = 'idle' | 'moving' | 'resizing' | 'rotating' | 'marquee' | 'drawing' | 'panning';
export type SidePanelTab = 'format' | 'animate' | 'theme' | 'history';
export type Dialog = 'export' | 'settings' | 'shortcuts' | 'search' | 'slide-size' | 'assets' | null;
export type SelectMode = 'replace' | 'add' | 'toggle' | 'remove';

export const UI_PREFS_KEY = 'slides:ui-prefs';
export const ZOOM_MIN = 0.1;
export const ZOOM_MAX = 4;
export const ZOOM_STEPS = [0.1, 0.25, 0.33, 0.5, 0.67, 0.75, 1, 1.25, 1.5, 2, 3, 4] as const;

export type BooleanPref =
  | 'showGrid'
  | 'snapToGrid'
  | 'snapToObjects'
  | 'showSmartGuides'
  | 'showRulers'
  | 'leftPanelOpen'
  | 'rightPanelOpen'
  | 'notesOpen';

export interface UiState {
  /* transient */
  mode: EditorMode;
  tool: Tool;
  drawShapeKind: ShapeKind;
  interaction: Interaction;
  activeSlideId: Id | null;
  selectedSlideIds: readonly Id[];
  selectedIds: readonly Id[];
  editingElementId: Id | null;
  /** 'fit' follows the viewport; a number is a fixed scale */
  zoom: 'fit' | number;
  /** Written by the canvas whenever its container resizes */
  fitScale: number;
  pan: Point;
  marquee: Rect | null;
  guides: readonly Guide[];
  clipboard: readonly SlideElement[];
  clipboardPastes: number;
  dialog: Dialog;
  searchQuery: string;

  /* persisted preferences */
  showGrid: boolean;
  gridSize: number;
  snapToGrid: boolean;
  snapToObjects: boolean;
  snapThreshold: number;
  showSmartGuides: boolean;
  showRulers: boolean;
  leftPanelOpen: boolean;
  rightPanelOpen: boolean;
  notesOpen: boolean;
  rightTab: SidePanelTab;
}

export interface UiActions {
  setMode: (mode: EditorMode) => void;
  setTool: (tool: Tool) => void;
  setDrawShapeKind: (kind: ShapeKind) => void;
  setInteraction: (interaction: Interaction) => void;

  setActiveSlide: (id: Id | null) => void;
  selectSlides: (ids: readonly Id[], mode?: SelectMode) => void;
  select: (ids: readonly Id[], mode?: SelectMode) => void;
  clearSelection: () => void;
  setEditing: (id: Id | null) => void;

  setZoom: (zoom: 'fit' | number) => void;
  setFitScale: (scale: number) => void;
  zoomIn: () => void;
  zoomOut: () => void;
  setPan: (pan: Point) => void;
  panBy: (dx: number, dy: number) => void;

  setMarquee: (rect: Rect | null) => void;
  setGuides: (guides: readonly Guide[]) => void;

  setClipboard: (elements: readonly SlideElement[]) => void;
  bumpPaste: () => void;

  openDialog: (dialog: Dialog) => void;
  closeDialog: () => void;
  setSearchQuery: (query: string) => void;

  toggle: (key: BooleanPref) => void;
  setPref: <K extends keyof UiState>(key: K, value: UiState[K]) => void;
  setRightTab: (tab: SidePanelTab) => void;

  /** Clears transient state (called when a deck is loaded or closed). Preferences are kept. */
  reset: () => void;
}

export type UiStore = UiState & UiActions;

const TRANSIENT: Pick<
  UiState,
  | 'mode' | 'tool' | 'interaction' | 'activeSlideId' | 'selectedSlideIds' | 'selectedIds'
  | 'editingElementId' | 'zoom' | 'pan' | 'marquee' | 'guides' | 'dialog' | 'searchQuery'
> = {
  mode: 'edit',
  tool: 'select',
  interaction: 'idle',
  activeSlideId: null,
  selectedSlideIds: [],
  selectedIds: [],
  editingElementId: null,
  zoom: 'fit',
  pan: { x: 0, y: 0 },
  marquee: null,
  guides: [],
  dialog: null,
  searchQuery: '',
};

const EMPTY_IDS: readonly Id[] = [];
const sameIds = (a: readonly Id[], b: readonly Id[]): boolean =>
  a.length === b.length && a.every((v, i) => v === b[i]);

function applySelect(current: readonly Id[], ids: readonly Id[], mode: SelectMode): readonly Id[] {
  const unique = [...new Set(ids)];
  let next: readonly Id[];
  switch (mode) {
    case 'replace':
      next = unique;
      break;
    case 'add':
      next = [...current, ...unique.filter((id) => !current.includes(id))];
      break;
    case 'toggle': {
      const toggled = new Set(unique);
      next = [...current.filter((id) => !toggled.has(id)), ...unique.filter((id) => !current.includes(id))];
      break;
    }
    case 'remove':
      next = current.filter((id) => !unique.includes(id));
      break;
  }
  if (next.length === 0) return current.length === 0 ? current : EMPTY_IDS;
  return sameIds(current, next) ? current : next;
}

function stepZoom(scale: number, dir: 1 | -1): number {
  const eps = 0.001;
  if (dir === 1) return ZOOM_STEPS.find((z) => z > scale + eps) ?? ZOOM_MAX;
  return [...ZOOM_STEPS].reverse().find((z) => z < scale - eps) ?? ZOOM_MIN;
}

export const selectScale = (s: UiState): number => (s.zoom === 'fit' ? s.fitScale : s.zoom);

export const useUiStore = create<UiStore>()(
  subscribeWithSelector(
    persist(
      (set, get) => ({
        ...TRANSIENT,
        drawShapeKind: 'rect',
        fitScale: 1,
        clipboard: [],
        clipboardPastes: 0,

        showGrid: false,
        gridSize: 40,
        snapToGrid: false,
        snapToObjects: true,
        snapThreshold: 8,
        showSmartGuides: true,
        showRulers: false,
        leftPanelOpen: true,
        rightPanelOpen: true,
        notesOpen: false,
        rightTab: 'format',

        setMode: (mode) => set({ mode, interaction: 'idle', editingElementId: null, marquee: null, guides: [] }),
        setTool: (tool) => set({ tool, editingElementId: null }),
        setDrawShapeKind: (drawShapeKind) => set({ drawShapeKind }),
        setInteraction: (interaction) => set({ interaction }),

        setActiveSlide: (id) =>
          set({
            activeSlideId: id,
            selectedSlideIds: id ? [id] : EMPTY_IDS,
            selectedIds: EMPTY_IDS,
            editingElementId: null,
            marquee: null,
            guides: [],
          }),

        selectSlides: (ids, mode = 'replace') =>
          set((s) => {
            const next = applySelect(s.selectedSlideIds, ids, mode);
            return next === s.selectedSlideIds ? s : { selectedSlideIds: next };
          }),

        select: (ids, mode = 'replace') =>
          set((s) => {
            const next = applySelect(s.selectedIds, ids, mode);
            if (next === s.selectedIds) return s;
            const editing = s.editingElementId && next.includes(s.editingElementId) ? s.editingElementId : null;
            return { selectedIds: next, editingElementId: editing };
          }),

        clearSelection: () =>
          set((s) =>
            s.selectedIds.length === 0 && !s.editingElementId ? s : { selectedIds: EMPTY_IDS, editingElementId: null },
          ),

        setEditing: (id) =>
          set((s) => ({
            editingElementId: id,
            selectedIds: id && !s.selectedIds.includes(id) ? [id] : s.selectedIds,
          })),

        setZoom: (zoom) =>
          set(zoom === 'fit' ? { zoom: 'fit', pan: { x: 0, y: 0 } } : { zoom: clamp(zoom, ZOOM_MIN, ZOOM_MAX) }),
        setFitScale: (fitScale) =>
          set((s) => (Number.isFinite(fitScale) && fitScale > 0 && Math.abs(s.fitScale - fitScale) > 1e-4 ? { fitScale } : s)),
        zoomIn: () => set((s) => ({ zoom: stepZoom(selectScale(s), 1) })),
        zoomOut: () => set((s) => ({ zoom: stepZoom(selectScale(s), -1) })),
        setPan: (pan) => set({ pan }),
        panBy: (dx, dy) => set((s) => ({ pan: { x: s.pan.x + dx, y: s.pan.y + dy } })),

        setMarquee: (marquee) => set({ marquee }),
        setGuides: (guides) =>
          set((s) => (guides.length === 0 && s.guides.length === 0 ? s : { guides })),

        setClipboard: (clipboard) => set({ clipboard, clipboardPastes: 0 }),
        bumpPaste: () => set((s) => ({ clipboardPastes: s.clipboardPastes + 1 })),

        openDialog: (dialog) => set({ dialog }),
        closeDialog: () => set({ dialog: null }),
        setSearchQuery: (searchQuery) => set({ searchQuery }),

        toggle: (key) => set((s) => ({ [key]: !s[key] }) as Pick<UiState, typeof key>),
        setPref: (key, value) => set({ [key]: value } as Pick<UiState, typeof key>),
        setRightTab: (rightTab) => set({ rightTab, rightPanelOpen: true }),

        reset: () => set({ ...TRANSIENT, clipboardPastes: get().clipboardPastes }),
      }),
      {
        name: UI_PREFS_KEY,
        version: 1,
        storage: createJSONStorage(() => localStorage),
        partialize: (s) => ({
          showGrid: s.showGrid,
          gridSize: s.gridSize,
          snapToGrid: s.snapToGrid,
          snapToObjects: s.snapToObjects,
          snapThreshold: s.snapThreshold,
          showSmartGuides: s.showSmartGuides,
          showRulers: s.showRulers,
          leftPanelOpen: s.leftPanelOpen,
          rightPanelOpen: s.rightPanelOpen,
          notesOpen: s.notesOpen,
          rightTab: s.rightTab,
        }),
      },
    ),
  ),
);
