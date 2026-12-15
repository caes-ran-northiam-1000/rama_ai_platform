import type { FormEvent } from "react";
import shared from "../shared/viewer.module.css";
import styles from "./PdfViewer.module.css";

export interface PdfToolbarProps {
  page: number;
  numPages: number;
  onPageChange: (page: number) => void;
  scaleLabel: string;
  canZoomIn: boolean;
  canZoomOut: boolean;
  onZoomIn: () => void;
  onZoomOut: () => void;
  query: string;
  onQueryChange: (query: string) => void;
  onSearch: () => void;
  searchStatus: string | null;
  canNextMatch: boolean;
  onNextMatch: () => void;
  onPrint: () => void;
  onDownload: () => void;
  /** Hides page and zoom controls when a host draws them elsewhere. Defaults to true. */
  showNavigation?: boolean;
}

export function PdfToolbar(props: PdfToolbarProps) {
  const {
    page, numPages, onPageChange, scaleLabel, canZoomIn, canZoomOut, onZoomIn, onZoomOut,
    query, onQueryChange, onSearch, searchStatus, canNextMatch, onNextMatch, onPrint, onDownload,
    showNavigation = true,
  } = props;

  function submit(event: FormEvent) {
    event.preventDefault();
    onSearch();
  }

  return (
    <div className={shared.toolbar}>
      {showNavigation && (<>
      <button type="button" className={shared.button} aria-label="Previous page"
        disabled={page <= 1} onClick={() => onPageChange(page - 1)}>
        ‹
      </button>
      <input
        type="number"
        className={styles.pageInput}
        aria-label="Page number"
        min={1}
        max={numPages}
        value={page}
        onChange={(e) => {
          const n = Number(e.target.value);
          if (Number.isInteger(n)) onPageChange(n);
        }}
      />
      <span className={shared.muted}>of {numPages}</span>
      <button type="button" className={shared.button} aria-label="Next page"
        disabled={page >= numPages} onClick={() => onPageChange(page + 1)}>
        ›
      </button>

      <span className={shared.spacer} />

      <button type="button" className={shared.button} aria-label="Zoom out"
        disabled={!canZoomOut} onClick={onZoomOut}>
        −
      </button>
      <span className={shared.muted} aria-live="polite">{scaleLabel}</span>
      <button type="button" className={shared.button} aria-label="Zoom in"
        disabled={!canZoomIn} onClick={onZoomIn}>
        +
      </button>

      </>)}

      <span className={shared.spacer} />

      <form className={styles.searchForm} role="search" onSubmit={submit}>
        <input
          type="search"
          className={`${styles.input} ${styles.searchInput}`}
          aria-label="Search document"
          placeholder="Search text"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
        />
        <button type="submit" className={shared.button}>Search</button>
        {canNextMatch && (
          <button type="button" className={shared.button} onClick={onNextMatch}>
            Next match
          </button>
        )}
        {searchStatus && <span className={styles.status} role="status">{searchStatus}</span>}
      </form>

      <span className={shared.spacer} />

      <button type="button" className={shared.button} onClick={onPrint}>Print</button>
      <button type="button" className={shared.button} onClick={onDownload}>Download</button>
    </div>
  );
}
