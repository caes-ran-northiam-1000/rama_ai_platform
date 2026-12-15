import { describe, expect, it } from 'vitest'
import { chartFenceHtml, escapeAttr } from '../../../components/chat/renderers/richEditorChart'
import { validateImageFile, MAX_IMAGE_BYTES } from '../../../components/chat/renderers/RichEditor'
import { parseMarkdown } from '../model'
import { encodeChartFence } from '../chartBlock'

describe('chart block markdown bridge', () => {
  it('turns a chart fence into a data-carrying element and back to the same spec', () => {
    const fence = encodeChartFence({ id: 'mix', caption: 'Mix "2026"', spec: { data: [{ type: 'pie' }] } })
    const body = fence.split('\n').slice(1, -1).join('\n')
    const html = chartFenceHtml(body)!
    expect(html).toContain('data-chart-block')
    expect(html).toContain('data-id="mix"')
    expect(html).toContain('data-caption="Mix &quot;2026&quot;"')
    const attr = /data-spec="([^"]*)"/.exec(html)![1].replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&')
    expect(JSON.parse(attr)).toEqual({ data: [{ type: 'pie' }] })
  })

  it('returns null for a chart fence that is not valid', () => {
    expect(chartFenceHtml('not json')).toBeNull()
  })

  it('escapes attribute-breaking characters', () => {
    expect(escapeAttr('"><x&')).toBe('&quot;&gt;&lt;x&amp;')
  })

  it('keeps chart fences as chart blocks when parsed for export', () => {
    const [block] = parseMarkdown(encodeChartFence({ id: 'a', spec: { data: [] } }))
    expect(block.kind).toBe('chart')
  })
})

describe('image insertion checks', () => {
  const file = (type: string, size: number) => ({ name: `image.${type.split('/')[1] || 'bin'}`, type, size }) as File

  it('accepts mainstream and modern browser image formats under the size limit', () => {
    expect(validateImageFile(file('image/png', 1000))).toBeNull()
    expect(validateImageFile(file('image/jpeg', 1000))).toBeNull()
    expect(validateImageFile(file('image/gif', 1000))).toBeNull()
    expect(validateImageFile(file('image/webp', 1000))).toBeNull()
    expect(validateImageFile(file('image/svg+xml', 1000))).toBeNull()
    expect(validateImageFile(file('image/avif', 1000))).toBeNull()
    expect(validateImageFile(file('image/heic', 1000))).toBeNull()
  })

  it('rejects unsupported and oversize files with a reason', () => {
    expect(validateImageFile(file('application/pdf', 10))).toMatch(/Choose a PNG/)
    expect(validateImageFile(file('image/png', MAX_IMAGE_BYTES + 1))).toMatch(/10 MB/)
  })
})
