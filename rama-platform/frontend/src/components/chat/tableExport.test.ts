import { describe, expect, it } from 'vitest'
import { serializeTable } from './tableExport'

describe('table CSV and TSV export', () => {
  const columns = ['name', 'score', 'note']
  const rows = [
    ['Ada', '98', 'comma, and quote: "great"'],
    ['Grace', '91', 'line one\nline two'],
  ]

  it('quotes delimiters, escaped quotes, and embedded newlines in CSV cells', () => {
    expect(serializeTable(columns, rows, ',')).toBe(
      'name,score,note\r\n'
      + 'Ada,98,"comma, and quote: ""great"""\r\n'
      + 'Grace,91,"line one\nline two"')
  })

  it('preserves CSV formula safety when serializing user-supplied cells', () => {
    expect(serializeTable(['name', 'note'], [['Ada', '=1+1']], ','))
      .toBe("name,note\r\nAda,'=1+1")
  })

  it('uses tab separators while still quoting embedded tabs and quotes', () => {
    expect(serializeTable(['name', 'note'], [['Ada', 'a\tb "c"']], '\t'))
      .toBe('name\tnote\r\nAda\t"a\tb ""c"""')
  })
})
