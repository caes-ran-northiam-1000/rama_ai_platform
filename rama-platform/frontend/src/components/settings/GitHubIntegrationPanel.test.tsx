import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { rama } from '../../lib/api/ramaAdapter'
import GitHubIntegrationPanel from './GitHubIntegrationPanel'

vi.mock('../../lib/api/ramaAdapter', () => ({
  rama: vi.fn(),
}))

const request = vi.mocked(rama)

const connectedStatus = {
  configured: true,
  connected: true,
  account: {
    login: 'test-account',
    scopes: ['repo', 'workflow'],
    expires_at: null,
    refresh_expires_at: null,
  },
  requested_scopes: ['repo', 'workflow'],
  remote_revoke_url: 'https://github.com/settings/applications',
}

const repository = (id: number, full_name: string, permissions: Record<string, boolean> | null) => ({
  id,
  name: full_name.split('/').at(-1) ?? full_name,
  full_name,
  private: true,
  description: null,
  html_url: `https://github.com/${full_name}`,
  default_branch: 'main',
  permissions,
})

describe('GitHubIntegrationPanel repository access', () => {
  beforeEach(() => {
    request.mockReset()
  })

  it('shows effective permissions and appends the next repository page', async () => {
    request
      .mockResolvedValueOnce(connectedStatus as never)
      .mockResolvedValueOnce({
        repositories: [
          repository(1, 'team/admin', { admin: true }),
          repository(2, 'team/read', { pull: true }),
          repository(3, 'team/none', {
            admin: false, maintain: false, push: false, triage: false, pull: false,
          }),
          repository(4, 'team/unreported', null),
        ],
        count: 4,
        has_more: true,
        page: 1,
      } as never)
      .mockResolvedValueOnce({
        repositories: [repository(5, 'team/write', { push: true, pull: true })],
        count: 1,
        has_more: false,
        page: 2,
      } as never)

    render(<GitHubIntegrationPanel />)

    expect(await screen.findByText('Connected as @test-account')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Load repositories' }))

    expect(await screen.findByLabelText('GitHub access: Admin')).toBeInTheDocument()
    expect(screen.getByLabelText('GitHub access: Read')).toBeInTheDocument()
    expect(screen.getByLabelText('GitHub access: None')).toBeInTheDocument()
    expect(screen.getByLabelText('GitHub access: Not reported')).toBeInTheDocument()
    expect(request).toHaveBeenNthCalledWith(
      2,
      '/api/integrations/github/repositories?page=1',
    )

    fireEvent.click(screen.getByRole('button', { name: 'Load next 100 repositories' }))

    expect(await screen.findByLabelText('GitHub access: Write')).toBeInTheDocument()
    expect(screen.getByText('team/admin')).toBeInTheDocument()
    expect(screen.getByText('team/write')).toBeInTheDocument()
    expect(request).toHaveBeenNthCalledWith(
      3,
      '/api/integrations/github/repositories?page=2',
    )
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: 'Load next 100 repositories' }))
        .not.toBeInTheDocument()
    })
  })
})
