/**
 * AutocompleteMenu — the dropdown for slash commands and @mentions.
 * Renders above the textarea when the user types "/" or "@".
 */
import type { MenuOption } from './types'

interface AutocompleteMenuProps {
  options: MenuOption[]
  activeIndex: number
  isSlashMenu: boolean
  onChoose: (index: number) => void
  onHover: (index: number) => void
}

export function AutocompleteMenu({
  options,
  activeIndex,
  isSlashMenu,
  onChoose,
  onHover,
}: AutocompleteMenuProps) {
  if (!options.length) return null

  return (
    <div
      className="command-menu"
      id="composer-menu"
      role="listbox"
      aria-label={isSlashMenu ? 'Prompt commands' : 'Mention suggestions'}
    >
      {options.map((option, index) => (
        <button
          key={option.id}
          id={`composer-opt-${index}`}
          type="button"
          role="option"
          tabIndex={-1}
          aria-selected={index === activeIndex}
          className={index === activeIndex ? 'selected' : ''}
          title={option.hint}
          onMouseDown={event => event.preventDefault()}
          onMouseMove={() => { if (index !== activeIndex) onHover(index) }}
          onClick={() => onChoose(index)}
        >
          {option.label}
          {option.hint ? <span className="command-sub"> · {option.hint}</span> : null}
        </button>
      ))}
    </div>
  )
}
