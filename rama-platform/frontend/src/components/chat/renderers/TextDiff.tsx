import ReactDiffViewer from 'react-diff-viewer-continued'

export default function TextDiff({ before, after, dark }: { before: string; after: string; dark?: boolean }) {
  return (
    <div style={{ maxHeight: 480, overflow: 'auto', borderRadius: 8 }}>
      <ReactDiffViewer
        oldValue={before}
        newValue={after}
        splitView
        useDarkTheme={!!dark}
        hideLineNumbers={false}
      />
    </div>
  )
}
