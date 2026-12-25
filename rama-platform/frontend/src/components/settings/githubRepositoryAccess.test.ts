import { describe, expect, it } from 'vitest'

import { getGitHubRepositoryAccess } from './githubRepositoryAccess'

describe('GitHub repository access summary', () => {
  it('prefers the strongest permission when GitHub returns overlapping flags', () => {
    expect(getGitHubRepositoryAccess({
      admin: true, maintain: true, push: true, triage: true, pull: true,
    })).toMatchObject({ level: 'admin', label: 'Admin' })
    expect(getGitHubRepositoryAccess({ maintain: true, push: true })).toMatchObject({
      level: 'maintain', label: 'Maintain',
    })
  })

  it('distinguishes write, triage, and read-only access', () => {
    expect(getGitHubRepositoryAccess({ push: true, pull: true })).toMatchObject({
      level: 'write', label: 'Write',
    })
    expect(getGitHubRepositoryAccess({ triage: true, pull: true })).toMatchObject({
      level: 'triage', label: 'Triage',
    })
    expect(getGitHubRepositoryAccess({ pull: true })).toMatchObject({
      level: 'read', label: 'Read',
    })
  })

  it('distinguishes no access from permission data GitHub did not report', () => {
    expect(getGitHubRepositoryAccess({ admin: false, maintain: false, push: false, triage: false, pull: false }))
      .toMatchObject({ level: 'none', label: 'None' })
    expect(getGitHubRepositoryAccess(null)).toMatchObject({
      level: 'unknown', label: 'Not reported',
    })
    expect(getGitHubRepositoryAccess(undefined)).toMatchObject({
      level: 'unknown', label: 'Not reported',
    })
  })
})
