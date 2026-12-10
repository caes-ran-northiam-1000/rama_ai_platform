import { DiffEditor } from '@monaco-editor/react'

export default function MonacoDiff({ before, after, language }: { before: string; after: string; language?: string }) {
  return (
    <div style={{ height: '100%', minHeight: 320 }}>
      <DiffEditor
        height="100%"
        language={language || 'plaintext'}
        original={before}
        modified={after}
        options={{ readOnly: true, renderSideBySide: true, minimap: { enabled: false }, fontSize: 12 }}
      />
    </div>
  )
}
