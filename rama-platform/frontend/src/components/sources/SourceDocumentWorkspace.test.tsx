import { useState } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import SourceDocumentWorkspace from './SourceDocumentWorkspace'

vi.mock('../shelf/RichTextEditor', () => ({
  default: ({ content, onChange, onEdit, onSave, editing }: {
    content: string
    onChange: (html: string, text: string) => void
    onEdit?: () => void
    onSave?: () => void
    editing: boolean
  }) => <div>
    <textarea aria-label="Edit source text" value={content}
      onChange={event => onChange(event.target.value, event.target.value)} />
    {!editing && onEdit && <button type="button" onClick={onEdit}>Edit record</button>}
    {editing && onSave && <button type="button" onClick={onSave}>Save and reindex</button>}
  </div>,
}))

describe('SourceDocumentWorkspace', () => {
  it('filters extracted content to a selected document page', () => {
    render(<SourceDocumentWorkspace
      title="report.pdf" text="Document preview" notice="" editing={false}
      canEdit={false} canSave={false} loading={false} saving={false}
      answer="" citations={[]} asking={false} askError="" highlightedElementId=""
      elements={[
        { id: 'p1', type: 'text', page: 1, text: 'First page content' },
        { id: 'p2', type: 'text', page: 2, text: 'Second page content' },
      ]}
      onClose={() => {}} onEdit={() => {}} onTextChange={() => {}}
      onCancel={() => {}} onSave={() => {}}
      onAsk={() => {}} onCitationSelect={() => {}}
    />)

    expect(screen.getByText('First page content')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Page'), { target: { value: '2' } })
    expect(screen.queryByText('First page content')).toBeNull()
    expect(screen.getByText('Second page content')).toBeTruthy()
  })

  it('submits a question scoped to the selected page and passage', () => {
    const ask = vi.fn()
    render(<SourceDocumentWorkspace
      title="report.pdf" text="Document preview" notice="" editing={false}
      canEdit={false} canSave={false} loading={false} saving={false}
      answer="" citations={[]} asking={false} askError="" highlightedElementId=""
      elements={[{ id: 'p2', type: 'text', page: 2, text: 'Second page evidence' }]}
      onClose={() => {}} onEdit={() => {}} onTextChange={() => {}}
      onCancel={() => {}} onSave={() => {}} onAsk={ask} onCitationSelect={() => {}}
    />)
    fireEvent.click(screen.getByRole('button', { name: 'Use passage as scope' }))
    fireEvent.change(screen.getByLabelText('Question'), {
      target: { value: 'What does this passage establish?' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Ask document' }))

    expect(ask).toHaveBeenCalledWith(
      'What does this passage establish?', 2, 'Second page evidence',
    )
  })

  it('fills a page and lets the user edit and save text', () => {
    const save = vi.fn()
    function Harness() {
      const [text, setText] = useState('# Original')
      const [editing, setEditing] = useState(false)
      return <SourceDocumentWorkspace
        title="notes.md"
        text={text}
        notice="The complete record is loaded."
        editing={editing}
        canEdit
        canSave={text !== '# Original'}
        loading={false}
        saving={false}
        answer=""
        citations={[]}
        asking={false}
        askError=""
        highlightedElementId=""
        onClose={() => {}}
        onEdit={() => setEditing(true)}
        onTextChange={setText}
        onCancel={() => { setText('# Original'); setEditing(false) }}
        onSave={() => save(text)}
        onAsk={() => {}}
        onCitationSelect={() => {}}
      />
    }

    render(<Harness />)
    expect(screen.getByRole('region', { name: 'Document workspace' })).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('button', { name: 'Back to Library' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Edit record' }))
    const editor = screen.getByRole('textbox', { name: 'Edit source text' })
    fireEvent.change(editor, { target: { value: '# Updated' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save and reindex' }))

    expect(save).toHaveBeenCalledWith('# Updated')
  })
})
