import { memo, useCallback, useEffect, useMemo, useState } from 'react'
import { escapeHtml, fileExtension, highlightCode, languageLabel } from '../../lib/chat/highlight'
import { copyText } from '../../lib/chat/clipboard'
import { announce } from '../../lib/chat/announcer'
import Icon from '../common/Icon'

const COLLAPSE_ABOVE = 28        // blocks longer than this start collapsed…
const COLLAPSED_PX = 360         // …showing roughly this many pixels
const LIVE_PLAIN_ABOVE = 12_000  // while streaming, don't re-highlight huge blocks every frame

const readWrap = () => { try { return localStorage.getItem('rama.code.wrap') === '1' } catch { return false } }

interface Props { text: string; language: string; complete?: boolean }

function CodeBlock({ text, language, complete = true }: Props) {
  const [wrap, setWrap] = useState(readWrap)
  const [expanded, setExpanded] = useState(false)
  const [copied, setCopied] = useState(false)
  const [html, setHtml] = useState('')

  const lineCount = useMemo(() => Math.max(1, text.split('\n').length), [text])
  const collapsible = lineCount > COLLAPSE_ABOVE
  const label = languageLabel(language)
  const plain = useMemo(() => escapeHtml(text), [text])

  // Highlight once per settled block; while streaming, skip very large blocks
  // and re-highlight only when the fence closes or the text changes meaningfully.
  useEffect(() => {
    let active = true
    const shouldHighlight = complete || text.length <= LIVE_PLAIN_ABOVE
    if (!shouldHighlight) { setHtml(''); return }
    void highlightCode(text, language).then(value => { if (active) setHtml(value) })
    return () => { active = false }
  }, [text, language, complete])

  const toggleWrap = useCallback(() => setWrap(w => {
    const next = !w
    try { localStorage.setItem('rama.code.wrap', next ? '1' : '0') } catch { /* storage unavailable */ }
    return next
  }), [])

  const copy = useCallback(async () => {
    if (await copyText(text)) {
      setCopied(true); announce('Code copied to clipboard.')
      window.setTimeout(() => setCopied(false), 1600)
    } else announce('Copy failed. Select the code and copy it manually.', 'assertive')
  }, [text])

  const download = useCallback(() => {
    const name = `snippet.${fileExtension(language)}`
    const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }))
    const a = document.createElement('a')
    a.href = url; a.download = name
    document.body.appendChild(a); a.click(); a.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    announce(`Downloaded ${name}.`)
  }, [text, language])

  const shownHtml = html || plain

  return (
    <figure className="cb" data-wrap={wrap} data-collapsed={collapsible && !expanded} data-numbers={!wrap && lineCount > 5}>
      <div className="cb-head">
        <span className="cb-lang">{label}<span className="cb-count"> · {lineCount} line{lineCount === 1 ? '' : 's'}</span></span>
        <span className="cb-actions">
          <button type="button" aria-pressed={wrap} onClick={toggleWrap} title="Toggle line wrapping">Wrap</button>
          <button type="button" onClick={download} aria-label={`Download ${label} code as a file`} title="Download as file">
            <Icon name="download" size={14} /><span>Download</span>
          </button>
          <button type="button" onClick={() => void copy()} aria-label={`Copy ${label} code`}>
            <Icon name={copied ? 'check' : 'copy'} size={14} /><span>{copied ? 'Copied' : 'Copy'}</span>
          </button>
        </span>
      </div>
      <div className="cb-body">
        {!wrap && lineCount > 5 && (
          <div className="cb-gutter" aria-hidden="true">
            {Array.from({ length: lineCount }, (_, i) => <span key={i}>{i + 1}</span>)}
          </div>
        )}
        <pre tabIndex={0} aria-label={`${label} code, ${lineCount} line${lineCount === 1 ? '' : 's'}`}>
          <code className={language ? `language-${language}` : undefined} dangerouslySetInnerHTML={{ __html: shownHtml }} />
        </pre>
      </div>
      {collapsible && (
        <button type="button" className="cb-more" aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>
          {expanded ? 'Show less' : `Show all ${lineCount} lines`}
          <Icon name="chevron-down" size={14} />
        </button>
      )}
    </figure>
  )
}

export default memo(CodeBlock)
