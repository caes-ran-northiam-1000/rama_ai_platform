import { z } from 'zod'
import { LIMITS } from './limits'

export const ArtifactEnvelope = z.object({
  type: z.string().min(1).max(48),
  id: z.string().min(1).max(64),
  version: z.union([z.literal('1.0'), z.literal('1'), z.string().regex(/^\d+(\.\d+)?$/)]).transform(v => String(v)),
  title: z.string().max(LIMITS.title),
  summary: z.string().max(LIMITS.summary),
  spec: z.record(z.string(), z.unknown()),
})
export type ArtifactEnvelope = z.infer<typeof ArtifactEnvelope>
