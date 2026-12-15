# Changelog

## 0.2.0

- Viewers publish controls through a `ViewerSession`. `ViewerControlsBar` draws them anywhere.
- PDF viewer: page navigation, zoom, and rotation are available to an external toolbar.
- Image viewer: zoom, rotate, and crop, with a produced crop available as a download.
- Video player exposes its element and playback time to companions. Companions are dispatched by handler id.
- ZIP extraction streams and counts real decompressed bytes. Zero compressed size with content is rejected.
  Paths nested more than 128 levels deep are rejected.
- Archive tree building is iterative, and a file that shares a path with a folder is labeled "(file)".
- Truncated text reads never split a UTF-8 character.
- Fixed: `<style>` blocks in `<head>` were removed even when styles were kept.
- New exports: `formatTime`, `parseTime`, `utf8SafeEnd`, `createViewerSession`, `useViewerSession`,
  `ViewerControlsBar`, `ARCHIVE_LIMITS`, `ArchiveLimitError`.
- Packaged as a workspace package with its own tests and typecheck.
