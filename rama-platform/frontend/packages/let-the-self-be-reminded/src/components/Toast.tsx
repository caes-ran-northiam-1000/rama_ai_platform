import { useToastStore } from '../lib/toast';

export function ToastViewport() {
  const toasts = useToastStore((s) => s.toasts);
  const dismiss = useToastStore((s) => s.dismiss);

  return (
    <div className="toasts" role="status" aria-live="polite">
      {toasts.map((toast) => {
        const action = toast.action;
        return (
          <div key={toast.id} className="toast">
            <span>{toast.message}</span>
            {action && (
              <button
                className="btn btn--ghost"
                onClick={() => {
                  action.onAction();
                  dismiss(toast.id);
                }}
              >
                {action.label}
              </button>
            )}
            <button className="icon-btn icon-btn--sm" aria-label="Dismiss" onClick={() => dismiss(toast.id)}>
              ×
            </button>
          </div>
        );
      })}
    </div>
  );
}
