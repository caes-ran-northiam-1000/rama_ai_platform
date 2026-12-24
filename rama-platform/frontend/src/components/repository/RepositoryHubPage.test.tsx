import { describe, expect, it } from 'vitest'

import {
  formatReviewPatch,
  getReviewLinePositions,
  isValidBaseCommit,
  isValidWorktreeTaskId,
} from './RepositoryHubPage'

describe('Repository Hub review and worktree helpers', () => {
  it('annotates unified diff rows with old and new file line numbers', () => {
    const patch = [
      '@@ -10,2 +10,3 @@',
      ' context',
      '-removed',
      '+added',
      '+another addition',
    ].join('\n')

    const formatted = formatReviewPatch(patch)

    expect(formatted).toContain('   10    10 |   context')
    expect(formatted).toContain('   11       | - removed')
    expect(formatted).toContain('         11 | + added')
    expect(formatted).toContain('         12 | + another addition')
  })

  it('preserves hunk headers and no-newline markers', () => {
    const patch = '@@ -1 +1 @@\n-old\n+new\n\\ No newline at end of file'
    const formatted = formatReviewPatch(patch)

    expect(formatted).toContain('@@ -1 +1 @@')
    expect(formatted).toContain('\\ No newline at end of file')
  })

  it('offers only old/new file positions present in diff hunks', () => {
    const patch = [
      '@@ -4,3 +4,4 @@',
      ' context',
      '-removed',
      '+added',
      '+another addition',
    ].join('\n')

    expect(getReviewLinePositions(patch)).toEqual([
      { line: 4, side: 'LEFT' },
      { line: 4, side: 'RIGHT' },
      { line: 5, side: 'LEFT' },
      { line: 5, side: 'RIGHT' },
      { line: 6, side: 'RIGHT' },
    ])
    expect(getReviewLinePositions('')).toEqual([])
    expect(getReviewLinePositions('not a patch')).toEqual([])
  })

  it('accepts safe task identifiers and rejects unsafe or oversized values', () => {
    expect(isValidWorktreeTaskId('task-api-refactor')).toBe(true)
    expect(isValidWorktreeTaskId('T1')).toBe(true)
    expect(isValidWorktreeTaskId('../escape')).toBe(false)
    expect(isValidWorktreeTaskId('task with spaces')).toBe(false)
    expect(isValidWorktreeTaskId('a'.repeat(33))).toBe(false)
  })

  it('accepts only abbreviated or full hexadecimal commit SHAs', () => {
    expect(isValidBaseCommit('abcdef0')).toBe(true)
    expect(isValidBaseCommit('a'.repeat(40))).toBe(true)
    expect(isValidBaseCommit('main')).toBe(false)
    expect(isValidBaseCommit('abc123')).toBe(false)
    expect(isValidBaseCommit('g'.repeat(40))).toBe(false)
  })
})
