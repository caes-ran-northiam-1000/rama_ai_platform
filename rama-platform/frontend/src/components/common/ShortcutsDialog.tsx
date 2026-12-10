import { useFocusTrap } from '../../lib/useFocusTrap'

export const MOD_KEY = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl'
export const ALT_KEY = 'Alt'
export const SHIFT_KEY = 'Shift'
const CTRL_OR_CMD = `Ctrl / ${MOD_KEY}`
const useMod = /Mac|iPhone|iPad/.test(navigator.platform)
const k = (...keys: string[]) => keys

const GROUPS: { label: string; rows: [string, string[]][] }[] = [
  {
    label: 'Anywhere',
    rows: [
      ['Command palette', k(`${MOD_KEY} K`)],
      ['New chat', k('Alt ⇧ N')],
      ['Toggle sidebar', k(`${MOD_KEY} \\`)],
      ['This shortcut sheet', k('?')],
    ],
  },
  {
    label: 'Conversation',
    rows: [
      ['Stop generating', k('Esc')],
      ['Find in conversation', k(`${useMod ? '⌘' : 'Ctrl'} ⇧ F`)],
      ['Previous / next match', k('Enter', '⇧ Enter')],
      ['Previous / next message', k('⌥ ↑', '⌥ ↓')],
    ],
  },
  {
    label: 'Composer',
    rows: [
      ['Send', k('Enter')],
      ['New line', k('⇧ Enter')],
      ['Send (alternative)', k(`${useMod ? '⌘' : 'Ctrl'} Enter`)],
      ['Queue while Rama is responding', k('Enter')],
      ['Edit your last message', k('↑', 'when the box is empty')],
      ['Slash commands', k('/')],
      ['Mentions', k('@')],
      ['Navigate suggestions', k('↑ ↓', 'Tab to select', 'Esc to close')],
    ],
  },
]

export default function ShortcutsDialog({ onClose }: { onClose: () => void }) {
  const ref = useFocusTrap<HTMLDivElement>({ onEscape: onClose })

  return (
    <div className="dialog-overlay" onClick={onClose}>
      <div ref={ref} className="dialog-card shortcuts-dialog" role="dialog" aria-modal="true" aria-labelledby="shortcuts-title" onClick={e => e.stopPropagation()}>
        <div className="dialog-head">
          <h2 id="shortcuts-title">Keyboard shortcuts</h2>
          <button type="button" className="btn ghost icon-btn" aria-label="Close" onClick={onClose}>✕</button>
        </div>
        <div className="shortcuts-body">
          {GROUPS.map(g => (
            <section key={g.label} className="shortcut-group">
              <h3 className="group-label">{g.label}</h3>
              <dl className="shortcut-list">
                {g.rows.map(([action, keys]) => (
                  <div key={action} className="shortcut-row">
                    <dt>{action}</dt>
                    <dd>{keys.map((key, i) => <kbd key={i}>{key}</kbd>)}</dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
      </div>
    </div>
  )
}
