import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import RichTextEditor from './RichTextEditor'

describe('RichTextEditor', () => {
  it('mounts without crashing', () => {
    render(<RichTextEditor content="" onChange={() => {}} />)
    expect(document.querySelector('.shelf-editor-content')).toBeTruthy()
  })
})
