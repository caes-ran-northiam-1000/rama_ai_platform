import { Component, type ComponentType, type ErrorInfo, type ReactNode } from "react";
import type { FallbackProps, PreviewSource } from "../../types/handler";
import { toError } from "../../utils/assert";

export interface PreviewErrorBoundaryProps {
  children: ReactNode;
  source: PreviewSource;
  fallback: ComponentType<FallbackProps>;
  /** When any of these values change, a caught error is cleared and children re-render. */
  resetKeys?: readonly unknown[];
  onError?: (error: Error) => void;
}

interface State {
  error: Error | null;
}

/** Catches render errors from a viewer so one broken format can't take down the page. */
export class PreviewErrorBoundary extends Component<PreviewErrorBoundaryProps, State> {
  override state: State = { error: null };

  static getDerivedStateFromError(error: unknown): State {
    return { error: toError(error) };
  }

  override componentDidCatch(error: unknown, _info: ErrorInfo): void {
    this.props.onError?.(toError(error));
  }

  override componentDidUpdate(prev: PreviewErrorBoundaryProps): void {
    if (this.state.error && !sameKeys(prev.resetKeys, this.props.resetKeys)) {
      this.setState({ error: null });
    }
  }

  override render(): ReactNode {
    const { error } = this.state;
    if (error) {
      const Fallback = this.props.fallback;
      return <Fallback source={this.props.source} reason="error" error={error} />;
    }
    return this.props.children;
  }
}

function sameKeys(a?: readonly unknown[], b?: readonly unknown[]): boolean {
  if (a === b) return true;
  if (!a || !b || a.length !== b.length) return false;
  return a.every((value, i) => Object.is(value, b[i]));
}
