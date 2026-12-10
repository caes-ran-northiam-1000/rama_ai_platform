import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ResourceCapabilityOverview from './ResourceCapabilityOverview'

describe('ResourceCapabilityOverview', () => {
  it('shows shared capability and readiness data from the backend catalog', () => {
    render(<ResourceCapabilityOverview loading={false} onRefresh={() => {}} snapshot={{
      schema_version: 'v5.capabilities/2',
      counts: { available: 1, unavailable: 2, declared_only: 0 },
      providers: [{ name: 'local-model', source: 'v5.models', locality: 'local', health: 'not-probed', capabilities: ['model.local-model.chat'] }],
      capabilities: [{ id: 'model.local-model.chat', kind: 'chat', provider: 'local-model', status: 'available', locality: 'local', data_class_ceiling: 'restricted', enabled: null }],
    }} />)
    expect(screen.getByText('local-model')).toBeInTheDocument()
    expect(screen.getByText('Not probed')).toBeInTheDocument()
    expect(screen.getByText('2', { selector: 'b' })).toBeInTheDocument()
    expect(screen.getByText('unavailable')).toBeInTheDocument()
    expect(screen.getByText(/model\.local-model\.chat/)).toBeInTheDocument()
    expect(screen.getByText(/restricted data/)).toBeInTheDocument()
  })

  it('keeps the refresh action disabled while loading', () => {
    const refresh = vi.fn()
    render(<ResourceCapabilityOverview loading onRefresh={refresh} snapshot={null} />)
    const button = screen.getByRole('button', { name: 'Refreshing…' })
    expect(button).toBeDisabled()
    fireEvent.click(button)
    expect(refresh).not.toHaveBeenCalled()
  })
})
