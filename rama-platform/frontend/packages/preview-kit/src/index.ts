// ── Components ────────────────────────────────────────────────────────────
export { PreviewPane } from "./core/PreviewPane";
export type { PreviewPaneProps } from "./core/PreviewPane";
export { FallbackView } from "./core/errors/FallbackView";
export { PreviewErrorBoundary } from "./core/errors/PreviewErrorBoundary";
export type { PreviewErrorBoundaryProps } from "./core/errors/PreviewErrorBoundary";

// ── Hooks ─────────────────────────────────────────────────────────────────
export { useFilePreview } from "./core/useFilePreview";
export type {
  FilePreview,
  PreviewStatus,
  UseFilePreviewOptions,
} from "./core/useFilePreview";

// ── Theme ─────────────────────────────────────────────────────────────────
export { ThemeProvider, useTheme } from "./core/theme/ThemeProvider";
export type {
  ThemePreference,
  ResolvedTheme,
  ThemeProviderProps,
} from "./core/theme/ThemeProvider";

// ── Registry and plugins ──────────────────────────────────────────────────
export { createRegistry, BUILTIN_HANDLERS } from "./core/registry";
export type { Registry, ViewerComponent } from "./core/registry";
export { mergeHandlers, validatePlugin } from "./core/plugins";

// ── Built-in handlers (for reuse or wrapping in a plugin) ────────────────
export { textHandler } from "./handlers/text";
export { markdownHandler } from "./handlers/markdown";
export { structuredHandler } from "./handlers/structured";
export { imageHandler } from "./handlers/image";
export { audioHandler } from "./handlers/audio";
export { videoHandler } from "./handlers/video";
export { pdfHandler } from "./handlers/pdf";
export { docxHandler } from "./handlers/docx";
export { xlsxHandler } from "./handlers/xlsx";
export { rtfHandler } from "./handlers/rtf";
export { htmlHandler } from "./handlers/html";
export { pptxHandler } from "./handlers/pptx";
export { archiveHandler } from "./handlers/archive";
export { model3dHandler } from "./handlers/model3d";

// ── Detection ─────────────────────────────────────────────────────────────
export {
  detectFileType,
  readDetectionBytes,
  extensionOf,
} from "./detect";
export type { DetectOptions } from "./detect";
export { SIGNATURES, matchesAt } from "./detect/signatures";
export { classifyZipEntries, readZipEntryNames } from "./detect/ooxml";
export type { OoxmlKind } from "./detect/ooxml";

// ── Types ─────────────────────────────────────────────────────────────────
export type {
  PreviewCategory,
  PreviewSource,
  DetectedType,
  ViewerProps,
  PreviewHandler,
  PreviewOptions,
  FallbackProps,
} from "./types";

// ── Utilities ─────────────────────────────────────────────────────────────
export { formatBytes } from "./utils/format";
export { sourceName, sourceSize, sourceBlob } from "./utils/source";

// ── Reusable UI primitives and hooks ───────────────────────────────────────
export { IconButton } from "./components/IconButton";
export type { IconButtonProps } from "./components/IconButton";
export { LiveRegion } from "./components/LiveRegion";
export type { LiveRegionProps } from "./components/LiveRegion";
export { Slider } from "./components/Slider";
export type { SliderProps } from "./components/Slider";
export { Toolbar } from "./components/Toolbar";
export type { ToolbarProps } from "./components/Toolbar";
export { useReducedMotion } from "./hooks/useReducedMotion";
export { useKeyboardShortcuts } from "./hooks/useKeyboardShortcuts";
export type { KeyboardShortcut } from "./hooks/useKeyboardShortcuts";
export { useWorker } from "./hooks/useWorker";
export type { WorkerFactory } from "./hooks/useWorker";
export { Playlist } from "./handlers/audio/Playlist";
export type { PlaylistItem, PlaylistProps } from "./handlers/audio/Playlist";
export { Waveform } from "./handlers/audio/Waveform";
export type { WaveformProps } from "./handlers/audio/Waveform";
export { Timeline } from "./handlers/video/Timeline";
export type { TimelineProps } from "./handlers/video/Timeline";
export { parseSrt, srtToVtt } from "./handlers/video/subtitles/srt";
export { parseVtt } from "./handlers/video/subtitles/vtt";
export type { SubtitleCue } from "./handlers/video/subtitles/vtt";
export { CropTool } from "./handlers/image/CropTool";
export type { CropToolProps } from "./handlers/image/CropTool";
export { readUint16LE, readUint32LE, concatBytes, toArrayBuffer } from "./utils/bytes";

// ── Viewer session, controls, and companions ────────────────────────────────
export { createViewerSession, useViewerSession } from "./core/viewerSession";
export type { ViewerSession, ViewerSessionSnapshot } from "./core/viewerSession";
export { ViewerControlsBar } from "./components/ViewerControlsBar";
export type { ViewerControlsBarProps } from "./components/ViewerControlsBar";
export type {
  ViewerControls,
  ControlsPlacement,
  CompanionProps,
} from "./types/handler";

// ── Time and text helpers ───────────────────────────────────────────────────
export { formatTime, parseTime, TIME_FALLBACK } from "./utils/time";
export { utf8SafeEnd } from "./utils/utf8";

// ── Archive limits ──────────────────────────────────────────────────────────
export { LIMITS as ARCHIVE_LIMITS, ArchiveLimitError } from "./handlers/archive/safety";
