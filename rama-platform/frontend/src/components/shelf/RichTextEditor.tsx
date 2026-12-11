import { useEditor, EditorContent } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import Placeholder from '@tiptap/extension-placeholder'
import { Table, TableRow, TableCell, TableHeader } from '@tiptap/extension-table'
import { Extension } from '@tiptap/core'
import { Markdown } from 'tiptap-markdown'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import type { Node as PMNode } from '@tiptap/pm/model'
import { useEffect, useCallback, useState } from 'react'
import PromptDialog from '../common/PromptDialog'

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
  /** Optional document workflow controls rendered in the toolbar. */
  onEdit?: () => void
  onCancel?: () => void
  editing?: boolean
  editorLabel?: string
}

const WIKI_RE = /\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/g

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

export default function RichTextEditor({ content, onChange, contentFormat = 'html', placeholder = 'Start writing...', autoFocus = false, readOnly = false, onWikiLink, defaultPreview = false, onToggleExpand, expanded = false, onSave, saving = false, onEdit, onCancel, editing = false, editorLabel }: RichTextEditorProps) {
  const [preview, setPreview] = useState(defaultPreview)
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
    },
    onUpdate: ({ editor }) => {
      const value = contentFormat === 'markdown'
        ? (editor.storage as unknown as { markdown: { getMarkdown: () => string } }).markdown.getMarkdown()
        : editor.getHTML()
      onChange(value, editor.getText())
    },
  })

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

  // Consumers can switch between a read-only preview and editing mode without
  // remounting the editor (the library document workspace does this on Edit).
  useEffect(() => {
    setPreview(defaultPreview)
  }, [defaultPreview])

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
  const previewContent = contentFormat === 'markdown' ? editor.getHTML() : content

  return (
    <div className="shelf-editor-wrapper" onClick={handleClick}>
      <div className="shelf-editor-toolbar">
        {!preview && !readOnly && (<>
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

          <div className="toolbar-group" role="group" aria-label="Headings">
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()}
              className={`toolbar-btn ${editor.isActive('heading', { level: 1 }) ? 'active' : ''}`}
              title="Heading 1"
            >
              H1
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleHeading({ level: 2 }).run()}
              className={`toolbar-btn ${editor.isActive('heading', { level: 2 }) ? 'active' : ''}`}
              title="Heading 2"
            >
              H2
            </button>
            <button
              type="button"
              onClick={() => editor.chain().focus().toggleHeading({ level: 3 }).run()}
              className={`toolbar-btn ${editor.isActive('heading', { level: 3 }) ? 'active' : ''}`}
              title="Heading 3"
            >
              H3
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
        </>)}
        <div className="toolbar-group" style={{ marginLeft: 'auto' }}>
          <button
            type="button"
            onClick={() => setPreview(p => !p)}
            className={`toolbar-btn ${preview ? 'active' : ''}`}
            title={preview ? 'Back to editor' : 'Preview rendered note'}
          >
            {preview ? '✎' : '👁'}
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
          {expanded && onSave && <button
            type="button"
            className="shelf-editor-save-button"
            onClick={onSave}
            disabled={saving}
            aria-label={saving ? 'Saving note' : 'Save note'}
          >
            {saving ? 'Saving…' : 'Save'}
          </button>}
          {onEdit && !editing && <button type="button" className="toolbar-btn"
            onClick={onEdit} disabled={saving} aria-label="Edit record" title="Edit record">✎</button>}
          {onCancel && editing && <button type="button" className="toolbar-btn"
            onClick={onCancel} disabled={saving} aria-label="Cancel changes" title="Cancel changes">↶</button>}
          {onSave && editing && <button type="button" className="toolbar-btn"
            onClick={onSave} disabled={saving} aria-label="Save and reindex" title="Save and reindex">{saving ? '…' : '✓'}</button>}
        </div>
      </div>

      {preview ? (
        <div className="shelf-editor-preview shelf-editor-content"
          dangerouslySetInnerHTML={{ __html: previewContent || '<p class="muted">Nothing to preview.</p>' }} />
      ) : (
        <EditorContent editor={editor} aria-label={editorLabel} />
      )}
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
