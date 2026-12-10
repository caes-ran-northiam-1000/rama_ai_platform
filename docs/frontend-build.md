# Frontend build notes

## Bundle layout

The chat page now lazy-loads the generated welcome-question bank only when the
empty-chat welcome panel is visible. Artifact renderers are imported through
static lazy import paths, and heavy editor, plotting, map, and molecular
dependencies are separated from the main application bundle.

Build on this checkout with:

```bash
cd rama-platform/frontend
NODE_OPTIONS=--max-old-space-size=6144 npm run build
```

The larger Node heap is needed for this application's full dependency graph.
Specialized renderers can still have large compressed files, but they load only
when the matching renderer is opened.

## Warnings reviewed

- The malformed `.obj-lib-toggle` CSS declarations were removed. The related
  PostCSS warning no longer appears.
- Rollup reports misplaced `@__PURE__` annotations in installed Zod 4 files.
  Rollup strips those comments; it does not alter the library code.
- Vite reports Node built-ins imported by Pyodide's module. Pyodide runs in a
  dedicated browser worker and fetches its runtime assets from the versioned
  Pyodide CDN path in `pyodide.worker.ts`. This warning comes from Pyodide's
  cross-environment package entry.
- 3Dmol contains an `eval` call in its distributed build for callback strings.
  It is isolated in the molecular renderer's lazy chunk; review again before
  allowing untrusted callback strings to reach that library.

The app build should keep these upstream warnings visible so dependency
upgrades can be reviewed instead of silently suppressing them.
