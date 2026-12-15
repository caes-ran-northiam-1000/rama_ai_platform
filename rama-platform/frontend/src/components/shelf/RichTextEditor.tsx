import { useEditor, EditorContent } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import Placeholder from '@tiptap/extension-placeholder'
import { Table, TableRow, TableCell, TableHeader } from '@tiptap/extension-table'
import { Extension } from '@tiptap/core'
import { Markdown } from 'tiptap-markdown'
import Image from '@tiptap/extension-image'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import type { Node as PMNode } from '@tiptap/pm/model'
import { useEffect, useCallback, useRef, useState } from 'react'
import PromptDialog from '../common/PromptDialog'
import Icon from '../common/Icon'
import { IMAGE_MIME_TYPES, imageFileToDataUrl, isImageFile } from '../../lib/images/inlineImages'

interface RichTextEditorProps {
  content: string
  onChange: (content: string, text: string) => void
  /** Content format used by the caller. Shelf notes default to HTML. */
  contentFormat?: 'html' | 'markdown'
  placeholder?: string
  autoFocus?: boolean
  readOnly?: boolean
  /** Called when the user clicks a rendered [[wiki-link]]. */
  onWikiLink?: (title: string) => void
  /** Open in read-only preview mode initially. */
  defaultPreview?: boolean
  /** Toggle the editor into or out of the full-page workspace view. */
  onToggleExpand?: () => void
  expanded?: boolean
  /** Save the current note from the focused full-page toolbar. */
  onSave?: () => void
  saving?: boolean
  /** Start with a compact heading row that can expand to the full toolbar. */
  collapsibleToolbar?: boolean
  contextTitle?: string
  contextItems?: Array<{ note_id: string; title: string; folder_id?: string | null; body?: string | null }>
  activeContextNoteId?: string
  onContextSelect?: (noteId: string) => void
  /** Optional document workflow controls rendered in the toolbar. */
  onEdit?: () => void
  onCancel?: () => void
  editing?: boolean
  editorLabel?: string
  /** Render only the document canvas without toolbar, preview, or context controls. */
  canvasOnly?: boolean
}

const WIKI_RE = /\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/g
const CONTEXT_SIDEBAR_WIDTH_KEY = 'rama:shelf-context-sidebar-width'
const DEFAULT_CONTEXT_SIDEBAR_WIDTH = 230

function wikiDecorations(doc: PMNode): DecorationSet {
  const decorations: Decoration[] = []
  doc.descendants((node, pos) => {
    if (!node.isText || !node.text) return
    WIKI_RE.lastIndex = 0
    let m: RegExpExecArray | null
    while ((m = WIKI_RE.exec(node.text)) !== null) {
      decorations.push(Decoration.inline(pos + m.index,
        pos + m.index + m[0].length, { class: 'wiki-link' }))
    }
  })
  return DecorationSet.create(doc, decorations)
}

const WikiLinkDecorations = Extension.create({
  name: 'wikiLinkDecorations',
  addProseMirrorPlugins() {
    return [new Plugin({
      key: new PluginKey('wikiLinkDecorations'),
      props: {
        decorations(state) { return wikiDecorations(state.doc) },
      },
    })]
  },
})

export default function RichTextEditor({ content, onChange, contentFormat = 'html', placeholder = 'Start writing...', autoFocus = false, readOnly = false, onWikiLink, defaultPreview = false, onToggleExpand, expanded = false, onSave, saving = false, collapsibleToolbar = false, contextTitle, contextItems, activeContextNoteId, onContextSelect, onEdit, onCancel, editing = false, editorLabel, canvasOnly = false }: RichTextEditorProps) {
  const [preview, setPreview] = useState(defaultPreview)
  const [toolbarExpanded, setToolbarExpanded] = useState(!collapsibleToolbar)
  const [contextSidebarWidth, setContextSidebarWidth] = useState(() => {
    try {
      const saved = Number(window.localStorage.getItem(CONTEXT_SIDEBAR_WIDTH_KEY))
      return Number.isFinite(saved) && saved > 0 ? saved : DEFAULT_CONTEXT_SIDEBAR_WIDTH
    } catch { return DEFAULT_CONTEXT_SIDEBAR_WIDTH }
  })
  const [imageError, setImageError] = useState('')
  const imageInput = useRef<HTMLInputElement>(null)
  const contextLayout = useRef<HTMLDivElement>(null)
  const resizeStart = useRef<{ x: number; width: number } | null>(null)

  useEffect(() => {
    try { window.localStorage.setItem(CONTEXT_SIDEBAR_WIDTH_KEY, String(contextSidebarWidth)) } catch { /* storage may be unavailable */ }
  }, [contextSidebarWidth])

  const resizeContextSidebar = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!resizeStart.current || !contextLayout.current) return
    const available = contextLayout.current.clientWidth
    const minWidth = Math.min(190, available * 0.3)
    const maxWidth = Math.max(minWidth, available * 0.6)
    setContextSidebarWidth(Math.round(Math.min(maxWidth, Math.max(minWidth,
      resizeStart.current.width + resizeStart.current.x - event.clientX))))
  }
  const editor = useEditor({
    extensions: [
      StarterKit.configure({
        heading: { levels: [1, 2, 3] },
        bulletList: { keepMarks: true, keepAttributes: false },
        orderedList: { keepMarks: true, keepAttributes: false },
      }),
      Table.configure({ resizable: false }),
      TableRow,
      TableCell,
      TableHeader,
      Image.configure({ inline: false, allowBase64: true }),
      Placeholder.configure({
        placeholder,
      }),
      WikiLinkDecorations,
      ...(contentFormat === 'markdown' ? [
        Markdown.configure({
          html: false,
          tightLists: true,
          linkify: true,
          breaks: false,
          transformPastedText: true,
          transformCopiedText: true,
        }),
      ] : []),
    ],
    content,
    autofocus: autoFocus,
    editable: !readOnly && !preview,
    editorProps: {
      attributes: {
        class: 'shelf-editor-content',
        ...(editorLabel ? { 'aria-label': editorLabel } : {}),
      },
      handleDrop: (_view, event) => {
        const files = Array.from(event.dataTransfer?.files ?? []).filter(isImageFile)
        if (!files.length) return false
        event.preventDefault()
        void insertImages(files)
        return true
      },
      handlePaste: (_view, event) => {
        const files = Array.from(event.clipboardData?.files ?? []).filter(isImageFile)
        if (!files.length) return false
        event.preventDefault()
        void insertImages(files)
        return true
      },
    },
    onUpdate: ({ editor }) => {
      const value = contentFormat === 'markdown'
        ? (editor.storage as unknown as { markdown: { getMarkdown: () => string } }).markdown.getMarkdown()
        : editor.getHTML()
      onChange(value, editor.getText())
    },
  })

  const insertImages = async (files: File[]) => {
    if (!editor) return
    setImageError('')
    for (const file of files) {
      try {
        const src = await imageFileToDataUrl(file)
        editor.chain().focus().setImage({ src, alt: file.name.replace(/\.[^.]+$/, '') }).run()
      } catch (error) {
        setImageError(error instanceof Error ? error.message : 'The image could not be added.')
      }
    }
  }

  useEffect(() => {
    const currentContent = editor && contentFormat === 'markdown'
      ? (editor.storage as unknown as { markdown: { getMarkdown: () => string } }).markdown.getMarkdown()
      : editor?.getHTML()
    if (editor && content !== currentContent && document.activeElement?.closest('.shelf-editor-content') == null) {
      // emitUpdate:false — programmatic content sync must not look like a
      // user edit (would mark the note dirty / trigger auto-save).
      editor.commands.setContent(content, { emitUpdate: false })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [content, contentFormat])

  useEffect(() => {
    // emitUpdate=false — toggling editable must not look like a content edit
    editor?.setEditable(!readOnly && !preview, false)
  }, [editor, readOnly, preview])

  const previewContent = editor && contentFormat === 'markdown' ? editor.getHTML() : content

  const [promptDlg, setPromptDlg] = useState<{
    title: string; initial?: string; submitLabel?: string
    allowEmpty?: boolean
    onSubmit: (v: string) => void
  } | null>(null)

  const setLink = useCallback(() => {
    if (!editor) return
    const previousUrl = editor.getAttributes('link').href
    setPromptDlg({
      title: 'Link URL (leave empty to remove)',
      initial: previousUrl ?? '', submitLabel: 'Apply link',
      allowEmpty: true,
      onSubmit: url => {
        if (!url) {
          editor.chain().focus().extendMarkRange('link').unsetLink().run()
        } else {
          editor.chain().focus().extendMarkRange('link').setLink({ href: url }).run()
        }
      },
    })
  }, [editor])

  const insertWikiLink = useCallback(() => {
    if (!editor) return
    setPromptDlg({
      title: 'Note title to link ([[title]]):', submitLabel: 'Insert link',
      onSubmit: title => {
        editor.chain().focus()
          .insertContent(`[[${title}]]`).run()
      },
    })
  }, [editor])

  const handleClick = useCallback((e: React.MouseEvent) => {
    const el = (e.target as HTMLElement).closest?.('.wiki-link')
    if (!el || !onWikiLink) return
    const title = (el.textContent ?? '').replace(/^\[\[/, '').replace(/\]\]$/, '').split('|')[0].trim()
    if (title) onWikiLink(title)
  }, [onWikiLink])

  if (!editor) return null

  return (
    <div className={`shelf-editor-wrapper${canvasOnly ? ' is-canvas-only' : ''}`} onClick={handleClick}
      onErrorCapture={event => {
        if (event.target instanceof HTMLImageElement) setImageError(`Could not display image: ${event.target.alt || 'unsupported or damaged image'}.`)
      }}>
      {!preview && !canvasOnly && <div className={`shelf-editor-toolbar${collapsibleToolbar ? ' is-collapsible' : ''}${toolbarExpanded ? ' is-toolbar-expanded' : ' is-toolbar-collapsed'}`}>
        {!preview && !readOnly && (<>
          <div className="toolbar-group toolbar-group-headings" role="group" aria-label="Headings">
            <button type="button"
              onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()}
              className={`toolbar-btn ${editor.isActive('heading', { level: 1 }) ? 'active' : ''}`}
              title="Heading 1">H1</button>
            <button type="button"
              onClick={() => editor.chain().focus().toggleHeading({ level: 2 }).run()}
              className={`toolbar-btn ${editor.isActive('heading', { level: 2 }) ? 'active' : ''}`}
              title="Heading 2">H2</button>
            <button type="button"
              onClick={() => editor.chain().focus().toggleHeading({ level: 3 }).run()}
              className={`toolbar-btn ${editor.isActive('heading', { level: 3 }) ? 'active' : ''}`}
              title="Heading 3">H3</button>
          </div>
          {collapsibleToolbar && <button type="button"
            className="toolbar-btn toolbar-expand-toggle"
            aria-label={toolbarExpanded ? 'Collapse formatting toolbar' : 'Expand formatting toolbar'}
            aria-expanded={toolbarExpanded}
            title={toolbarExpanded ? 'Collapse toolbar' : 'Show more formatting tools'}
            onClick={() => setToolbarExpanded(value => !value)}>
            <Icon name="chevron-down" size={15} />
          </button>}
          {(!collapsibleToolbar || toolbarExpanded) && <>
          <div className="toolbar-group" role="group" aria-label="Images">
            <button type="button" className="toolbar-btn" onClick={() => imageInput.current?.click()} title="Insert image">▧</button>
            <input ref={imageInput} type="file" accept={IMAGE_MIME_TYPES.join(',')} multiple hidden
              onChange={event => { const files = Array.from(event.target.files ?? []); event.target.value = ''; void insertImages(files) }} />
          </div>
          <div className="toolbar-divider" />
          <div className="toolbar-group" role="group" aria-label="Text styles">
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleBold().run()}
              disabled={!editor.can().chain().focus().toggleBold().run()}
              className={`toolbar-btn ${editor.isActive('bold') ? 'active' : ''}`}
              title="Bold (Cmd+B)"
            >
              <strong>B</strong>
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleItalic().run()}
              disabled={!editor.can().chain().focus().toggleItalic().run()}
              className={`toolbar-btn ${editor.isActive('italic') ? 'active' : ''}`}
              title="Italic (Cmd+I)"
            >
              <em>I</em>
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleStrike().run()}
              disabled={!editor.can().chain().focus().toggleStrike().run()}
              className={`toolbar-btn ${editor.isActive('strike') ? 'active' : ''}`}
              title="Strikethrough"
            >
              <s>S</s>
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleCode().run()}
              disabled={!editor.can().chain().focus().toggleCode().run()}
              className={`toolbar-btn ${editor.isActive('code') ? 'active' : ''}`}
              title="Inline code"
            >
              &lt;/&gt;
            </button>
          </div>

          <div className="toolbar-divider" />

          <div className="toolbar-group" role="group" aria-label="Lists and blocks">
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleBulletList().run()}
              className={`toolbar-btn ${editor.isActive('bulletList') ? 'active' : ''}`}
              title="Bullet list"
            >
              ≡
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleOrderedList().run()}
              className={`toolbar-btn ${editor.isActive('orderedList') ? 'active' : ''}`}
              title="Numbered list"
            >
              1≡
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleBlockquote().run()}
              className={`toolbar-btn ${editor.isActive('blockquote') ? 'active' : ''}`}
              title="Quote"
            >
              ❝
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleCodeBlock().run()}
              className={`toolbar-btn ${editor.isActive('codeBlock') ? 'active' : ''}`}
              title="Code block"
            >
              {'</>'}
            </button>
          </div>

          <div className="toolbar-divider" />

          <div className="toolbar-group" role="group" aria-label="Tables">
            <button
              type="button"
              onClick={() => editor.chain().focus()
                .insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()}
              className="toolbar-btn"
              disabled={!editor.can().chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()}
              aria-label="Insert table"
              title="Insert table"
            >
              ▦
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().addRowAfter().run()}
              className="toolbar-btn"
              disabled={!editor.can().chain().focus().addRowAfter().run()}
              aria-label="Add row"
              title="Add row"
            >
              ⇣
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().addColumnAfter().run()}
              className="toolbar-btn"
              disabled={!editor.can().chain().focus().addColumnAfter().run()}
              aria-label="Add column"
              title="Add column"
            >
              ⇥
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().deleteTable().run()}
              className="toolbar-btn"
              disabled={!editor.can().chain().focus().deleteTable().run()}
              aria-label="Delete table"
              title="Delete table"
            >
              ▦✕
            </button>
          </div>

          <div className="toolbar-divider" />

          <div className="toolbar-group" role="group" aria-label="Links and formatting">
            <button
              type="button"
              onClick={setLink}
              className={`toolbar-btn ${editor.isActive('link') ? 'active' : ''}`}
              title="Add link"
            >
              🔗
            </button>
            <button
              type="button"
              onClick={insertWikiLink}
              className="toolbar-btn"
              aria-label="Link to another note"
              title="Link to another note ([[title]])"
            >
              ⧉
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().unsetAllMarks().run()}
              className="toolbar-btn"
              aria-label="Clear formatting"
              title="Clear formatting"
            >
              T̶x̶
            </button>
          </div>

          <div className="toolbar-divider" />

          <div className="toolbar-group" role="group" aria-label="Undo and redo">
            <button
              type="button"
              onClick={() => editor.chain().focus().undo().run()}
              className="toolbar-btn"
              disabled={!editor.can().chain().focus().undo().run()}
              aria-label="Undo"
              title="Undo (Cmd+Z)"
            >
              ↶
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().redo().run()}
              className="toolbar-btn"
              disabled={!editor.can().chain().focus().redo().run()}
              aria-label="Redo"
              title="Redo (Cmd+Shift+Z)"
            >
              ↷
            </button>
          </div>
          </>}
        </>)}
        {(!collapsibleToolbar || toolbarExpanded) && <div className="toolbar-group toolbar-group-utilities" style={{ marginLeft: 'auto' }}>
          {expanded && onSave && <button
            type="button"
            className="shelf-editor-save-button"
            onClick={onSave}
            disabled={saving}
            aria-label={saving ? 'Saving note' : 'Save note'}
          >
            {saving ? 'Saving…' : 'Save'}
          </button>}
          <button
            type="button"
            onClick={() => setPreview(p => !p)}
            className={`toolbar-btn ${preview ? 'active' : ''}`}
            aria-label={preview ? 'Back to editor' : 'Preview rendered note'}
            title={preview ? 'Back to editor' : 'Preview rendered note'}
          >
            {preview ? <Icon name="edit-mark" size={14} /> : '👁'}
          </button>
          {onToggleExpand && <button
            type="button"
            onClick={() => {
              if (!expanded) setPreview(false)
              onToggleExpand()
            }}
            className={`toolbar-btn ${expanded ? 'active' : ''}`}
            aria-label={expanded ? 'Exit full-page editor' : 'Expand editor to full page'}
            title={expanded ? 'Exit full-page editor' : 'Expand editor to full page'}
          >
            {expanded ? '⊡' : '⛶'}
          </button>}
          {onEdit && !editing && <button type="button" className="toolbar-btn"
            onClick={onEdit} disabled={saving} aria-label="Edit record" title="Edit record"><Icon name="edit-mark" size={14} /></button>}
          {onCancel && editing && <button type="button" className="toolbar-btn"
            onClick={onCancel} disabled={saving} aria-label="Cancel changes" title="Cancel changes">↶</button>}
          {onSave && editing && <button type="button" className="toolbar-btn"
            onClick={onSave} disabled={saving} aria-label="Save and reindex" title="Save and reindex">{saving ? '…' : '✓'}</button>}
        </div>}
      </div>}
      {preview && !canvasOnly && <div className="shelf-editor-preview-actions" aria-label="Preview controls">
        {onSave && expanded && <button type="button" className="shelf-editor-save-button" onClick={onSave} disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>}
        <button type="button" className="toolbar-btn" onClick={() => setPreview(false)} aria-label="Back to editor" title="Back to editor"><Icon name="edit-mark" size={14} /></button>
        {onToggleExpand && <button type="button" className="toolbar-btn" onClick={onToggleExpand} aria-label={expanded ? 'Exit full-page editor' : 'Expand editor to full page'} title={expanded ? 'Exit full-page editor' : 'Expand editor to full page'}>{expanded ? '⊡' : '⛶'}</button>}
      </div>}
      {imageError && <p role="alert" className="shelf-image-error">{imageError}</p>}

      <div ref={contextLayout} className={`shelf-editor-context-layout${contextItems && !canvasOnly ? ' has-context-sidebar' : ''}`}
        style={contextItems ? { gridTemplateColumns: `minmax(0, 1fr) 8px minmax(0, min(${contextSidebarWidth}px, 60%))` } : undefined}>
        <div className="shelf-editor-main-content">
          {preview ? (
            <div className="shelf-editor-preview shelf-editor-content"
              dangerouslySetInnerHTML={{ __html: previewContent || '<p class="muted">Nothing to preview.</p>' }} />
          ) : (
            <EditorContent editor={editor} aria-label={editorLabel} />
          )}
        </div>
        {contextItems && <div className="shelf-context-resize-handle" role="separator" aria-orientation="vertical"
          aria-label="Resize related notes sidebar" aria-valuenow={contextSidebarWidth} tabIndex={0}
          onPointerDown={event => {
            event.currentTarget.setPointerCapture(event.pointerId)
            resizeStart.current = { x: event.clientX, width: contextSidebarWidth }
            event.preventDefault()
          }}
          onPointerMove={resizeContextSidebar}
          onPointerUp={event => { resizeContextSidebar(event); resizeStart.current = null; event.currentTarget.releasePointerCapture(event.pointerId) }}
          onPointerCancel={() => { resizeStart.current = null }}
          onKeyDown={event => {
            if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
            event.preventDefault()
            const available = contextLayout.current?.clientWidth ?? contextSidebarWidth * 2
            const minWidth = Math.min(190, available * 0.3)
            const maxWidth = Math.max(minWidth, available * 0.6)
            setContextSidebarWidth(width => Math.round(Math.min(maxWidth, Math.max(minWidth, width + (event.key === 'ArrowLeft' ? 16 : -16)))))
          }} />}
        {contextItems && <aside className="shelf-context-sidebar" aria-label={contextTitle || 'Related notes'}>
          <h3>{contextTitle || 'Notes'}</h3>
          <div className="shelf-context-note-list">
            {contextItems.length === 0 && <p className="muted">No notes in this group.</p>}
            {contextItems.map(item => <button type="button" key={item.note_id}
              className={`shelf-context-note${item.note_id === activeContextNoteId ? ' active' : ''}`}
              aria-current={item.note_id === activeContextNoteId ? 'page' : undefined}
              onClick={() => onContextSelect?.(item.note_id)}>
              <strong>{item.title}</strong>
              {item.body && <span>{item.body.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').slice(0, 120)}</span>}
            </button>)}
          </div>
        </aside>}
      </div>
      {promptDlg && (
        <PromptDialog
          title={promptDlg.title}
          initialValue={promptDlg.initial}
          submitLabel={promptDlg.submitLabel}
          allowEmpty={promptDlg.allowEmpty}
          onSubmit={promptDlg.onSubmit}
          onClose={() => setPromptDlg(null)} />
      )}
    </div>
  )
}
