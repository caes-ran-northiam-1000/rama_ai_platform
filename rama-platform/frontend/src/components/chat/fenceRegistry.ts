import type { ComponentType } from 'react'

/**
 * Fence renderer registry — keyed by language (e.g. 'mermaid').
 *
 * `reserve` = skeleton height while streaming; `load` = lazy-chunk prefetch
 * thunk called by FenceStub as soon as a rich fence starts streaming.
 *
 * Registration is explicit via registerFence() in ./fences, which Markdown.tsx
 * imports directly — consumers no longer depend on import order or on every
 * entry point remembering a side-effect import.
 */
export type FenceDef = {
  component: ComponentType<{ code: string; complete: boolean; lang?: string }>
  reserve: number
  load?: () => unknown
}

const registry = new Map<string, FenceDef>()

export function registerFence(lang: string, def: FenceDef): void {
  registry.set(lang, def)
}

export function getFence(lang: string): FenceDef | undefined {
  return registry.get(lang)
}

/** Compat view for existing `fenceRegistry[lang]` lookups. */
export const fenceRegistry: Record<string, FenceDef> = new Proxy({} as Record<string, FenceDef>, {
  get: (_target, prop: string) => registry.get(prop),
  has: (_target, prop: string) => registry.has(prop),
  ownKeys: () => [...registry.keys()],
  getOwnPropertyDescriptor: () => ({ enumerable: true, configurable: true }),
})
