import { useEffect, useRef } from 'react'
import { EditorState, Compartment, type Extension } from '@codemirror/state'
import { EditorView, keymap, lineNumbers, highlightActiveLine, drawSelection } from '@codemirror/view'
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { searchKeymap, highlightSelectionMatches } from '@codemirror/search'
import { bracketMatching, defaultHighlightStyle, indentOnInput, syntaxHighlighting } from '@codemirror/language'
import { javascript } from '@codemirror/lang-javascript'
import { python } from '@codemirror/lang-python'
import { json } from '@codemirror/lang-json'
import { css } from '@codemirror/lang-css'
import { html } from '@codemirror/lang-html'
import { markdown } from '@codemirror/lang-markdown'
import { sql } from '@codemirror/lang-sql'
import { oneDark } from '@codemirror/theme-one-dark'

function languageExtension(language: string): Extension {
  switch (language.toLowerCase()) {
    case 'ts': case 'tsx': case 'typescript': return javascript({ typescript: true, jsx: language.endsWith('x') })
    case 'js': case 'jsx': case 'javascript': return javascript({ jsx: language.endsWith('x') })
    case 'py': case 'python': return python()
    case 'json': case 'chart': return json()
    case 'css': return css()
    case 'html': case 'htm': return html()
    case 'md': case 'markdown': case 'document': return markdown()
    case 'sql': return sql()
    default: return []
  }
}

interface Props {
  value: string
  onChange: (value: string) => void
  language?: string
  dark?: boolean
  label: string
}

/**
 * CodeMirror 6 editor: line numbers, history, search, bracket matching and
 * Tab indentation (Tab no longer moves focus out of the editor).
 */
export default function CodeEditor({ value, onChange, language = 'text', dark, label }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<EditorView | null>(null)
  const onChangeRef = useRef(onChange)
  const languageCompartment = useRef(new Compartment())
  const themeCompartment = useRef(new Compartment())

  useEffect(() => { onChangeRef.current = onChange }, [onChange])

  useEffect(() => {
    if (!host.current) return
    const instance = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: value,
        extensions: [
          lineNumbers(),
          highlightActiveLine(),
          drawSelection(),
          history(),
          bracketMatching(),
          indentOnInput(),
          highlightSelectionMatches(),
          syntaxHighlighting(defaultHighlightStyle, { fallback: true }),
          keymap.of([indentWithTab, ...defaultKeymap, ...historyKeymap, ...searchKeymap]),
          EditorView.lineWrapping,
          EditorView.contentAttributes.of({ 'aria-label': label }),
          languageCompartment.current.of(languageExtension(language)),
          themeCompartment.current.of(dark ? oneDark : []),
          EditorView.updateListener.of(update => {
            if (update.docChanged) onChangeRef.current(update.state.doc.toString())
          }),
        ],
      }),
    })
    view.current = instance
    return () => {
      instance.destroy()
      view.current = null
    }
    // Created once; language, theme and external value changes are applied below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    view.current?.dispatch({ effects: languageCompartment.current.reconfigure(languageExtension(language)) })
  }, [language])

  useEffect(() => {
    view.current?.dispatch({ effects: themeCompartment.current.reconfigure(dark ? oneDark : []) })
  }, [dark])

  // Discard and restore set the value from outside; typing already matches it.
  useEffect(() => {
    const current = view.current
    if (!current) return
    const existing = current.state.doc.toString()
    if (existing !== value) {
      current.dispatch({ changes: { from: 0, to: existing.length, insert: value } })
    }
  }, [value])

  return <div ref={host} className="cv-code-editor" />
}
