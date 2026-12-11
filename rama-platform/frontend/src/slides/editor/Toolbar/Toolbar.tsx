import { useRef, useState, type ReactNode } from 'react';
import type { ShapeKind } from '../../core/types';
import { actions, useDeck, useDeckStore, useHistoryState, useScale, useUiStore, type Tool } from '../../store';
import { useEditorContext } from '../EditorContext';
import { ExportMenu } from './ExportMenu';
import { openDeckFile, saveDeckToFile } from '../../adapters/storage/fileSystem';

const SHAPES: ShapeKind[] = [
  'rect', 'round-rect', 'ellipse', 'triangle', 'right-triangle', 'diamond', 'pentagon',
  'hexagon', 'star', 'arrow-right', 'chevron', 'callout', 'heart', 'cross',
];

const ZOOM_OPTIONS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2];

function Btn({
  label,
  title,
  active,
  disabled,
  onClick,
}: {
  label: string;
  title?: string;
  active?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={`sl-btn${active ? ' is-active' : ''}`}
      title={title ?? label}
      aria-label={title ?? label}
      aria-pressed={active}
      disabled={disabled}
      onClick={onClick}
    >
      {label}
    </button>
  );
}

function Group({ children, label }: { children: ReactNode; label: string }) {
  return (
    <div className="sl-toolbar__group" role="group" aria-label={label}>
      {children}
    </div>
  );
}

export function Toolbar() {
  const deck = useDeck();
  const ctx = useEditorContext();
  const tool = useUiStore((s) => s.tool);
  const drawKind = useUiStore((s) => s.drawShapeKind);
  const selCount = useUiStore((s) => s.selectedIds.length);
  const zoom = useUiStore((s) => s.zoom);
  const scale = useScale();
  const showGrid = useUiStore((s) => s.showGrid);
  const snapToGrid = useUiStore((s) => s.snapToGrid);
  const snapToObjects = useUiStore((s) => s.snapToObjects);
  const leftOpen = useUiStore((s) => s.leftPanelOpen);
  const rightOpen = useUiStore((s) => s.rightPanelOpen);
  const notesOpen = useUiStore((s) => s.notesOpen);
  const { canUndo, canRedo, undoLabel, redoLabel } = useHistoryState();
  const fileRef = useRef<HTMLInputElement>(null);
  const [fileAction, setFileAction] = useState<string | null>(null);
  const ui = useUiStore.getState;

  if (!deck) return null;

  const setTool = (t: Tool) => ui().setTool(t);
  const none = selCount === 0;
  const saveLabel: Record<string, string> = {
    idle: 'All changes saved',
    dirty: 'Unsaved changes',
    saving: 'Saving…',
    saved: 'Saved',
    error: 'Save failed',
  };

  const zoomValue = zoom === 'fit' ? 'fit' : String(zoom);
  const openFile = async () => {
    setFileAction('Opening…');
    try {
      const opened = await openDeckFile(ctx.storage);
      if (opened) ctx.openDeck(opened.deckId);
    } catch (error) {
      window.alert(error instanceof Error ? error.message : 'Could not open the deck file.');
    } finally {
      setFileAction(null);
    }
  };
  const saveFile = async (saveAs = false) => {
    setFileAction('Saving…');
    try {
      await ctx.saveNow();
      const result = await saveDeckToFile(ctx.storage, deck, { saveAs });
      setFileAction(result === 'cancelled' ? null : result === 'saved' ? 'Saved to file' : 'Downloaded');
      window.setTimeout(() => setFileAction(null), 2200);
    } catch (error) {
      window.alert(error instanceof Error ? error.message : 'Could not save the deck file.');
      setFileAction(null);
    }
  };

  return (
    <header className="sl-toolbar" role="toolbar" aria-label="Editor toolbar">
      <Group label="Document">
        <button type="button" className="sl-btn" onClick={ctx.exit} aria-label="Back to decks" title="Back to decks">
          ←
        </button>
        <input
          className="sl-title"
          value={deck.title}
          aria-label="Presentation title"
          onChange={(e) => actions.deck.setTitle(e.target.value)}
          onBlur={() => useDeckStore.getState().seal()}
        />
        <span className={`sl-save sl-save--${ctx.saveStatus}`} aria-live="polite">
          {saveLabel[ctx.saveStatus]}
        </span>
      </Group>

      <Group label="History">
        <Btn label="↶" title={undoLabel ? `Undo ${undoLabel} (⌘Z)` : 'Undo'} disabled={!canUndo} onClick={() => useDeckStore.getState().undo()} />
        <Btn label="↷" title={redoLabel ? `Redo ${redoLabel} (⇧⌘Z)` : 'Redo'} disabled={!canRedo} onClick={() => useDeckStore.getState().redo()} />
      </Group>

      <Group label="Insert">
        <Btn label="↖" title="Select (V)" active={tool === 'select'} onClick={() => setTool('select')} />
        <Btn label="T" title="Text box (T)" active={tool === 'text'} onClick={() => setTool('text')} />
        <Btn label="◻" title="Shape (R)" active={tool === 'shape'} onClick={() => setTool('shape')} />
        <select
          className="sl-select sl-select--compact"
          aria-label="Shape kind"
          value={drawKind}
          onChange={(e) => {
            ui().setDrawShapeKind(e.target.value as ShapeKind);
            setTool('shape');
          }}
        >
          {SHAPES.map((k) => (
            <option key={k} value={k}>{k}</option>
          ))}
        </select>
        <Btn label="╱" title="Line (L)" active={tool === 'line'} onClick={() => setTool('line')} />
        <Btn label="🖼" title="Insert image" onClick={() => fileRef.current?.click()} />
        <Btn label="✋" title="Hand / pan (H)" active={tool === 'hand'} onClick={() => setTool('hand')} />
        <input
          ref={fileRef}
          type="file"
          accept="image/*"
          hidden
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void ctx.insertImage(file);
            e.target.value = '';
          }}
        />
      </Group>

      <Group label="Arrange">
        <Btn label="⇤" title="Align left" disabled={none} onClick={() => actions.elements.align('left')} />
        <Btn label="↔" title="Align center" disabled={none} onClick={() => actions.elements.align('center')} />
        <Btn label="⇥" title="Align right" disabled={none} onClick={() => actions.elements.align('right')} />
        <Btn label="⤒" title="Align top" disabled={none} onClick={() => actions.elements.align('top')} />
        <Btn label="↕" title="Align middle" disabled={none} onClick={() => actions.elements.align('middle')} />
        <Btn label="⤓" title="Align bottom" disabled={none} onClick={() => actions.elements.align('bottom')} />
        <Btn label="⋯H" title="Distribute horizontally" disabled={none} onClick={() => actions.elements.distribute('horizontal')} />
        <Btn label="⋮V" title="Distribute vertically" disabled={none} onClick={() => actions.elements.distribute('vertical')} />
        <Btn label="⬆" title="Bring forward ( ] )" disabled={none} onClick={() => actions.elements.reorder('forward')} />
        <Btn label="⬇" title="Send backward ( [ )" disabled={none} onClick={() => actions.elements.reorder('backward')} />
        <Btn label="⤴" title="Bring to front (⇧ ] )" disabled={none} onClick={() => actions.elements.reorder('front')} />
        <Btn label="⤵" title="Send to back (⇧ [ )" disabled={none} onClick={() => actions.elements.reorder('back')} />
        <Btn label="⇋" title="Flip horizontal" disabled={none} onClick={() => actions.elements.flip('x')} />
        <Btn label="⇅" title="Flip vertical" disabled={none} onClick={() => actions.elements.flip('y')} />
        <Btn label="⊞" title="Group (⌘G)" disabled={none} onClick={() => actions.elements.group()} />
        <Btn label="⊟" title="Ungroup (⇧⌘G)" disabled={none} onClick={() => actions.elements.ungroup()} />
      </Group>

      <Group label="View">
        <select
          className="sl-select sl-select--compact"
          aria-label="Zoom"
          value={zoomValue}
          onChange={(e) => ui().setZoom(e.target.value === 'fit' ? 'fit' : Number(e.target.value))}
        >
          <option value="fit">Fit</option>
          {ZOOM_OPTIONS.map((z) => (
            <option key={z} value={z}>{Math.round(z * 100)}%</option>
          ))}
          {zoom !== 'fit' && !ZOOM_OPTIONS.includes(zoom) && (
            <option value={zoom}>{Math.round(scale * 100)}%</option>
          )}
        </select>
        <Btn label="#" title="Grid" active={showGrid} onClick={() => ui().toggle('showGrid')} />
        <Btn label="⊡" title="Snap to grid" active={snapToGrid} onClick={() => ui().toggle('snapToGrid')} />
        <Btn label="⊹" title="Snap to objects" active={snapToObjects} onClick={() => ui().toggle('snapToObjects')} />
        <Btn label="☰" title="Toggle slides panel" active={leftOpen} onClick={() => ui().toggle('leftPanelOpen')} />
        <Btn label="⚙" title="Toggle inspector" active={rightOpen} onClick={() => ui().toggle('rightPanelOpen')} />
        <Btn label="✎" title="Toggle speaker notes" active={notesOpen} onClick={() => ui().toggle('notesOpen')} />
      </Group>

      <Group label="File">
        <Btn label="Open" title="Open a .deck file" onClick={() => void openFile()} disabled={!!fileAction} />
        <Btn label="Save" title="Save linked deck file or download a .deck copy" onClick={() => void saveFile(false)} disabled={!!fileAction} />
        <Btn label="Save as" title="Choose a new .deck file" onClick={() => void saveFile(true)} disabled={!!fileAction} />
        {fileAction && <span className="sl-save" role="status">{fileAction}</span>}
      </Group>
      <Group label="Tools">
        <Btn label="🔍" title="Find & replace (⌘F)" onClick={() => ui().openDialog('search')} />
        <Btn label="⌨" title="Keyboard shortcuts" onClick={() => ui().openDialog('shortcuts')} />
        <ExportMenu />
        <Btn label="▶ Present" title="Present from this slide (F5)" onClick={() => ctx.present(useDeckStore.getState().deck ? Math.max(0, useDeckStore.getState().deck!.slides.findIndex((s) => s.id === ui().activeSlideId)) : 0)} />
      </Group>
    </header>
  );
}
