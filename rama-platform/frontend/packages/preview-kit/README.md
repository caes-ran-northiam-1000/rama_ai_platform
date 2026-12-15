# preview-kit

A React component library for previewing common document, text, image, audio, video, archive, and 3D file formats. Preview handlers are lazy-loaded, file types are detected from file names and signatures, and custom handlers can be registered as plugins.

## Requirements

- React 18.2 or React 19, with the matching `react-dom` version.
- Node.js 20 or newer for development and builds.

## Install

```bash
npm install preview-kit
```

The package bundles its built-in viewers as separate chunks and exposes its combined stylesheet as `preview-kit/style.css`. Import that stylesheet once in your app. React and React DOM are peer dependencies.

## Quick start

```tsx
import { useState } from "react";
import { PreviewPane, type PreviewSource } from "preview-kit";
import "preview-kit/style.css";

export function FilePreview() {
  const [source, setSource] = useState<PreviewSource | null>(null);

  return (
    <section>
      <input
        type="file"
        onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          setSource(file ? { kind: "file", file } : null);
        }}
      />
      <div style={{ height: 640 }}>
        <PreviewPane source={source} theme="system" />
      </div>
    </section>
  );
}
```

`PreviewPane` fills its parent. Give the parent a height so the viewer has room to render. URL sources are fetched by the hook before byte-based detection; for cross-origin URLs, the host must permit CORS.

## Viewer controls and companions

A viewer publishes the controls it supports (page navigation, zoom, rotate, crop) through a
`ViewerSession`. Pass `controlsPlacement="external"` to `PreviewPane`, or a session you created
with `createViewerSession("external")`, and draw the controls anywhere with `ViewerControlsBar`.
Viewers then hide their own duplicate controls.

Companions are host components rendered beside the viewer for one handler type:

```tsx
const companions = { video: VideoReviewer };
<PreviewPane source={source} companions={companions} />
```

`companions` is keyed by handler id, so a new format needs no change to the host's rendering.

## Archive limits

ZIP extraction streams decompressed output and counts real bytes. Declared sizes in headers are
only a fast pre-check, because they can be wrong. Limits are exported as `ARCHIVE_LIMITS`.

## Development

```bash
npm install
npm run dev
npm run typecheck
npm test
npm run build
```

Run the package tests with `npm test` and typecheck with `npm run typecheck`.

See [getting started](docs/getting-started.md), [supported formats](docs/supported-formats.md), [plugins](docs/plugins.md), and [accessibility](docs/accessibility.md).
