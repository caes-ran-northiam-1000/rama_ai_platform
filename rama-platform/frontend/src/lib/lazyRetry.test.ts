import { describe, expect, it } from 'vitest'
import { isChunkLoadError } from './lazyRetry'

describe('isChunkLoadError', () => {
  it('detects vite/webpack chunk load failures', () => {
    expect(isChunkLoadError(new Error('Failed to fetch dynamically imported module: https://x/chunk.js'))).toBe(true)
    expect(isChunkLoadError(new Error('Importing a module script failed.'))).toBe(true)
    expect(isChunkLoadError(new Error('Loading chunk 42 failed.'))).toBe(true)
    const named = new Error('boom'); named.name = 'ChunkLoadError'
    expect(isChunkLoadError(named)).toBe(true)
  })

  it('rejects ordinary errors and non-errors', () => {
    expect(isChunkLoadError(new Error('network down'))).toBe(false)
    expect(isChunkLoadError('string error')).toBe(false)
    expect(isChunkLoadError(null)).toBe(false)
    expect(isChunkLoadError(undefined)).toBe(false)
  })
})
