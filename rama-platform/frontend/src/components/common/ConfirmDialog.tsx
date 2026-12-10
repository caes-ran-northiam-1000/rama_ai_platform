import { useAppActions, useAppSelector } from '../../lib/store/AppStore'
import { useFocusTrap } from '../../lib/useFocusTrap'

// Unified mutating-action confirmation: chat-initiated and destructive
// actions route through this single gate. Denial performs no mutation.
//
// UX rules:
//  - Escape and clicking the backdrop cancel.
//  - Destructive confirms start with focus on Cancel, so a stray Enter
//    never deletes anything. Non-destructive ones focus the primary action.
//  - Focus is trapped while open and restored to the trigger on close.

interface Req {
  title: string
  detail?: string
  confirmLabel?: string
  destructive?: boolean
}

function Dialog({ req }: { req: Req }) {
  const a = useAppActions()
  const cancel = () => a.resolveConfirm(false)
  const confirm = () => {
    a.logAudit?.(`Confirmed: ${req.title}`, 'chat-confirm')
    a.resolveConfirm(true)
  }
  const ref = useFocusTrap<HTMLDivElement>({ onEscape: cancel })

  return (
    <div
      className="confirm-overlay"
      role="presentation"
      onMouseDown={event => { if (event.target === event.currentTarget) cancel() }}
    >
      <div
        ref={ref}
        className="confirm-dialog"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="confirm-title"
        aria-describedby={req.detail ? 'confirm-detail' : undefined}
      >
        <h2 id="confirm-title">{req.title}</h2>
        {req.detail && <p id="confirm-detail">{req.detail}</p>}
        <div className="confirm-actions">
          <button className="btn" onClick={cancel} data-autofocus={req.destructive ? true : undefined}>
            Cancel
          </button>
          <button
            className={`btn ${req.destructive ? 'danger' : 'primary'}`}
            onClick={confirm}
            data-autofocus={req.destructive ? undefined : true}
          >
            {req.confirmLabel ?? 'Confirm'}
          </button>
        </div>
      </div>
    </div>
  )
}

export default function ConfirmDialog() {
  const req = useAppSelector(s => s.pendingConfirm)
  const a = useAppActions()
  if (!req) return null
  // Keyed so a second request while one is open gets fresh focus handling.
  return <Dialog key={req.title} req={req} />
}
