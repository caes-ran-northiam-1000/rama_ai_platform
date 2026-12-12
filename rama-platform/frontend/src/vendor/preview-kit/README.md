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

## Development

```bash
npm install
npm run dev
npm run typecheck
npm test
npm run build
```

See [getting started](docs/getting-started.md), [supported formats](docs/supported-formats.md), [plugins](docs/plugins.md), and [accessibility](docs/accessibility.md).
