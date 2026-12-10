export type EvalCase = { question: string; expected_answer?: string; relevant?: string[] }
export type CaseParse = { cases: EvalCase[]; error: string }
export type EvalDailyMetric = {
  day: string
  requests: number
  avg_latency: number | null
  grounded_rate: number | null
  errors: number
}
const characterCount = (value: string) => Array.from(value).length

export function parseCases(text: string): CaseParse {
  const t = text.trim()
  if (!t) return { cases: [], error: '' }
  let cases: EvalCase[]
  if (t.startsWith('[') || t.startsWith('{')) {
    let parsed: unknown
    try {
      parsed = JSON.parse(t)
    } catch {
      return { cases: [], error: 'Invalid JSON. Fix the JSON array or enter one case per line.' }
    }
    if (!Array.isArray(parsed))
      return { cases: [], error: 'JSON cases must be an array of case objects.' }
    const invalid = parsed.findIndex(c => !c || typeof c !== 'object' ||
      typeof c.question !== 'string' || !c.question.trim() ||
      (c.expected_answer != null && typeof c.expected_answer !== 'string') ||
      (c.relevant != null && (!Array.isArray(c.relevant) ||
        c.relevant.some((id: unknown) => typeof id !== 'string'))))
    if (invalid >= 0)
      return { cases: [], error: `Case ${invalid + 1} needs a question and valid optional expected_answer/relevant fields.` }
    cases = parsed.map(c => ({
      question: c.question.trim(),
      expected_answer: c.expected_answer?.trim() || undefined,
      relevant: c.relevant?.map((id: string) => id.trim()).filter(Boolean),
    }))
  } else {
    cases = t.split('\n').map(l => l.trim()).filter(Boolean).map(l => {
      const [q, ...rest] = l.split('\t')
      return { question: q.trim(), expected_answer: rest.join('\t').trim() || undefined }
    })
  }
  const invalidCase = cases.findIndex(c => characterCount(c.question) > 4000 ||
    characterCount(c.expected_answer ?? '') > 20000 || (c.relevant?.length ?? 0) > 50)
  if (invalidCase >= 0)
    return { cases, error: `Case ${invalidCase + 1} exceeds the API limits: question 4,000 chars, expected answer 20,000 chars, relevant IDs 50.` }
  return { cases, error: '' }
}

export function dateSeries(daily: EvalDailyMetric[] | undefined, days: number) {
  const byDay = new Map((daily ?? []).map(row => [row.day, row]))
  const end = new Date()
  end.setUTCHours(0, 0, 0, 0)
  return Array.from({ length: days }, (_, i) => {
    const date = new Date(end)
    date.setUTCDate(end.getUTCDate() - days + i + 1)
    const key = date.toISOString().slice(0, 10)
    const row = byDay.get(key)
    return {
      day: key.slice(5), requests: row?.requests ?? 0,
      avg_latency: row?.avg_latency != null ? Math.round(row.avg_latency) : null,
      grounded: row?.grounded_rate != null ? Math.round(row.grounded_rate * 100) : null,
      errors: row?.errors ?? 0,
    }
  })
}
