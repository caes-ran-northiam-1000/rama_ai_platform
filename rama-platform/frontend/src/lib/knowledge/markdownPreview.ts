export interface MarkdownPreviewPage {
  text?: unknown
  truncated?: unknown
  offset_chars?: unknown
  next_offset_chars?: unknown
}

export type MarkdownPreviewLoader =
  (maxChars: number, offsetChars: number) => Promise<MarkdownPreviewPage>

const codePointLength = (text: string) => {
  let length = 0
  for (const _character of text) length++
  return length
}

export async function fetchCompleteMarkdownPreview(
  loadPage: MarkdownPreviewLoader,
  pageSize = 200_000,
): Promise<string> {
  if (!Number.isSafeInteger(pageSize) || pageSize < 1) {
    throw new Error('Markdown preview page size must be a positive safe integer.')
  }

  const pages: string[] = []
  let offset = 0
  while (true) {
    const page = await loadPage(pageSize, offset)
    if (typeof page.text !== 'string') {
      throw new Error('The preview response did not contain text.')
    }
    if (page.offset_chars == null && page.truncated === true) {
      throw new Error('Markdown preview did not confirm the requested page offset.')
    }
    if (page.offset_chars != null && Number(page.offset_chars) !== offset) {
      throw new Error('Markdown preview returned an unexpected page offset.')
    }
    pages.push(page.text)
    if (page.truncated !== true) return pages.join('')

    const pageLength = codePointLength(page.text)
    if (pageLength === 0) {
      throw new Error('Markdown preview returned an empty page before the record ended.')
    }
    const expectedNextOffset = offset + pageLength
    if (!Number.isSafeInteger(expectedNextOffset) || expectedNextOffset <= offset) {
      throw new Error('Markdown preview pagination did not advance.')
    }
    const returnedNextOffset = Number(page.next_offset_chars)
    offset = Number.isSafeInteger(returnedNextOffset)
      && returnedNextOffset === expectedNextOffset
      ? returnedNextOffset
      : expectedNextOffset
  }
}
