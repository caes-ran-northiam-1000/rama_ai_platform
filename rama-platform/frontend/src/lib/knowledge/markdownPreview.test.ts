import { describe, expect, it, vi } from 'vitest'
import { fetchCompleteMarkdownPreview } from './markdownPreview'

describe('fetchCompleteMarkdownPreview', () => {
  it('finishes paginated records when a response cursor does not advance', async () => {
    const fullText = Array.from({ length: 450_000 }, () => '🧠').join('')
    const characters = Array.from(fullText)
    const offsets: number[] = []
    const loadPage = vi.fn(async (pageSize: number, offset: number) => {
      offsets.push(offset)
      const end = Math.min(offset + pageSize, characters.length)
      return {
        text: characters.slice(offset, end).join(''),
        truncated: end < characters.length,
        offset_chars: offset,
        next_offset_chars: offset,
      }
    })

    await expect(fetchCompleteMarkdownPreview(loadPage, 200_000))
      .resolves.toBe(fullText)
    expect(offsets).toEqual([0, 200_000, 400_000])
    expect(loadPage).toHaveBeenCalledTimes(3)
  })

  it('reports an empty truncated page rather than looping forever', async () => {
    await expect(fetchCompleteMarkdownPreview(async () => ({
      text: '',
      truncated: true,
      offset_chars: 0,
      next_offset_chars: 0,
    }))).rejects.toThrow('empty page')
  })
})
