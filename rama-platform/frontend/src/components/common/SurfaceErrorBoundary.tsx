import { Component, type ReactNode } from 'react'
import Icon from './Icon'
import './surface-error.css'

interface Props { children: ReactNode }
interface State { failed: boolean }

/**
 * Page-level isolation: a render crash in one surface degrades to a
 * recoverable panel instead of unmounting the whole app shell. Keyed by
 * view in AppShell so navigating away resets the boundary.
 */
export default class SurfaceErrorBoundary extends Component<Props, State> {
  state: State = { failed: false }

  static getDerivedStateFromError(): State {
    return { failed: true }
  }

  componentDidCatch(error: Error) {
    console.error('Surface render failed', error)
  }

  private retry = () => this.setState({ failed: false })

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <div className="surface-error" role="alert">
        <span className="surface-error-icon" aria-hidden><Icon name="help" size={22} /></span>
        <h2 className="surface-error-title">This workspace could not be displayed</h2>
        <p className="muted">Something went wrong while rendering this page. Your data is unchanged.</p>
        <div className="surface-error-actions">
          <button type="button" className="btn primary" onClick={this.retry}>Try again</button>
          <button type="button" className="btn" onClick={() => window.location.reload()}>Reload app</button>
        </div>
      </div>
    )
  }
}
