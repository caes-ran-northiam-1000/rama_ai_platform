import { useEditor, EditorContent, type Editor } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import Image from '@tiptap/extension-image'
import { Markdown } from 'tiptap-markdown'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ChartBlock } from './richEditorChart'
import { decodeChartFence, encodeChartFence } from '../../../lib/export/chartBlock'

/** Raster formats the exporters can embed. Anything else is refused at insert time. */
export const INSERTABLE_IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif']
export const MAX_IMAGE_BYTES = 4 * 1024 * 1024

export const SAMPLE_CHART = {
  data: [{ type: 'bar', x: ['Q1', 'Q2', 'Q3'], y: [120, 150, 175], marker: { color: '#1f3a5f' } }],
  layout: { title: { text: 'Revenue by quarter' }, yaxis: { title: { text: 'USD (k)' } } },
}

export function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(new Error('Could not read the image.'))
    reader.readAsDataURL(file)
  })
}

/** Returns an error message when the file cannot be inserted, or null when it can. */
export function validateImageFile(file: File): string | null {
  if (!INSERTABLE_IMAGE_TYPES.includes(file.type)) return 'Only PNG, JPEG and GIF images can be added to a document.'
  if (file.size > MAX_IMAGE_BYTES) return 'Images must be 4 MB or smaller.'
  return null
}

export interface RichEditorProps {
  content: string
  onChange: (markdown: string) => void
  /** Renders a chart spec inside the editor. Supplied by the host so the editor stays library-neutral. */
  renderChart?: (spec: Record<string, unknown>) => ReactNode
  onError?: (message: string) => void
}

/**
 * Rich editor for document artifacts. Content is Markdown in and out, so
 * formatting, images (as ![alt](src "caption")) and charts (as ```chart fences)
 * survive a save and reach the exporters unchanged.
 */
export default function RichEditor({ content, onChange, renderChart, onError }: RichEditorProps) {
  const lastMarkdown = useRef(content)
  const [chartDraft, setChartDraft] = useState<string | null>(null)
  const [chartError, setChartError] = useState<string | null>(null)
  const fileInput = useRef<HTMLInputElement | null>(null)

  const editor = useEditor({
    extensions: [
      StarterKit,
      Image.configure({ inline: false, allowBase64: true }),
      ChartBlock.configure({ renderChart: renderChart ?? (spec => <pre className="rich-chart-json">{JSON.stringify(spec, null, 2)}</pre>) }),
      Markdown.configure({
        html: false,
        tightLists: true,
        linkify: true,
        breaks: false,
        transformPastedText: true,
        transformCopiedText: true,
      }),
    ],
    content,
    editorProps: {
      attributes: { class: 'tiptap-body' },
      handleDrop: (_view, event) => {
        const files = Array.from(event.dataTransfer?.files ?? []).filter(f => f.type.startsWith('image/'))
        if (!files.length) return false
        event.preventDefault()
        void insertImages(files)
        return true
      },
      handlePaste: (_view, event) => {
        const files = Array.from(event.clipboardData?.files ?? []).filter(f => f.type.startsWith('image/'))
        if (!files.length) return false
        event.preventDefault()
        void insertImages(files)
        return true
      },
    },
    onUpdate: ({ editor: instance }) => {
      const markdown = (instance.storage as unknown as { markdown: { getMarkdown: () => string } }).markdown.getMarkdown()
      lastMarkdown.current = markdown
      onChange(markdown)
    },
  })

  async function insertImages(files: File[]) {
    if (!editor) return
    for (const file of files) {
      const problem = validateImageFile(file)
      if (problem) {
        onError?.(problem)
        continue
      }
      try {
        const src = await readFileAsDataUrl(file)
        editor.chain().focus().setImage({ src, alt: file.name.replace(/\.[^.]+$/, '') }).run()
      } catch (error) {
        onError?.(error instanceof Error ? error.message : 'The image could not be added.')
      }
    }
  }

  function insertChart(source: string) {
    const data = decodeChartFence(source)
    if (!data) {
      setChartError('The chart must be valid JSON with a "spec" object (or a bare Plotly/Vega spec).')
      return
    }
    editor?.chain().focus().insertContent({ type: 'chartBlock', attrs: { spec: data.spec, caption: data.caption ?? '', id: data.id ?? '' } }).run()
    setChartDraft(null)
    setChartError(null)
  }

  function editCaption() {
    if (!editor) return
    const attrs = editor.getAttributes('image')
    if (!editor.isActive('image')) {
      onError?.('Select an image first, then edit its caption.')
      return
    }
    const next = window.prompt('Figure caption', String(attrs.title ?? ''))
    if (next === null) return
    editor.chain().focus().updateAttributes('image', { title: next.trim() }).run()
  }

  // Apply external changes (version restore, discard) without clobbering typing.
  useEffect(() => {
    if (!editor || content === lastMarkdown.current || editor.isFocused) return
    editor.commands.setContent(content, { emitUpdate: false })
    lastMarkdown.current = content
  }, [content, editor])

  if (!editor) return null
  return (
    <div className="rich-editor">
      <div className="rich-editor-toolbar" role="toolbar" aria-label="Insert">
        <button type="button" onClick={() => fileInput.current?.click()}>Image</button>
        <button type="button" onClick={editCaption}>Caption</button>
        <button type="button" onClick={() => { setChartDraft(encodeChartBody(SAMPLE_CHART)); setChartError(null) }}>Chart</button>
        <input
          ref={fileInput}
          type="file"
          accept={INSERTABLE_IMAGE_TYPES.join(',')}
          hidden
          onChange={event => {
            const files = Array.from(event.target.files ?? [])
            event.target.value = ''
            void insertImages(files)
          }}
        />
      </div>
      {chartDraft !== null && (
        <div className="rich-chart-compose">
          <label>
            Chart JSON
            <textarea value={chartDraft} onChange={event => setChartDraft(event.target.value)} rows={8} spellCheck={false} />
          </label>
          {chartError && <p role="alert" className="rich-chart-error">{chartError}</p>}
          <div>
            <button type="button" onClick={() => insertChart(chartDraft)}>Insert chart</button>
            <button type="button" onClick={() => setChartDraft(null)}>Cancel</button>
          </div>
        </div>
      )}
      <EditorContent editor={editor as Editor} />
    </div>
  )
}

function encodeChartBody(spec: Record<string, unknown>): string {
  return encodeChartFence({ spec }).split('\n').slice(1, -1).join('\n')
}
