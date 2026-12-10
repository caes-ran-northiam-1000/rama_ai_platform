import { describe, expect, it } from 'vitest'
import { mkdtemp, mkdir, writeFile, chmod, readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import JSZip from 'jszip'
import { requestPandocExport, PandocUnavailableError } from '../pandoc'
import { assertSafeEntryPath, planPandoc, handlePandocExport, unpackBundle, BadRequestError } from '../server/pandocExport'

async function bundleOf(files: Record<string, string>): Promise<Uint8Array> {
  const zip = new JSZip()
  for (const [name, content] of Object.entries(files)) zip.file(name, content)
  return zip.generateAsync({ type: 'uint8array' })
}

/** A stand-in for pandoc: writes the -o target and records its arguments. */
async function fakePandoc(): Promise<string> {
  const dir = await mkdtemp(join(tmpdir(), 'fake-pandoc-'))
  const script = join(dir, 'pandoc')
  await writeFile(script, `#!/usr/bin/env node
const fs = require('fs')
const args = process.argv.slice(2)
const out = args[args.indexOf('-o') + 1]
const input = fs.readFileSync(args[0], 'utf8')
fs.writeFileSync(out, 'CONVERTED:' + input.length + ':' + args.join(' '))
`)
  await chmod(script, 0o755)
  return script
}

describe('assertSafeEntryPath', () => {
  it('accepts plain relative paths', () => {
    expect(assertSafeEntryPath('images/figure-1.png')).toBe('images/figure-1.png')
  })

  it('rejects traversal, absolute and backslash paths', () => {
    for (const bad of ['../etc/passwd', 'a/../../b', '/abs/path', 'C:/win', 'x\\y', 'nul\0byte', '']) {
      expect(() => assertSafeEntryPath(bad)).toThrow(BadRequestError)
    }
  })
})

describe('planPandoc', () => {
  it('uses argument arrays with raw HTML and TeX disabled and the sandbox on', () => {
    for (const target of ['latex-pdf', 'latex', 'typst'] as const) {
      const plan = planPandoc(target, 'Title')
      expect(plan.args).toContain('--sandbox')
      expect(plan.args).toContain('--from=markdown-raw_html-raw_tex')
      expect(plan.args).toContain('title=Title')
    }
    expect(planPandoc('latex-pdf', 'T').args).toContain('--pdf-engine=xelatex')
    expect(planPandoc('typst', 'T').output).toBe('out.typ')
  })

  it('passes a hostile title as a single value, never as an option', () => {
    const plan = planPandoc('latex', '--output=/etc/passwd; rm -rf /')
    expect(plan.args).toContain('title=--output=/etc/passwd; rm -rf /')
    expect(plan.args.filter(a => a.startsWith('--output'))).toHaveLength(0)
  })
})

describe('unpackBundle', () => {
  it('refuses bundles without document.md', async () => {
    const dir = await mkdtemp(join(tmpdir(), 'unpack-'))
    await expect(unpackBundle(await bundleOf({ 'other.md': 'x' }), dir)).rejects.toThrow(/document\.md/)
  })

  it('never writes outside its directory, even for a forged traversal archive', async () => {
    // JSZip normalizes names it reads, so the zip library itself blocks escape; the handler must still never write outside dir.
    const forged = Buffer.from(await bundleOf({ 'document.md': 'x', 'XX/evil.txt': 'y' }))
    const patched = Buffer.from(forged.toString('latin1').split('XX/evil').join('../evil'), 'latin1')
    const parent = await mkdtemp(join(tmpdir(), 'unpack-parent-'))
    const dir = join(parent, 'work')
    await mkdir(dir)
    await unpackBundle(new Uint8Array(patched), dir).catch(() => undefined)
    await expect(readFile(join(parent, 'evil.txt'))).rejects.toThrow()
  })
})

describe('handlePandocExport', () => {
  it('converts a bundle through pandoc and returns the file', async () => {
    const bin = await fakePandoc()
    const bundle = await bundleOf({ 'document.md': '# Hello', 'images/figure-1.png': 'PNG' })
    const response = await handlePandocExport(
      { target: 'latex', title: 'Hello', bundle: Buffer.from(bundle).toString('base64') },
      { pandocBin: bin },
    )
    expect(response.filename).toBe('document.tex')
    const text = Buffer.from(response.data, 'base64').toString('utf8')
    expect(text.startsWith('CONVERTED:7:')).toBe(true)
    expect(text).toContain('--sandbox')
  })

  it('rejects unknown targets without running anything', async () => {
    await expect(handlePandocExport({ target: 'sh -c', title: 'x', bundle: '' })).rejects.toThrow(/Unknown export target/)
  })

  it('reports a pandoc failure with its message', async () => {
    const dir = await mkdtemp(join(tmpdir(), 'bad-pandoc-'))
    const bin = join(dir, 'pandoc')
    await writeFile(bin, '#!/bin/sh\necho "boom" 1>&2\nexit 3\n')
    await chmod(bin, 0o755)
    const bundle = await bundleOf({ 'document.md': '# x' })
    await expect(handlePandocExport({ target: 'typst', title: 'x', bundle: Buffer.from(bundle).toString('base64') }, { pandocBin: bin }))
      .rejects.toThrow(/Pandoc failed: boom/)
  })
})

describe('requestPandocExport (client)', () => {
  const okResponse = (payload: unknown, status = 200) =>
    new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json' } })

  it('posts the bundle and decodes the returned file', async () => {
    let sent: { target: string; bundle: string } | null = null
    const fetchImpl = (async (_url: string, init: RequestInit) => {
      sent = JSON.parse(String(init.body))
      return okResponse({ filename: 'document.typ', mime: 'text/plain', data: Buffer.from('typst!').toString('base64') })
    }) as unknown as typeof fetch
    const result = await requestPandocExport({ target: 'typst', title: 'T', bundle: new Uint8Array([1, 2, 3]), fetchImpl })
    expect(sent!.target).toBe('typst')
    expect(Buffer.from(sent!.bundle, 'base64').length).toBe(3)
    expect(new TextDecoder().decode(result.bytes)).toBe('typst!')
  })

  it('maps a missing endpoint to a clear unavailable error', async () => {
    const fetchImpl = (async () => new Response('', { status: 404 })) as unknown as typeof fetch
    await expect(requestPandocExport({ target: 'latex', title: 'T', bundle: new Uint8Array(), fetchImpl }))
      .rejects.toBeInstanceOf(PandocUnavailableError)
  })

  it('surfaces the server error message on failure', async () => {
    const fetchImpl = (async () => okResponse({ error: 'Pandoc failed: nope' }, 500)) as unknown as typeof fetch
    await expect(requestPandocExport({ target: 'latex', title: 'T', bundle: new Uint8Array(), fetchImpl }))
      .rejects.toThrow('Pandoc failed: nope')
  })
})


