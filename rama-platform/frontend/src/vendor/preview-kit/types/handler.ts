import type { ComponentType } from "react";

/**
 * Broad category used for grouping and for fallback behavior.
 * Handlers may add their own categories via `category: string` in plugins,
 * but built-ins stick to these.
 */
export type PreviewCategory =
  | "document"
  | "audio"
  | "video"
  | "image"
  | "archive"
  | "data"
  | "model3d"
  | "text";

/** A file as the library sees it. Accepts browser Files, Blobs, or URLs. */
export type PreviewSource =
  | { kind: "file"; file: File }
  | { kind: "blob"; blob: Blob; name: string }
  | { kind: "url"; url: string; name: string };

/** Result of detection. `mime` is best-effort and may be undefined. */
export interface DetectedType {
  /** Handler id that should render this file. */
  handlerId: string;
  category: PreviewCategory;
  /** Canonical extension without the dot, lowercase, e.g. "pdf". */
  extension: string;
  mime?: string;
  /** 0–1. Magic-byte matches score higher than extension-only matches. */
  confidence: number;
}

/** Props every viewer component receives from the library. */
export interface ViewerProps {
  source: PreviewSource;
  /** Resolved theme, so viewers don't each have to read context. */
  theme: "light" | "dark";
  /** Called when the viewer hits an unrecoverable error. */
  onError: (error: Error) => void;
  /** Called when the viewer finishes its initial load. */
  onReady?: () => void;
}

/**
 * Handler descriptor. Built-in handlers and plugins both implement this.
 * `load` is a dynamic import, so the viewer's code is only fetched when needed.
 */
export interface PreviewHandler {
  /** Unique id, e.g. "pdf", "audio", "acme-cad". Built-ins are unprefixed. */
  id: string;
  /** Human-readable name shown in fallback UI and devtools. */
  label: string;
  category: PreviewCategory;
  /** Lowercase extensions without the dot. */
  extensions: readonly string[];
  mimeTypes?: readonly string[];
  /**
   * Optional byte check. Receives the first `signatureBytes` bytes of the file.
   * Return true if the bytes match this handler's format.
   */
  detect?: (head: Uint8Array) => boolean;
  /** Bytes needed for `detect`. Defaults to 16 if omitted. */
  signatureBytes?: number;
  /**
   * Higher wins when several handlers match. Built-ins use 0–100.
   * Plugins should default to 50 unless they need to override a built-in.
   */
  priority?: number;
  /** Lazy loader. Returns the viewer component. */
  load: () => Promise<{ default: ComponentType<ViewerProps> }>;
}

/** Options accepted by <PreviewPane> and the plugin system. */
export interface PreviewOptions {
  /** Extra handlers. Override built-ins with the same `id`. */
  plugins?: readonly PreviewHandler[];
  /** Renders when no handler matches or loading fails. */
  fallback?: ComponentType<FallbackProps>;
  /** Limit for reading bytes during detection, in bytes. */
  maxDetectBytes?: number;
}

export interface FallbackProps {
  source: PreviewSource;
  reason: "unsupported" | "error" | "loading";
  error?: Error;
  /** Detection result, when one was made. */
  detected?: DetectedType | null;
}
