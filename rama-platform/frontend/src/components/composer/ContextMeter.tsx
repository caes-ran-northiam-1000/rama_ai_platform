/**
 * ContextMeter — circular progress ring showing how much of the model's
 * context window the current conversation + draft occupies. Clicking it
 * opens a panel with the cached-input / fresh-input breakdown.
 */
import { CONTEXT_WINDOW_TOKENS } from './constants'
import { usePopover } from './usePopover'

interface ContextMeterProps {
  used: number
  cached: number
  input: number
}

const SIZE = 18
const STROKE = 2.6
const R = (SIZE - STROKE) / 2
const CIRC = 2 * Math.PI * R

const fmtK = (n: number) =>
  n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}K` : String(Math.round(n))

export function ContextMeter({ used, cached, input }: ContextMeterProps) {
  const popover = usePopover({ arrowNav: false })
  const pct = Math.min(100, Math.round((used / CONTEXT_WINDOW_TOKENS) * 100))
  const warn = pct >= 80
  const dash = (Math.min(used, CONTEXT_WINDOW_TOKENS) / CONTEXT_WINDOW_TOKENS) * CIRC

  return (
    <div className="menu-wrap ctx-meter-wrap" ref={popover.wrapRef}>
      <button
        ref={popover.btnRef}
        type="button"
        className={`ctx-meter${warn ? ' warn' : ''}`}
        aria-haspopup="dialog"
        aria-expanded={popover.open}
        title={`${pct}% of context window used`}
        aria-label={`Context usage: ${pct} percent`}
        onClick={() => popover.setOpen(o => !o)}
      >
        <svg width={SIZE} height={SIZE} viewBox={`0 0 ${SIZE} ${SIZE}`} aria-hidden="true">
          <circle cx={SIZE / 2} cy={SIZE / 2} r={R} fill="none" stroke="var(--border)" strokeWidth={STROKE} />
          <circle
            cx={SIZE / 2} cy={SIZE / 2} r={R} fill="none"
            stroke={warn ? 'var(--danger)' : 'var(--accent)'} strokeWidth={STROKE}
            strokeLinecap="round"
            strokeDasharray={`${dash} ${CIRC}`}
            transform={`rotate(-90 ${SIZE / 2} ${SIZE / 2})`}
          />
        </svg>
      </button>
      {popover.open && (
        <div className="menu-pop up ctx-meter-pop" role="dialog" aria-label="Context usage">
          <div className="ctx-meter-head">
            <strong>{pct}%</strong>
            <span>({fmtK(used)} / {fmtK(CONTEXT_WINDOW_TOKENS)}) context used</span>
          </div>
          <dl className="ctx-meter-rows">
            <div><dt>Conversation history</dt><dd>{fmtK(cached)}</dd></div>
            <div><dt>Draft + attachments</dt><dd>{fmtK(input)}</dd></div>
          </dl>
          <p className="ctx-meter-note muted">At the limit your context is summarized automatically — you keep working with memory intact.</p>
        </div>
      )}
    </div>
  )
}
