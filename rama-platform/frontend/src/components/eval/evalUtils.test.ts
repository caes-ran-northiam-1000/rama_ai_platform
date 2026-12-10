import { describe, expect, it } from 'vitest'
import { dateSeries, parseCases } from './evalUtils'

describe('parseCases', () => {
  it('parses JSON cases and line-based question/answer pairs', () => {
    expect(parseCases('[{"question":"Q","expected_answer":"A","relevant":["id"]}]')).toEqual({
      cases: [{ question: 'Q', expected_answer: 'A', relevant: ['id'] }],
      error: '',
    })
    expect(parseCases('Q\tA')).toEqual({
      cases: [{ question: 'Q', expected_answer: 'A' }],
      error: '',
    })
  })

  it('reports malformed JSON, invalid objects, and API field limits', () => {
    expect(parseCases('[{"question":')).toMatchObject({ error: expect.stringContaining('Invalid JSON') })
    expect(parseCases('{"question":"Q"}')).toMatchObject({ error: expect.stringContaining('must be an array') })
    expect(parseCases('[{"question":""}]')).toMatchObject({ error: expect.stringContaining('Case 1') })
    expect(parseCases(JSON.stringify([{ question: 'q'.repeat(4001) }]))).toMatchObject({
      error: expect.stringContaining('4,000 chars'),
    })
    expect(parseCases(JSON.stringify([{ question: '😀'.repeat(4000) }])).error).toBe('')
    expect(parseCases(JSON.stringify([{ question: 'Q', relevant: Array(51).fill('id') }]))).toMatchObject({
      error: expect.stringContaining('50'),
    })
  })
})

describe('dateSeries', () => {
  it('fills missing dates with explicit zero counts while preserving measured points', () => {
    const today = new Date()
    today.setUTCHours(0, 0, 0, 0)
    const yesterday = new Date(today)
    yesterday.setUTCDate(today.getUTCDate() - 1)
    const key = yesterday.toISOString().slice(0, 10)

    expect(dateSeries([{ day: key, requests: 4, avg_latency: 10.6, grounded_rate: 0.5, errors: 1 }], 3)).toEqual([
      { day: new Date(today.getTime() - 2 * 86400000).toISOString().slice(5, 10), requests: 0, avg_latency: null, grounded: null, errors: 0 },
      { day: key.slice(5), requests: 4, avg_latency: 11, grounded: 50, errors: 1 },
      { day: today.toISOString().slice(5, 10), requests: 0, avg_latency: null, grounded: null, errors: 0 },
    ])
  })
})
