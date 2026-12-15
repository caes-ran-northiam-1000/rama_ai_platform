import { useEffect, useState } from "react";
import { useViewerSession, type ViewerSession } from "../core/viewerSession";
import type { ViewerControls } from "../types/handler";
import styles from "./ViewerControlsBar.module.css";

export interface ViewerControlsBarProps {
  session: ViewerSession;
  className?: string;
}

/**
 * Draws the controls a viewer publishes (page navigation, zoom, rotate, crop)
 * so a host can place them anywhere. Renders nothing when the viewer offers none.
 */
export function ViewerControlsBar({ session, className }: ViewerControlsBarProps) {
  const { controls, crop } = useViewerSession(session);
  const cropUrl = useObjectUrl(crop);

  if (!controls && !crop) return null;
  const page = controls?.page;
  const zoom = controls?.zoom;
  const rotate = controls?.rotate;
  const cropTool = controls?.crop;

  return (
    <div className={[styles.bar, className].filter(Boolean).join(" ")} role="toolbar" aria-label="Viewer controls">
      {page && page.total > 0 && <PageControl page={page} />}
      {zoom && (
        <div className={styles.group}>
          <button type="button" className={styles.button} aria-label="Zoom out" disabled={!zoom.canOut} onClick={zoom.out}>−</button>
          <span className={styles.label} aria-live="polite">{zoom.label}</span>
          <button type="button" className={styles.button} aria-label="Zoom in" disabled={!zoom.canIn} onClick={zoom.in}>+</button>
        </div>
      )}
      {rotate && (
        <div className={styles.group}>
          <button type="button" className={styles.button} aria-label="Rotate left" onClick={rotate.left}>↺</button>
          <button type="button" className={styles.button} aria-label="Rotate right" onClick={rotate.right}>↻</button>
        </div>
      )}
      {cropTool && (
        <button type="button" className={styles.button} aria-pressed={cropTool.active} onClick={cropTool.toggle}>
          {cropTool.active ? "Cancel crop" : "Crop"}
        </button>
      )}
      {cropUrl && (
        <a className={styles.button} href={cropUrl} download="crop.png">Save crop</a>
      )}
    </div>
  );
}

function PageControl({ page }: { page: NonNullable<ViewerControls["page"]> }) {
  // Keep the typed text local so partial input (like an empty field) doesn't jump the page
  const [draft, setDraft] = useState(String(page.current));
  useEffect(() => setDraft(String(page.current)), [page.current]);

  return (
    <div className={styles.group}>
      <button type="button" className={styles.button} aria-label="Previous page"
        disabled={page.current <= 1} onClick={() => page.go(page.current - 1)}>‹</button>
      <input
        type="number"
        className={styles.pageInput}
        aria-label="Page number"
        min={1}
        max={page.total}
        value={draft}
        onChange={(event) => {
          setDraft(event.target.value);
          const next = Number(event.target.value);
          if (Number.isInteger(next) && next >= 1 && next <= page.total) page.go(next);
        }}
      />
      <span className={styles.label}>of {page.total}</span>
      <button type="button" className={styles.button} aria-label="Next page"
        disabled={page.current >= page.total} onClick={() => page.go(page.current + 1)}>›</button>
    </div>
  );
}

/** Creates an object URL for a blob and revokes it when the blob changes. */
function useObjectUrl(blob: Blob | null): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!blob) {
      setUrl(null);
      return;
    }
    const next = URL.createObjectURL(blob);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [blob]);
  return url;
}
