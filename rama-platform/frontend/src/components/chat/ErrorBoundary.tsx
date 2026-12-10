import { Component, type ReactNode } from 'react'
import { reportRendererFailure } from '../../lib/chat/canvas'

interface Props {
  label: string
  /** Telemetry tags: which surface and artifact kind failed. */
  meta?: { view?: string; kind?: string }
  children: ReactNode
}

interface State {
  error: Error | null
}

/** Keeps one broken artifact from taking down the whole Canvas panel. */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error) {
    reportRendererFailure(this.props.label, error, this.props.meta)
  }

  render() {
    if (this.state.error) {
      return (
        <div role="alert" className="cv-notice is-error">
          <strong>Couldn&apos;t show this {this.props.label}.</strong>
          <div className="cv-notice-body">{this.state.error.message}</div>
        </div>
      )
    }
    return this.props.children
  }
}
