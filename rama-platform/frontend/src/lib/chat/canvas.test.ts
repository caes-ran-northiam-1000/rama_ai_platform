// @vitest-environment jsdom
import { describe, it, expect, beforeEach } from 'vitest'

// jsdom here exposes no localStorage — install a minimal shim.
class MemStorage {
  private m = new Map<string, string>()
  get length() { return this.m.size }
  key(i: number) { return [...this.m.keys()][i] ?? null }
  getItem(k: string) { return this.m.has(k) ? this.m.get(k)! : null }
  setItem(k: string, v: string) { this.m.set(k, String(v)) }
  removeItem(k: string) { this.m.delete(k) }
  clear() { this.m.clear() }
}
const mem = new MemStorage()
Object.defineProperty(globalThis, 'localStorage', { value: mem, configurable: true })
Object.defineProperty(window, 'localStorage', { value: mem, configurable: true })
import { sanitizeSpec,
  blockHash, buildBlocks, canvasKindOf, collapseBlocks, diffLines, diffHunks, applyHunkSelection, diffStats,
  exportPayload, inferLanguageFromArtifact, isSafeImageSrc, isSafeMediaUrl,
  normalizeCanvasContent, parseDelimited, parseFence, parseJson, syncState,
  normalizeThreadId, selectActiveThreadItems, selectThreadItems, unwrapFence, versionOf,
} from './canvas'
import { createDraftStorage } from '../../hooks/useLocalDrafts'
import { IncrementalScanner } from '../../components/chat/scanBlocks'
import { scanBlocks } from '../../components/chat/StreamingMarkdown'
import { resolveContextRefs } from './contextRefs'
import { compile, ExprError } from '../../artifacts/runtime/expr'
import type { Artifact } from '../../types'

function artifact(partial: Partial<Artifact>): Artifact {
  return {
    id: 'a1', title: 'T', kind: 'document', content: '', updatedAt: '2026-01-01T00:00:00Z',
    ...partial,
  } as Artifact
}

describe('parseFence / unwrapFence', () => {
  it('extracts language and code from a single fence', () => {
    expect(parseFence('```python\nprint(1)\n```')).toEqual({ language: 'python', code: 'print(1)' })
  })
  it('returns null without a fence and unwraps unchanged', () => {
    expect(parseFence('plain text')).toBeNull()
    expect(unwrapFence('plain text')).toBe('plain text')
  })
})

describe('normalizeCanvasContent', () => {
  it('strips one enclosing fence and trims', () => {
    expect(normalizeCanvasContent('```ts\nconst x = 1\n```\n')).toBe('const x = 1')
    expect(normalizeCanvasContent('  hello  ')).toBe('hello')
  })
})

describe('diffLines / diffStats', () => {
  it('marks adds, removes and unchanged lines', () => {
    const lines = diffLines('a\nb\nc', 'a\nx\nc')
    expect(lines.map(l => l.type)).toEqual(['same', 'remove', 'add', 'same'])
    const stats = diffStats(lines)
    expect(stats).toEqual({ added: 1, removed: 1, unchanged: 2 })
  })
  it('handles empty sides', () => {
    // '' splits to a single empty line, which diffs as one removal.
    expect(diffStats(diffLines('', 'x\ny'))).toEqual({ added: 2, removed: 1, unchanged: 0 })
  })
})

describe('blocks', () => {
  it('splits on headings and collapses blank runs', () => {
    const blocks = buildBlocks('# One\n\ntext\n\n\n# Two')
    expect(blocks).toHaveLength(2)
    expect(collapseBlocks('a\n\n\n\nb')).toBe('a\n\nb')
  })
  it('blockHash is stable and content-sensitive', () => {
    expect(blockHash('abc')).toBe(blockHash('abc'))
    expect(blockHash('abc')).not.toBe(blockHash('abd'))
    expect(blockHash('abc')).toMatch(/^[0-9a-f]{8}$/)
  })
})

describe('parseJson / parseDelimited', () => {
  it('parses json and reports errors', () => {
    expect(parseJson('{"a":1}')).toEqual({ ok: true, value: { a: 1 } })
    expect(parseJson('{bad').ok).toBe(false)
  })
  it('parses csv with quotes and newlines', () => {
    expect(parseDelimited('a,b\n"x,y",2\n')).toEqual([['a', 'b'], ['x,y', '2']])
  })
})

describe('exportPayload', () => {
  it('unwraps fences for code kinds and keeps documents raw', () => {
    const code = exportPayload('code', '```js\nlet a=1\n```', 'js')
    expect(code.body).toBe('let a=1')
    expect(code.extension).toBe('js')
    const doc = exportPayload('document', '# Hi', 'text')
    expect(doc.body).toBe('# Hi')
  })
  it('pretty-prints chart JSON', () => {
    const chart = exportPayload('chart', '{"data":[]}', 'json')
    expect(chart.body).toContain('\n')
  })
})

describe('thread workspace artifacts', () => {
  it('only includes active-thread, non-archived artifacts in a thread workspace', () => {
    const items = [
      artifact({ id: 'active', threadId: 'thread-1', updatedAt: '2026-03-03T00:00:00Z' }),
      artifact({ id: 'encoded', threadId: '"\\"thread-1\\""', updatedAt: '2026-03-02T00:00:00Z' }),
      artifact({ id: 'unassigned', updatedAt: '2026-03-04T00:00:00Z' }),
      artifact({ id: 'other-thread', threadId: 'thread-2' }),
      artifact({ id: 'archived', threadId: 'thread-1', archived: true }),
    ]

    expect(selectThreadItems(items, 'thread-1').map(item => item.id))
      .toEqual(['active', 'encoded'])
    expect(selectThreadItems(items, '').map(item => item.id)).toEqual([])
    expect(selectThreadItems(items, null)).toHaveLength(items.length)
  })

  it('treats deeply encoded empty thread IDs as global workspace items', () => {
    const encodedEmpty = Array.from({ length: 20 }, () => '')
      .reduce<string>(value => JSON.stringify(value), '')
    const items = [
      artifact({ id: 'legacy-global', threadId: encodedEmpty }),
      artifact({ id: 'global', threadId: '""' }),
      artifact({ id: 'thread', threadId: 'thread-1' }),
      artifact({ id: 'archived-global', threadId: encodedEmpty, archived: true }),
    ]

    expect(normalizeThreadId(encodedEmpty)).toBe('')
    expect(selectActiveThreadItems(items, encodedEmpty).map(item => item.id))
      .toEqual(['legacy-global', 'global'])
  })
})

describe('kinds and versions', () => {
  it('canvasKindOf maps artifact kinds', () => {
    expect(canvasKindOf(artifact({ kind: 'chart' }))).toBe('chart')
    expect(canvasKindOf(artifact({ kind: 'dataset' }))).toBe('data')
    expect(canvasKindOf(artifact({ kind: 'document' }))).toBe('document')
    expect(canvasKindOf(artifact({ spec: { kind: 'code' } }))).toBe('code')
    expect(canvasKindOf(artifact({ spec: { lang: 'python' } }))).toBe('code')
    expect(canvasKindOf(artifact({ spec: { lang: 'html' } }))).toBe('html')
  })

  it('inferLanguageFromArtifact prefers spec.lang then filename', () => {
    expect(inferLanguageFromArtifact(artifact({ spec: { lang: 'Rust' } }))).toBe('rust')
    expect(inferLanguageFromArtifact(artifact({ spec: { filename: 'app.tsx' } }))).toBe('tsx')
    expect(inferLanguageFromArtifact(artifact({}))).toBeUndefined()
  })
  it('versionOf returns current plus history', () => {
    const a = artifact({ content: 'new', versions: [{ content: 'old', savedAt: '2026-01-01' }] })
    const versions = versionOf(a)
    expect(versions.some(v => v.label === 'Current' && v.content === 'new')).toBe(true)
    expect(versions.some(v => v.content === 'old')).toBe(true)
  })
  it('syncState flags dirty drafts', () => {
    const a = artifact({ content: 'saved' })
    expect(syncState(a, 'saved')).toBe('saved')
    expect(syncState(a, 'edited')).toBe('dirty')
  })
})

describe('URL safety', () => {
  it('rejects javascript: and non-https media', () => {
    expect(isSafeImageSrc('javascript:alert(1)')).toBe(false)
    expect(isSafeImageSrc('https://x.test/a.png')).toBe(true)
    expect(isSafeImageSrc('data:image/png;base64,AAAA')).toBe(true)
    expect(isSafeImageSrc('data:image/svg+xml,<svg/>')).toBe(false)
    expect(isSafeMediaUrl('https://x.test/f.pdf')).toBe(true)
    expect(isSafeMediaUrl('http://x.test/f.pdf')).toBe(false)
  })
})

describe('draft storage', () => {
  beforeEach(() => window.localStorage.clear())
  it('round-trips, clears and survives errors', () => {
    const s = createDraftStorage('test.')
    s.write('k', 'hello')
    expect(s.read('k')).toBe('hello')
    s.clear('k')
    expect(s.read('k')).toBeNull()
    const huge = createDraftStorage('big.', 3)
    huge.write('k', 'toolong')
    expect(huge.read('k')).toBeNull()
  })
})

describe('expr compiler', () => {
  it('compiles arithmetic over named variables', () => {
    const fn = compile('x^2 + y', ['x', 'y'])
    expect(fn(3, 4)).toBe(13)
  })
  it('rejects unknown names and syntax', () => {
    expect(() => compile('z + 1', ['x'])).toThrow(ExprError)
    expect(() => compile('x +', ['x'])).toThrow()
  })
})

describe('sanitizeSpec', () => {
  it('passes plain objects through', () => {
    expect(sanitizeSpec({ kind: 'map', lat: 1 })).toEqual({ kind: 'map', lat: 1 })
  })
  it('rejects non-objects and oversized specs', () => {
    expect(sanitizeSpec('nope')).toBeUndefined()
    expect(sanitizeSpec(42)).toBeUndefined()
    expect(sanitizeSpec({ blob: 'x'.repeat(70 * 1024) })).toBeUndefined()
  })
  it('rejects deeply nested specs', () => {
    let v: unknown = {}
    for (let i = 0; i < 8; i++) v = { next: v }
    expect(sanitizeSpec(v)).toBeUndefined()
  })
})

describe('resolveContextRefs', () => {
  const arts: Artifact[] = [
    { id: 'a1', title: 'Brief', kind: 'document', content: 'hello world', updatedAt: '2026-01-01T00:00:00Z' },
    { id: 'a2', title: 'Data', kind: 'table', content: 'x,y\\n1,2', updatedAt: '2026-01-01T00:00:00Z' },
  ]
  it('expands @artifact:id into a context block', () => {
    const r = resolveContextRefs('compare @artifact:a2 with this', { artifacts: arts })
    expect(r.text).not.toContain('@artifact')
    expect(r.context).toContain('Referenced artifact')
    expect(r.context).toContain('x,y')
    expect(r.referenced.map(a => a.id)).toEqual(['a2'])
  })
  it('expands @selection to the selected artifact', () => {
    const r = resolveContextRefs('improve @selection', { artifacts: arts, selectionId: 'a1' })
    expect(r.context).toContain('Current selection')
    expect(r.context).toContain('hello world')
  })
  it('ignores unknown ids and plain text', () => {
    const r = resolveContextRefs('nothing here', { artifacts: arts })
    expect(r.context).toBe('')
    expect(r.text).toBe('nothing here')
    const u = resolveContextRefs('see @artifact:nope', { artifacts: arts })
    expect(u.context).toBe('')
  })
})

describe('diffHunks/applyHunkSelection', () => {
  it('rejects a single hunk back to original', () => {
    const before = 'a\nb\nc\nd\ne\nf\ng\nh'
    const after = 'a\nB\nc\nd\ne\nf\nG\nh'
    const lines = diffLines(before, after)
    const hunks = diffHunks(lines)
    expect(hunks.length).toBe(2)
    const out = applyHunkSelection(lines, new Set([0]))
    expect(out).toBe('a\nb\nc\nd\ne\nf\nG\nh')
  })
  it('accepts all when reject set is empty', () => {
    const before = 'x\ny'
    const after = 'x\nY\nz'
    const lines = diffLines(before, after)
    expect(applyHunkSelection(lines, new Set())).toBe(after)
  })
})

describe('IncrementalScanner parity with scanBlocks', () => {
  const cases = [
    'hello world',
    'para one\n\npara two\n\n- a\n- b\n\ntext',
    '```python\nprint(1)\n```\n\nafter',
    'intro\n\n```mermaid\ngraph TD\nA-->B\n```\n\noutro',
    'text\n\n```chart\n{"a":1}\n',           // unclosed fence at EOF
    '- item1\n\n  continuation\n- item2\n\npara',
    'a\n\n\n\nb',
    '```js\ncode\n```\n```py\nx\n```',
    'no trailing newline ```mermaid\ngraph',
    'table | a | b |\n|---|---|\n| 1 | 2 |',
    '> quote\n> more\n\nend',
  ]
  it.each(cases)('matches scanBlocks for %j', src => {
    const sc = new IncrementalScanner()
    sc.feed(src)
    expect(sc.chunks()).toEqual(scanBlocks(src))
  })
  it('matches at every prefix when fed byte-by-byte', () => {
    const src = 'intro\n\n```mermaid\ngraph TD\nA-->B\n```\n\n- x\n- y\n\ntail ```js\ncode\n```'
    const sc = new IncrementalScanner()
    const full = new IncrementalScanner()
    for (let i = 1; i <= src.length; i++) {
      sc.feed(src.slice(0, i))
      full.feed(src.slice(0, i))
      expect(sc.chunks()).toEqual(scanBlocks(src.slice(0, i)))
    }
  })
  it('matches at random chunk boundaries', () => {
    const src = '# Title\n\npara with **bold** and `code`\n\n```chart\n{"type":"bar","data":[{"x":1,"y":2}]}\n```\n\n1. one\n2. two\n\nfinal para'
    let seed = 42
    const rand = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff
    const sc = new IncrementalScanner()
    let pos = 0
    while (pos < src.length) {
      pos = Math.min(src.length, pos + 1 + Math.floor(rand() * 17))
      sc.feed(src.slice(0, pos))
      expect(sc.chunks()).toEqual(scanBlocks(src.slice(0, pos)))
    }
  })
})

describe('routedCapabilities', () => {
  it('narrows to mermaid for diagram prompts', async () => {
    const { routedCapabilities } = await import('./intentRoute')
    const caps = routedCapabilities('Draw a flowchart of the login process')
    expect(caps).toContain('mermaid')
    expect(caps).not.toContain('math-fence')
  })
  it('narrows to chart for plot prompts', async () => {
    const { routedCapabilities } = await import('./intentRoute')
    const caps = routedCapabilities('Plot sales by month as a bar chart')
    expect(caps).toContain('chart@2')
    expect(caps).toContain('table')
  })
  it('falls back to full manifest on ambiguous prompts', async () => {
    const { routedCapabilities } = await import('./intentRoute')
    const { uiCapabilities } = await import('./capabilities')
    expect(routedCapabilities('tell me about the history of Rome')).toEqual(uiCapabilities())
  })
})

describe('@version refs', () => {
  it('resolves a specific artifact version into context', async () => {
    const { resolveContextRefs } = await import('./contextRefs')
    const artifact = {
      id: 'art1', kind: 'chart', title: 'Sales', content: 'current body',
      versions: [{ content: 'v1 body', savedAt: '2026-01-01', label: 'draft' }, { content: 'v2 body', savedAt: '2026-01-02' }],
      createdAt: '', updatedAt: '', messageId: '', threadId: '', spec: {}, canvasKind: 'chart',
    } as never
    const out = resolveContextRefs('compare @version:art1:2 with this', { artifacts: [artifact] })
    expect(out.context).toContain('v2 body')
    expect(out.context).not.toContain('v1 body')
    expect(out.text).not.toContain('@version')
  })
  it('ignores out-of-range versions', async () => {
    const { resolveContextRefs } = await import('./contextRefs')
    const artifact = { id: 'a', kind: 'chart', title: 'T', content: 'x', versions: [{ content: 'only', savedAt: '' }], createdAt: '', updatedAt: '', messageId: '', threadId: '', spec: {}, canvasKind: 'chart' } as never
    const out = resolveContextRefs('@version:a:9 hi', { artifacts: [artifact] })
    expect(out.context).toBe('')
  })
})
