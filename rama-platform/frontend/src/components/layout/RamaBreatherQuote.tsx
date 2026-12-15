import { useEffect, useRef, useState } from 'react'
import quotes from '../../data/rama_quotes.json'

type RamaQuote = (typeof quotes)[number]

function shuffledIndices(excludeFirst?: number) {
  const order = quotes.map((_, index) => index)
  for (let index = order.length - 1; index > 0; index -= 1) {
    const other = Math.floor(Math.random() * (index + 1))
    ;[order[index], order[other]] = [order[other]!, order[index]!]
  }
  if (order.length > 1 && order[0] === excludeFirst) {
    const other = 1 + Math.floor(Math.random() * (order.length - 1))
    ;[order[0], order[other]] = [order[other]!, order[0]!]
  }
  return order
}

function StaggeredWords({ text }: { text: string }) {
  return (
    <span className="rama-breather-quote-words" aria-hidden="true">
      {text.split(/(\s+)/).map((part, index) => part.trim()
        ? <span className="rama-breather-word" style={{ animationDelay: `${index * 24}ms` }} key={`${index}-${part}`}>{part}</span>
        : part)}
    </span>
  )
}

export default function RamaBreatherQuote() {
  const deck = useRef<number[]>([])
  const [quoteIndex, setQuoteIndex] = useState(() => {
    const order = shuffledIndices()
    deck.current = order.slice(1)
    return order[0] ?? 0
  })
  const currentIndex = useRef(quoteIndex)
  const quote = quotes[quoteIndex] as RamaQuote

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (deck.current.length === 0) deck.current = shuffledIndices(currentIndex.current)
      const nextIndex = deck.current.shift()
      if (nextIndex === undefined) return
      currentIndex.current = nextIndex
      setQuoteIndex(nextIndex)
    }, 60_000)
    return () => window.clearInterval(timer)
  }, [])

  return (
    <section className="rama-breather-quote" aria-label="Rama quote">
      <p className="rama-breather-quote-text" key={quote.id} aria-live="polite" aria-atomic="true">
        <span className="sr-only">{quote.text}</span>
        <StaggeredWords text={quote.text} />
      </p>
      <p className="rama-breather-attribution" key={`${quote.id}-attribution`}>
        <span>{quote.author}{quote.paraphrase ? ' · paraphrase' : ''}</span>
        <span className="rama-breather-source">{quote.source}</span>
      </p>
      <p className="rama-breather-note" key={`${quote.id}-note`}>{quote.note}</p>
    </section>
  )
}
