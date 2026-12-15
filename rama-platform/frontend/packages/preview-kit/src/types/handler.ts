import type { ComponentType } from "react";
import type { ResolvedTheme } from "../core/theme/ThemeProvider";
import type { ViewerSession } from "../core/viewerSession";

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

/**
 * Controls a viewer publishes so they can be shown outside the viewer, for
 * example in an app's toolbar. Every member is optional; a viewer only
 * publishes what it supports.
 */
export interface ViewerControls {
  page?: { current: number; total: number; go: (page: number) => void };
  zoom?: { label: string; canIn: boolean; canOut: boolean; in: () => void; out: () => void };
  rotate?: { left: () => void; right: () => void };
  crop?: { active: boolean; toggle: () => void };
}

/**
 * Where viewer controls are drawn.
 * - "inline": the viewer draws its own toolbar (default, works standalone).
 * - "external": the host draws `ViewerControlsBar` elsewhere, and viewers hide
 *   the navigation, zoom, rotate, and crop buttons they would otherwise draw.
 */
export type ControlsPlacement = "inline" | "external";

/** Props every viewer component receives from the library. */
export interface ViewerProps {
  source: PreviewSource;
  /** Resolved theme, so viewers don't each have to read context. */
  theme: "light" | "dark";
  /** Called when the viewer hits an unrecoverable error. */
  onError: (error: Error) => void;
  /** Called when the viewer finishes its initial load. */
  onReady?: () => void;
  /** Shared state with the host: published controls, media time, and crops. */
  session?: ViewerSession;
}

/** Props for a companion component, rendered beside the viewer of one handler type. */
export interface CompanionProps {
  source: PreviewSource;
  session: ViewerSession;
  theme: ResolvedTheme;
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
  /**
   * Host components keyed by handler id (for example `{ video: VideoReviewer }`).
   * Each renders beside the viewer whenever a file of that handler type is open.
   * Use a stable reference, as with `plugins`.
   */
  companions?: Readonly<Record<string, ComponentType<CompanionProps>>>;
  /** Where viewer controls are drawn. Defaults to "inline". Ignored when `session` is given. */
  controlsPlacement?: ControlsPlacement;
  /**
   * A session the host created, so it can draw `ViewerControlsBar` with the same state.
   * Create one per source, as with `createViewerSession`.
   */
  session?: ViewerSession;
}

export interface FallbackProps {
  source: PreviewSource;
  reason: "unsupported" | "error" | "loading";
  error?: Error;
  /** Detection result, when one was made. */
  detected?: DetectedType | null;
}
