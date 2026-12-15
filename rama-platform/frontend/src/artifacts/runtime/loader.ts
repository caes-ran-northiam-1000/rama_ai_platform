import type { ComponentType } from 'react'
import { getDefinition } from '../registry'

type Renderer = ComponentType<any>
const loaded = new Map<string, Renderer>()
const pending = new Map<string, Promise<Renderer>>()

/** Resolve a renderer lazily and deduplicate concurrent imports. */
export function rendererFor(type: string): Renderer {
  const existing = loaded.get(type)
  if (existing) return existing
  const definition = getDefinition(type)
  if (!definition) throw new Error(`Unknown artifact renderer: ${type}`)
  // React.lazy-compatible component. The actual module is cached by the
  // registry's import promise and preloaded below when the envelope streams.
  const LazyRenderer = lazyFor(type, definition.load)
  loaded.set(type, LazyRenderer)
  return LazyRenderer
}

function lazyFor(type: string, load: () => Promise<{ default: Renderer }>): Renderer {
  // Avoid a static React.lazy import cycle in this small registry adapter.
  const React = requireReact()
  return React.lazy(() => {
    let request = pending.get(type)
    if (!request) {
      request = load().then(module => module.default)
      pending.set(type, request)
      request.catch(() => pending.delete(type))
    }
    return request.then(component => ({ default: component }))
  }) as Renderer
}

function requireReact(): typeof import('react') {
  // React is an ESM dependency; a normal static import is tree-shaken and
  // does not eagerly load any renderer chunks.
  return ReactModule
}

import * as ReactModule from 'react'

export function preloadRenderer(type: string): void {
  const definition = getDefinition(type)
  if (!definition || pending.has(type)) return
  const request = definition.load().then(module => module.default)
  pending.set(type, request)
  request.catch(() => pending.delete(type))
}
