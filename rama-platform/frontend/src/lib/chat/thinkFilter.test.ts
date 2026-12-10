import { describe, expect, it } from 'vitest'
import { stripThinkBlocks, stripThinkFromBlocks, ThinkTagFilter } from './thinkFilter'

describe('ThinkTagFilter', () => {
  it('hides think blocks when tags are split across arbitrary chunks', () => {
    const filter = new ThinkTagFilter()
    const text = 'Visible <think>private thoughts</think> answer.'
    const chunks = [...text]
    const output = chunks.map(chunk => filter.push(chunk)).join('') + filter.finish()

    expect(output).toBe('Visible  answer.')
  })

  it('hides escaped delimiters and mixed raw/escaped tags across chunks', () => {
    const filter = new ThinkTagFilter()
    const chunks = [
      '&l',
      't;thi',
      'nk&g',
      't;We need to write an essay about this. We need to explain the plan.',
      '&lt;/thi',
      'nk&g',
      't;The answer is 42.',
    ]
    const output = chunks.map(chunk => filter.push(chunk)).join('') + filter.finish()

    expect(output).toBe('The answer is 42.')
    expect(output).not.toContain('think')

    expect(stripThinkBlocks(
      '<think>We need to write an essay about this.&lt;/think&gt;The answer.',
    )).toBe('The answer.')
    expect(stripThinkBlocks(
      '&#x3c;think&#x3e;private&#x3c;/think&#x3e;Visible',
    )).toBe('Visible')
  })

  it('handles nested, mixed-case, and unterminated tags without exposing hidden text', () => {
    expect(stripThinkBlocks('A <think>one <THINK>two</think> three</think> B'))
      .toBe('A  B')
    expect(stripThinkBlocks('A <think>hidden and never closed')).toBe('A ')
    expect(stripThinkBlocks('A <think unfinished')).toBe('A ')
  })

  it('preserves ordinary response text and strips an unmatched closing tag', () => {
    expect(stripThinkBlocks('I think this is useful. </think>More response.'))
      .toBe('I think this is useful. More response.')
  })

  it('sanitizes rich block text and data before UI delivery', () => {
    const blocks = stripThinkFromBlocks([{
      block_id: 'text',
      type: 'prose',
      schema_version: '1',
      state: 'complete',
      text: 'Shown <think>hidden</think> text',
      data: { label: 'Shown', rows: [['<think>private</think>', 'visible']] },
      provenance: { note: 'Shown &lt;think&gt;private&lt;/think&gt; text' },
      truncated: false,
    }])

    expect(blocks[0].text).toBe('Shown  text')
    expect(blocks[0].data.rows).toEqual([['', 'visible']])
    expect(blocks[0].provenance.note).toBe('Shown  text')
  })
})
