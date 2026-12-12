import { useId, useMemo, useState } from "react";
import type { PreviewOptions, PreviewSource } from "../types/handler";
import { createRegistry } from "./registry";
import { useFilePreview } from "./useFilePreview";
import { ThemeProvider, useTheme, type ThemePreference } from "./theme/ThemeProvider";
import { PreviewErrorBoundary } from "./errors/PreviewErrorBoundary";
import { FallbackView } from "./errors/FallbackView";
import { formatBytes } from "../utils/format";
import { sourceName, sourceSize } from "../utils/source";
import "./theme/tokens.css";
import styles from "./PreviewPane.module.css";

export interface PreviewPaneProps extends PreviewOptions {
  source: PreviewSource | null;
  /** Light, dark, or follow the system. Defaults to "system". */
  theme?: ThemePreference;
  /** Whether the details panel starts open. Defaults to true. */
  defaultPanelOpen?: boolean;
  /** Accessible name for the region. */
  label?: string;
  className?: string;
}

/**
 * Main preview container: viewer on the left, collapsible details panel on the right.
 *
 * Pass `plugins` as a stable reference (module constant or useMemo).
 * A new array each render rebuilds the registry and reloads viewers.
 */
export function PreviewPane(props: PreviewPaneProps) {
  return (
    <ThemeProvider preference={props.theme ?? "system"}>
      <PreviewPaneInner {...props} />
    </ThemeProvider>
  );
}

function PreviewPaneInner({
  source,
  plugins,
  fallback,
  maxDetectBytes,
  defaultPanelOpen = true,
  label = "File preview",
  className,
}: PreviewPaneProps) {
  const { theme } = useTheme();
  // Registry creation validates plugins and throws on bad config.
  // That throw reaches the nearest app-level error boundary, which is intentional.
  const registry = useMemo(() => createRegistry(plugins ?? []), [plugins]);
  const preview = useFilePreview(source, { registry, maxDetectBytes });
  const [panelOpen, setPanelOpen] = useState(defaultPanelOpen);
  const panelId = useId();
  const Fallback = fallback ?? FallbackView;

  const handler =
    preview.detected !== null ? registry.getHandler(preview.detected.handlerId) : undefined;

  function renderBody() {
    if (!source) {
      return <p className={styles.empty}>No file selected.</p>;
    }
    switch (preview.status) {
      case "idle":
      case "detecting":
        return <Fallback source={source} reason="loading" detected={preview.detected} />;
      case "loading":
        return <Fallback source={source} reason="loading" detected={preview.detected} />;
      case "unsupported":
        return <Fallback source={source} reason="unsupported" detected={null} />;
      case "error":
        return (
          <Fallback
            source={source}
            reason="error"
            error={preview.error ?? undefined}
            detected={preview.detected}
          />
        );
      case "ready": {
        const { Viewer, resolved } = preview;
        if (!Viewer || !resolved) return null;
        return (
          <PreviewErrorBoundary
            source={source}
            fallback={Fallback}
            resetKeys={[resolved]}
            onError={preview.fail}
          >
            <Viewer source={resolved} theme={theme} onError={preview.fail} />
          </PreviewErrorBoundary>
        );
      }
    }
  }

  const sizeBytes = source ? sourceSize(source) : null;

  return (
    <section
      className={[styles.root, className].filter(Boolean).join(" ")}
      aria-label={label}
    >
      <header className={styles.toolbar}>
        <span className={styles.name}>{source ? sourceName(source) : "No file"}</span>
        <button
          type="button"
          className={styles.toggle}
          aria-expanded={panelOpen}
          aria-controls={panelId}
          onClick={() => setPanelOpen((open) => !open)}
        >
          {panelOpen ? "Hide details" : "Show details"}
        </button>
      </header>

      <div className={styles.body}>
        <div className={styles.viewer}>{renderBody()}</div>

        <aside id={panelId} className={styles.panel} hidden={!panelOpen} aria-label="File details">
          <dl className={styles.details}>
            <dt>Name</dt>
            <dd>{source ? sourceName(source) : "—"}</dd>
            <dt>Size</dt>
            <dd>{sizeBytes === null ? "Unknown" : formatBytes(sizeBytes)}</dd>
            <dt>Type</dt>
            <dd>{handler?.label ?? "Not detected"}</dd>
            <dt>Status</dt>
            <dd>{preview.status}</dd>
          </dl>
        </aside>
      </div>
    </section>
  );
}
