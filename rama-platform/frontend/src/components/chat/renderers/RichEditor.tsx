import { useEditor, EditorContent } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import { Markdown } from 'tiptap-markdown'
import { useEffect, useRef } from 'react'

/**
 * Rich editor for document artifacts. Content is Markdown in and out, so
 * bold, headings, lists and links survive a save (the previous version
 * saved getText(), which stripped all formatting).
 */
export default function RichEditor({ content, onChange }: { content: string; onChange: (md: string) => void }) {
  const lastMarkdown = useRef(content)

  const editor = useEditor({
    extensions: [
      StarterKit,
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
    editorProps: { attributes: { class: 'tiptap-body' } },
    onUpdate: ({ editor: instance }) => {
      const markdown = (instance.storage as unknown as { markdown: { getMarkdown: () => string } }).markdown.getMarkdown()
      lastMarkdown.current = markdown
      onChange(markdown)
    },
  })

  // Apply external changes (version restore, discard) without clobbering typing.
  useEffect(() => {
    if (!editor || content === lastMarkdown.current || editor.isFocused) return
    editor.commands.setContent(content, { emitUpdate: false })
    lastMarkdown.current = content
  }, [content, editor])

  if (!editor) return null
  return <EditorContent editor={editor} />
}
