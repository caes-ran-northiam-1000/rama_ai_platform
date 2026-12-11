import { describe, it, expect } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import RichTextEditor from './RichTextEditor'

describe('RichTextEditor', () => {
  it('mounts without crashing', () => {
    render(<RichTextEditor content="" onChange={() => {}} />)
    expect(document.querySelector('.shelf-editor-content')).toBeTruthy()
  })

  it('renders Markdown documents in the shared rich-text editor', () => {
    render(
      <RichTextEditor
        content={'# Heading\n\n**Bold text**'}
        contentFormat="markdown"
        onChange={() => {}}
        editorLabel="Edit document"
      />,
    )

    expect(screen.getByRole('textbox', { name: 'Edit document' }).querySelector('h1')?.textContent)
      .toBe('Heading')
    expect(document.querySelector('.shelf-editor-content strong')?.textContent).toBe('Bold text')
  })

  it('previews Markdown as rendered content rather than raw Markdown text', () => {
    render(
      <RichTextEditor
        content={'# Heading\n\n**Bold text**'}
        contentFormat="markdown"
        onChange={() => {}}
      />,
    )

    fireEvent.click(screen.getByTitle('Preview rendered note'))

    const preview = document.querySelector('.shelf-editor-preview')
    expect(preview?.querySelector('h1')?.textContent).toBe('Heading')
    expect(preview?.querySelector('p strong')?.textContent).toBe('Bold text')
  })
})
