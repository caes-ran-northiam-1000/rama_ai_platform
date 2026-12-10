# External URL inventory

Every non-same-origin resource the frontend can touch, what it's for, and
why the CSP allows it. Audited 2026-12-02 against `src/` + `index.html`.

## Runtime-fetched (connect-src / worker-src)

| URL / origin | Used by | Why external | CSP directive |
|---|---|---|---|
| `https://cdn.jsdelivr.net/pyodide/v314.0.8/full/` | `renderers/pyodideRuntime.ts` | Pyodide runtime + stdlib wheels load from CDN on first Python render; pinned to installed package version | `script-src 'wasm-unsafe-eval'` + `connect-src https:` |
| `https://demotiles.maplibre.org/style.json` | `renderers/GeoMap.tsx` | Demo vector-map style for `spec:map` artifacts | `connect-src https:` + `img-src https:` (tiles) |
| User-supplied artifact URLs (`spec.src`, image `src`) | `ImagePreview`, media renderers | Model/user content may reference https media; gated by `isSafeMediaUrl`/`isSafeImageSrc` (https/blob only, SVG data-URIs rejected) | `img-src https: data: blob:` · `media-src https: blob:` |

## User-configured (not app-called)

| Origin | Used by | Note |
|---|---|---|
| `https://api.openai.com/v1` | `ModelsPage.tsx` | Default placeholder in the model-provider form; the app never calls it — the user's backend does. Documented so nobody "cleans it up" as dead code. |

## Same-origin only (no external surface)

- API: `/api/*` via `lib/api/http.ts` (`connect-src 'self'`)
- Workers: `new Worker(new URL(...))` + `?worker` imports → blob/same-origin (`worker-src 'self' blob:`)
- Fonts: bundled `public/fonts` (`font-src 'self' data:`)
- Service worker: `/sw.js` same-origin, caches shell only — API calls are network-only by design (see `docs/OFFLINE.md`)

## Test fixtures (never shipped to prod paths)

`example.com`, `x.test`, `EXAMPLE.com` appear only in unit tests and doc
examples — no runtime fetches.

## CSP summary (`index.html`)

`default-src 'self'` · `script-src 'self' 'wasm-unsafe-eval' 'unsafe-eval'`
(Pyodide WASM + 3dmol's eval) · `connect-src 'self' https: blob:` ·
`img/media-src 'self' https: data:/blob:` · `worker-src 'self' blob:` ·
`object-src 'none'` · `frame-ancestors 'self'`

The only truly external runtime dependencies are **jsdelivr (Pyodide)** and
**maplibre demo tiles**. If either becomes a problem, the fix is self-hosting
Pyodide assets and a tile/style endpoint — both are single-point swaps.
