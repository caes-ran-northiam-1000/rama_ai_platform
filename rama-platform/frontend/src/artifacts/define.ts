import type { ComponentType } from 'react'
import type { z } from 'zod'

export type RuntimeClass = 'dom' | 'canvas2d' | 'webgl' | 'worker' | 'sandbox'
export interface RendererProps<T> { spec: T; theme?: 'light' | 'dark'; content?: string; dark?: boolean }
export interface ArtifactDefinition<S extends z.ZodType = z.ZodType> {
  type: string; label: string; runtime: RuntimeClass
  schema: S
  load: () => Promise<{ default: ComponentType<RendererProps<z.output<S>>> }>
}
export const defineArtifact = <S extends z.ZodType>(def: ArtifactDefinition<S>) => def
