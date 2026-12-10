import { fenceRegistry } from './Markdown'

// Fence/char-aware block scanner for streaming markdown.
//
// Chunks:
//  - prose chunks: raw markdown (may contain NON-rich fences inline)
//  - rich-fence chunks: a registered fence (lang in fenceRegistry) spanning
//    its opening fence line through its closing fence line (or EOF when the
//    fence is still open). `fence.closed` is false in that case.
//
// Splitting is conservative: blank lines do NOT end a chunk when the next
// line continues a list (indented continuation or another list item).

export type ScanChunk = {
  text: string
  fence?: { lang: string; closed: boolean }
}

type FenceOpen = { ch: '`' | '~'; len: number; lang: string }

// up to 3 leading spaces, then a run of >=3 backticks or tildes, then info string
const OPEN_RE = /^ {0,3}(`{3,}|~{3,})([^\n]*)$/
// closing fence: same char run (>= opening length), only trailing whitespace
const CLOSE_RE = /^ {0,3}(`{3,}|~{3,})[ \t]*\r?$/
const LIST_RE = /^\s{0,3}(?:[-*+]|\d{1,9}[.)])\s/

function matchOpen(line: string): FenceOpen | null {
  const m = OPEN_RE.exec(line)
  if (!m) return null
  const run = m[1]
  const info = m[2] ?? ''
  const lang = (info.trim().match(/^[^\s{]+/)?.[0] ?? '').toLowerCase()
  return { ch: run[0] as '`' | '~', len: run.length, lang }
}

function matchClose(line: string, open: { ch: string; len: number }): boolean {
  const m = CLOSE_RE.exec(line)
  if (!m) return false
  const run = m[1]
  return run[0] === open.ch && run.length >= open.len
}

function isRichLang(lang: string): boolean {
  return !!fenceRegistry[lang]
}

// blank line inside a list-ish chunk: keep it in the chunk when the next line
// is an indented continuation or another list item (splitting would break the list)
function holdBlank(prose: string[], lines: string[], i: number): boolean {
  if (!prose.some(l => LIST_RE.test(l))) return false
  const next = lines[i + 1]
  if (next === undefined || next.trim() === '') return false
  if (/^\s{2,}\S/.test(next)) return true                    // indented continuation
  if (LIST_RE.test(next)) return true                        // another list item
  return false
}

export function scanBlocks(src: string): ScanChunk[] {
  const chunks: ScanChunk[] = []
  const lines = src.split('\n')
  let prose: string[] = []
  // active fence: rich fences collect into `fenceLines`, others stay in `prose`
  let open: (FenceOpen & { rich: boolean }) | null = null
  let fenceLines: string[] | null = null

  const flushProse = () => {
    if (prose.some(l => l.trim() !== '')) chunks.push({ text: prose.join('\n') })
    prose = []
  }
  const flushFence = (closed: boolean) => {
    if (fenceLines && open) chunks.push({ text: fenceLines.join('\n'), fence: { lang: open.lang, closed } })
    fenceLines = null
  }

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]

    if (open) {
      if (open.rich) fenceLines!.push(line)
      else prose.push(line)
      if (matchClose(line, open)) {
        if (open.rich) flushFence(true)
        open = null
      }
      continue
    }

    const o = matchOpen(line)
    if (o) {
      open = { ...o, rich: isRichLang(o.lang) }
      if (open.rich) {
        flushProse()
        fenceLines = [line]
      } else {
        prose.push(line)
      }
      continue
    }

    prose.push(line)
    if (line.trim() === '' && !holdBlank(prose, lines, i)) flushProse()
  }

  if (open?.rich) flushFence(false)   // unclosed rich fence runs to EOF
  flushProse()
  return chunks
}

// true while `src` ends inside any fence (``` or ~~~, length/indent aware)
export function isOpenFence(src: string): boolean {
  let open: { ch: string; len: number } | null = null
  for (const line of src.split('\n')) {
    if (open) {
      if (matchClose(line, open)) open = null
      continue
    }
    const o = matchOpen(line)
    if (o) open = o
  }
  return open !== null
}

// ---- pacing skip (useSmoothStream) ----

// rich fence langs whose body is expensive/atomic — reveal jumps past them whole.
// math stays paced (cheap, inline-friendly); plain code fences stay paced.
const PACING_SKIP_LANGS = new Set(['chart', 'mermaid', 'table', 'vega-lite', 'dot'])

export type FenceSpan = { start: number; end: number; lang: string }

function isPacingSkipLang(lang: string): boolean {
  return PACING_SKIP_LANGS.has(lang) && !!fenceRegistry[lang]
}

// char-offset spans [start, end) covering each pacing-skip fence in `text`.
// `end` is the start of the line after the closing fence (text.length when open).
export function pacingSkipSpans(text: string): FenceSpan[] {
  const spans: FenceSpan[] = []
  const lines = text.split('\n')
  let offset = 0
  let open: { ch: string; len: number; lang: string; skip: boolean; start: number } | null = null
  for (const line of lines) {
    const lineStart = offset
    const lineEnd = offset + line.length
    offset = lineEnd + 1 // + the '\n' (overshoots by 1 on the last line — clamped below)
    if (open) {
      if (matchClose(line, open)) {
        if (open.skip) spans.push({ start: open.start, end: Math.min(offset, text.length), lang: open.lang })
        open = null
      }
      continue
    }
    const o = matchOpen(line)
    if (o) open = { ch: o.ch, len: o.len, lang: o.lang, skip: isPacingSkipLang(o.lang), start: lineStart }
  }
  if (open?.skip) spans.push({ start: open.start, end: text.length, lang: open.lang })
  return spans
}

/**
 * IncrementalScanner — the guide's frozenOffset idea, adapted to our
 * line-oriented scanner. Completed lines feed the same state machine as
 * scanBlocks(); chunks are committed the moment they flush, so chunks()[0..n-2]
 * are immutable and only the in-progress tail is re-evaluated per frame.
 *
 * feed(fullText) is idempotent (tracks consumed length), so StrictMode
 * double-invocation and repeated calls with the same source are safe.
 * reset() is required when the source is replaced non-incrementally
 * (rescueAll rewrites, new stream, history switch) — callers detect that
 * with a startsWith check on the rescued string.
 */
export class IncrementalScanner {
  private out: ScanChunk[] = []
  private prose: string[] = []
  private open: (FenceOpen & { rich: boolean }) | null = null
  private fenceLines: string[] | null = null
  private pendingBlank = false
  private buf = ''
  private consumed = 0

  reset() {
    this.out = []; this.prose = []; this.open = null
    this.fenceLines = null; this.pendingBlank = false
    this.buf = ''; this.consumed = 0
  }

  feed(fullText: string) {
    if (fullText.length < this.consumed) this.reset()
    const fresh = fullText.slice(this.consumed)
    this.consumed = fullText.length
    if (!fresh) return
    this.buf += fresh
    let start = 0
    for (;;) {
      const nl = this.buf.indexOf('\n', start)
      if (nl < 0) break
      this.processLine(this.buf.slice(start, nl))
      start = nl + 1
    }
    this.buf = this.buf.slice(start)
  }

  /** Committed chunks plus the virtual tail — output-equivalent to
   *  scanBlocks(fullText) including the unterminated last line. */
  chunks(): ScanChunk[] {
    // Virtual pass over the partial last line. Simulated on copies so a
    // partial fence opener/closer never commits premature state — next
    // feed() re-evaluates with more text.
    const simProse = [...this.prose]
    let simFence = this.fenceLines ? [...this.fenceLines] : null
    let simOpen = this.open
    const sim: ScanChunk[] = []
    let pendingBlank = this.pendingBlank

    const flushSimProse = () => {
      if (simProse.some(l => l.trim() !== '')) sim.push({ text: simProse.join('\n') })
      simProse.length = 0
    }
    const holdNow = (next: string | undefined): boolean => {
      if (!simProse.some(l => LIST_RE.test(l))) return false
      if (next === undefined || next.trim() === '') return false
      if (/^\s{2,}\S/.test(next)) return true
      return LIST_RE.test(next)
    }

    const p = this.buf // partial last line ('' when text ends with \n)

    if (pendingBlank) {
      pendingBlank = false
      if (!holdNow(p)) flushSimProse()
    }

    // process p through the same decisions as a real line
    if (simOpen) {
      if (simOpen.rich) simFence!.push(p)
      else simProse.push(p)
      if (matchClose(p, simOpen)) {
        if (simOpen.rich) {
          if (simFence) sim.push({ text: simFence.join('\n'), fence: { lang: simOpen.lang, closed: true } })
          simFence = null
        }
        simOpen = null
      }
    } else {
      const o = matchOpen(p)
      if (o) {
        simOpen = { ...o, rich: isRichLang(o.lang) }
        if (simOpen.rich) {
          flushSimProse()
          simFence = [p]
        } else {
          simProse.push(p)
        }
      } else {
        simProse.push(p)
        if (p.trim() === '') pendingBlank = true
      }
    }

    // EOF flush, mirroring scanBlocks' tail
    if (pendingBlank && !holdNow(undefined)) flushSimProse()
    if (simOpen?.rich) {
      if (simFence) sim.push({ text: simFence.join('\n'), fence: { lang: simOpen.lang, closed: false } })
    } else {
      flushSimProse()
    }
    return this.out.concat(sim)
  }

  private processLine(line: string) {
    if (this.pendingBlank) {
      this.pendingBlank = false
      if (!this.holdBlankNow(line)) this.flushProse()
    }
    if (this.open) {
      if (this.open.rich) this.fenceLines!.push(line)
      else this.prose.push(line)
      if (matchClose(line, this.open)) {
        if (this.open.rich) this.flushFence(true)
        this.open = null
      }
      return
    }
    const o = matchOpen(line)
    if (o) {
      this.open = { ...o, rich: isRichLang(o.lang) }
      if (this.open.rich) {
        this.flushProse()
        this.fenceLines = [line]
      } else {
        this.prose.push(line)
      }
      return
    }
    this.prose.push(line)
    if (line.trim() === '') this.pendingBlank = true
  }

  private holdBlankNow(next: string | undefined): boolean {
    if (!this.prose.some(l => LIST_RE.test(l))) return false
    if (next === undefined || next.trim() === '') return false
    if (/^\s{2,}\S/.test(next)) return true
    return LIST_RE.test(next)
  }

  private flushProse() {
    if (this.prose.some(l => l.trim() !== '')) this.out.push({ text: this.prose.join('\n') })
    this.prose = []
  }

  private flushFence(closed: boolean) {
    if (this.fenceLines && this.open) {
      this.out.push({ text: this.fenceLines.join('\n'), fence: { lang: this.open.lang, closed } })
    }
    this.fenceLines = null
  }
}
