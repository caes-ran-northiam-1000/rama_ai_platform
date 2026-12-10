import { useAppActions, useAppState } from '../../lib/store/AppStore'
import Icon from './Icon'

/**
 * Toasts live in a persistent aria-live region so screen readers actually
 * announce them (a live region that mounts together with its content is
 * often skipped). Timing is owned by the store: 2.6s normally, 6s when the
 * toast carries an Undo action.
 */
export default function Toast() {
  const { toast } = useAppState(s => ({ toast: s.toast }))
  const a = useAppActions()

  return (
    <div className="toast-region" role="status" aria-live="polite" aria-atomic="true">
      {toast && (
        <div className="toast" key={toast.message}>
          <span>{toast.message}</span>
          {toast.undo && (
            <button
              type="button"
              onClick={() => {
                toast.undo?.()
                a.showToast('Action undone')
              }}
            >
              Undo
            </button>
          )}
          <button type="button" className="toast-close" onClick={a.dismissToast} aria-label="Dismiss notification">
            <Icon name="close" size={14} />
          </button>
        </div>
      )}
    </div>
  )
}
