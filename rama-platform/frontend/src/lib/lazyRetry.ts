import { lazy, type ComponentType, type LazyExoticComponent } from 'react'

// Vite emits content-hashed chunk names; after a deploy the old names 404
// and the dynamic import() rejects. Retry briefly so a transient network
// blip doesn't dead-end the surface — a persistent failure reaches the
// surface error boundary, whose reload picks up the new index.html.
const CHUNK_ERROR = /dynamically imported module|Importing a module script|ChunkLoadError|Loading chunk|error loading dynamically/i

export function isChunkLoadError(err: unknown): boolean {
  return err instanceof Error && (err.name === 'ChunkLoadError' || CHUNK_ERROR.test(err.message))
}

export function lazyWithRetry(
  factory: () => Promise<{ default: ComponentType }>,
  retries = 2,
): LazyExoticComponent<ComponentType> {
  return lazy(async () => {
    for (let attempt = 0; ; attempt++) {
      try {
        return await factory()
      } catch (err) {
        if (attempt >= retries || !isChunkLoadError(err)) throw err
        await new Promise(resolve => setTimeout(resolve, 500 * (attempt + 1)))
      }
    }
  })
}
