import { useMemo, useState } from 'react'
import type { Artifact } from '../../types'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import {
  canvasKindLabel,
  diffLines,
  diffStats,
  downloadName,
  extensionFor,
  inferLanguageFromArtifact,
  normalizeCanvasContent,
  parseDelimited,
  toCanvasItem,
  versionOf,
} from '../../lib/chat/canvas'
import { copyText } from '../../lib/chat/clipboard'
import { announce } from '../../lib/chat/announcer'
import { buildImageMarkdownArchive } from '../../lib/images/inlineImages'
import { clockTime } from '../../lib/chat/time'
import Markdown, { type SourceLookup } from '../chat/Markdown'
import CodeBlock from '../chat/CodeBlock'
import SandboxedPreview from '../chat/SandboxedPreview'
import Icon, { type IconName } from '../common/Icon'
import './artifacts.css'

const NO_LOOKUP: SourceLookup = { open: () => undefined, find: () => undefined }
const MODES: { id: 'preview' | 'edit' | 'versions' | 'compare'; label: string; icon: IconName }[] = [
  { id: 'preview', label: 'Preview', icon: 'panel' },
  { id: 'edit', label: 'Edit', icon: 'edit' },
  { id: 'versions', label: 'Versions', icon: 'refresh' },
  { id: 'compare', label: 'Compare', icon: 'branch' },
]

function extractFence(content: string): { language: string; code: string } | null {
  const match = content.match(/^\s*```([^\n]*)\n([\s\S]*?)\n```\s*$/)
  return match ? { language: match[1].trim() || 'text', code: match[2] } : null
}

function DataPreview({ content }: { content: string }) {
  const rows = useMemo(() => parseDelimited(content), [content])
  if (!rows.length) return <p className="artifact-muted">No tabular data to display.</p>
  const headers = rows[0]
  return (
    <div className="artifact-table-wrap">
      <table className="artifact-table">
        <thead><tr>{headers.map((cell, index) => <th key={index}>{cell || `Column ${index + 1}`}</th>)}</tr></thead>
        <tbody>{rows.slice(1).map((row, rowIndex) => <tr key={rowIndex}>{headers.map((_, columnIndex) => <td key={columnIndex}>{row[columnIndex] ?? ''}</td>)}</tr>)}</tbody>
      </table>
      <p className="artifact-muted">{rows.length - 1} rows · {headers.length} columns</p>
    </div>
  )
}

function ArtifactPreview({ artifact, content }: { artifact: Artifact; content: string }) {
  const item = toCanvasItem(artifact)
  const normalized = normalizeCanvasContent(content)
  const fence = extractFence(normalized)
  if (item.canvasKind === 'html') return <SandboxedPreview html={fence?.code ?? normalized} title={artifact.title} />
  if (item.canvasKind === 'data') return <DataPreview content={fence?.code ?? normalized} />
  if (item.canvasKind === 'code') {
    const language = fence?.language ?? inferLanguageFromArtifact(artifact) ?? 'text'
    return <CodeBlock text={fence?.code ?? normalized} language={language} complete />
  }
  return <div className="artifact-markdown"><Markdown source={normalized} lookup={NO_LOOKUP} complete /></div>
}

function DiffView({ before, after }: { before: string; after: string }) {
  const lines = useMemo(() => diffLines(before, after), [before, after])
  const stats = useMemo(() => diffStats(lines), [lines])
  return (
    <div className="artifact-diff">
      <div className="artifact-diff-summary"><span className="is-added">+{stats.added}</span><span className="is-removed">−{stats.removed}</span><span>{stats.unchanged} unchanged</span></div>
      <div className="artifact-diff-lines">
        {lines.map((line, index) => (
          <div key={index} className={`artifact-diff-line is-${line.type}`}>
            <span>{line.type === 'add' ? '+' : line.type === 'remove' ? '−' : ' '}</span>
            <code>{line.text || ' '}</code>
          </div>
        ))}
      </div>
    </div>
  )
}

function ArtifactEditorInner({ artifact }: { artifact: Artifact }) {
  const app = useAppActions()
  const item = toCanvasItem(artifact)
  const [mode, setMode] = useState<'preview' | 'edit' | 'versions' | 'compare'>('preview')
  const [draft, setDraft] = useState(artifact.content)
  const [compareVersion, setCompareVersion] = useState<number | null>(null)
  const versions = useMemo(() => versionOf(artifact), [artifact])
  const dirty = draft !== artifact.content
  const compare = compareVersion == null ? null : versions.find(version => version.n === compareVersion) ?? null

  const save = () => {
    if (!dirty) return
    app.saveArtifactVersion(artifact.id, draft)
    setMode('preview')
    announce(`Saved a new version of ${artifact.title}.`)
  }
  const restore = (versionNumber: number) => {
    const version = versions.find(item => item.n === versionNumber)
    if (!version) return
    app.saveArtifactVersion(artifact.id, version.content)
    setDraft(version.content)
    setCompareVersion(null)
    setMode('preview')
    announce(`Restored ${version.label} as a new version.`)
  }
  const download = async () => {
    const language = inferLanguageFromArtifact(artifact)
    const extension = extensionFor(item.canvasKind, language)
    const normalized = normalizeCanvasContent(draft)
    let archive: Awaited<ReturnType<typeof buildImageMarkdownArchive>> = null
    try {
      archive = item.canvasKind === 'document' && extension.toLowerCase() === 'md'
        ? await buildImageMarkdownArchive(normalized, artifact.title)
        : null
    } catch {
      announce('The Markdown image bundle could not be created.', 'assertive')
      return
    }
    const blob = archive
      ? new Blob([archive.bytes.slice().buffer as ArrayBuffer], { type: 'application/zip' })
      : new Blob([normalized], { type: extension.toLowerCase() === 'md' ? 'text/markdown;charset=utf-8' : 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = archive?.filename ?? downloadName(artifact.title, extension)
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(url)
    announce(archive
      ? `Downloaded Markdown and ${archive.imageCount} image(s) in ${anchor.download}.`
      : `Downloaded ${anchor.download}.`)
  }
  const copy = async () => {
    if (await copyText(draft)) announce('Artifact content copied.')
    else announce('Copy failed. Select the content and copy it manually.', 'assertive')
  }

  return (
    <section className="artifact-editor" aria-label="Artifact editor">
      <header className="artifact-editor-head">
        <div>
          <span className="artifact-eyebrow">{canvasKindLabel(item.canvasKind)}</span>
          <h2>{artifact.title}</h2>
          <p>Updated {clockTime(artifact.updatedAt)} · {versions.length} version{versions.length === 1 ? '' : 's'}{dirty ? ' · unsaved changes' : ''}</p>
        </div>
        <div className="artifact-mode-tabs" role="tablist" aria-label="Artifact modes">
          {MODES.map(tab => (
            <button key={tab.id} type="button" role="tab" aria-selected={mode === tab.id} className={mode === tab.id ? 'is-active' : ''} onClick={() => setMode(tab.id)}>
              <Icon name={tab.icon} size={13} /> {tab.label}
            </button>
          ))}
        </div>
      </header>

      <div className="artifact-editor-body">
        {mode === 'preview' && <ArtifactPreview artifact={artifact} content={artifact.content} />}
        {mode === 'edit' && (
          <div className="artifact-edit">
            <textarea value={draft} onChange={event => setDraft(event.target.value)} spellCheck aria-label="Edit artifact content" />
            <div className="artifact-edit-actions">
              <button type="button" onClick={() => { setDraft(artifact.content); announce('Discarded local edits.') }}>Discard</button>
              <button type="button" onClick={download}><Icon name="download" size={13} /> Download</button>
              <button type="button" onClick={() => void copy()}><Icon name="copy" size={13} /> Copy</button>
              <button type="button" className="is-primary" disabled={!dirty} onClick={save}><Icon name="check" size={13} /> Save version</button>
            </div>
          </div>
        )}
        {mode === 'versions' && (
          <div className="artifact-versions">
            {versions.map(version => (
              <div key={version.n} className="artifact-version">
                <Icon name="refresh" size={13} />
                <div><strong>{version.label}</strong><small>{clockTime(version.savedAt)}</small></div>
                <button type="button" onClick={() => restore(version.n)}>Restore</button>
              </div>
            ))}
          </div>
        )}
        {mode === 'compare' && (
          <div className="artifact-compare">
            <select value={compareVersion ?? ''} onChange={event => setCompareVersion(event.target.value ? Number(event.target.value) : null)} aria-label="Version to compare">
              <option value="">Select a version…</option>
              {versions.map(version => <option key={version.n} value={version.n}>{version.label}</option>)}
            </select>
            {compare ? <DiffView before={compare.content} after={artifact.content} /> : <p className="artifact-muted">Choose a version to compare against the current artifact.</p>}
          </div>
        )}
      </div>
      <p className="artifact-local-note">Artifact edits are stored in the local workspace store for this session. They are not yet persisted to a durable server-side artifact API.</p>
    </section>
  )
}

export default function ArtifactEditor({ artifact }: { artifact: Artifact | null }) {
  if (!artifact) return <section className="artifact-editor artifact-empty"><p>Select an artifact to edit, version or compare.</p></section>
  return <ArtifactEditorInner key={artifact.id} artifact={artifact} />
}
