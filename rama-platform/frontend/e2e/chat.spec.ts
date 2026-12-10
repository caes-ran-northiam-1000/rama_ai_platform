// RG-D.2.3-A Slice C — real V5 chat UI + real /api/chat/stream SSE.
// Echo backend is infrastructure-only: this proves the PIPELINE
// (stream events, typed blocks, ordering, persistence), NOT genuine
// provider answer quality — reported separately per MA contract.
import { test, expect } from '@playwright/test'
import { ensureFixtures } from './fixtures'
import { join } from 'node:path'

const USER = { username: 'e2e-user', password: 'e2e-pass-123' }

test('slice C: chat UI streams canonical blocks', async ({ page, request }) => {
  test.setTimeout(300_000)
  ensureFixtures()

  // --- login via the real UI ---
  await page.goto('/')
  await page.locator('input[autocomplete="username"]').fill(USER.username)
  await page.locator('input[type="password"]').first().fill(USER.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  // dismiss onboarding overlay if present (it intercepts clicks) —
  // wait for it to render first, then Skip through or close it
  const overlay = page.locator('.command-overlay.onboarding')
  try {
    await overlay.waitFor({ state: 'visible', timeout: 8_000 })
    const skip = page.locator('.onboarding-actions button:has-text("Skip")')
    if (await skip.count()) { await skip.first().click() }
    else { await page.keyboard.press('Escape') }
    await overlay.waitFor({ state: 'hidden', timeout: 5_000 }).catch(() => {})
  } catch { /* no onboarding */ }

  // AppShell appears once authenticated — navigate to Chats
  const chatsBtn = page.getByRole('button', { name: 'Chats', exact: true }).first()
  await expect(chatsBtn).toBeVisible({ timeout: 30_000 })
  await chatsBtn.click()
  await expect(page.locator('textarea[aria-label="Message"]')).toBeVisible({ timeout: 30_000 })

  // --- capture the real SSE stream ---
  const sseEvents: string[] = []
  const ssePayloads: {ev:string,seq:number}[] = []
  page.on('response', async res => {
    if (res.url().includes('/api/chat/stream') && res.request().method() === 'POST') {
      try {
        const body = await res.text()
        let cur = ''
        for (const line of body.split('\n')) {
          if (line.startsWith('event:')) { cur = line.slice(6).trim(); sseEvents.push(cur) }
          else if (line.startsWith('data:') && cur === 'v5') {
            try { const d = JSON.parse(line.slice(5));
              const e = d.event ?? d;
              ssePayloads.push({ ev: e.type, seq: e.seq }) } catch {}
          }
        }
      } catch { /* stream may still be open */ }
    }
  })

  // --- submit a question that retrieves the ingested fixtures ---
  const ta = page.locator('textarea[aria-label="Message"]')
  await ta.fill('Tell me about Newton, his life and discoveries.')
  await page.locator('button[aria-label="Send message"]').click()

  // wait for the assistant answer to render — the send button is
  // disabled whenever the input is empty, so it is NOT a stream signal.
  // The stop button only exists while streaming; wait for it to go.
  const stop = page.locator('button.streaming-stop, button:has-text("■ Stop")')
  await expect(stop).toBeVisible({ timeout: 15_000 }).catch(() => {})
  await expect(stop).toHaveCount(0, { timeout: 120_000 })
  // assistant article rendered (echo backend = infra proof only)
  // tie the assertion to THIS submission: the assistant article that
  // follows the user message containing our exact question — stale
  // assistant content from prior turns cannot satisfy it.
  const myQuestion = 'Tell me about Newton, his life and discoveries.'
  const assistant = page.locator('article.message.user',
    { hasText: myQuestion })
    .locator('xpath=following::article[contains(@class,"assistant")][1]')
  await expect(assistant).toBeVisible({ timeout: 60_000 })
  await expect.poll(async () => (await assistant.innerText()).trim().length,
    { timeout: 90_000 }).toBeGreaterThan(0)

  // evidence: canonical v5 events present, single terminal done
  const v5 = sseEvents.filter(e => e === 'v5')
  const dones = sseEvents.filter(e => e === 'done')
  expect(v5.length, 'canonical v5 events').toBeGreaterThan(0)
  expect(dones.length, 'legacy done events').toBeGreaterThanOrEqual(1)
  // typed content precedes terminal: last v5 payload type is 'done'
  const typed = ssePayloads.filter(p => p.ev && p.ev !== 'done')
  expect(typed.length, 'typed block events').toBeGreaterThan(0)
  const doneIdx = ssePayloads.map(p => p.ev).lastIndexOf('done')
  expect(doneIdx, 'canonical done present').toBeGreaterThanOrEqual(0)
  // terminal contract: exactly one canonical done; no block events after it
  expect(ssePayloads.filter(p => p.ev === 'done')).toHaveLength(1)
  expect(ssePayloads.slice(doneIdx + 1).filter(p => p.ev.startsWith('block')),
    'no block events after done').toHaveLength(0)
  console.log('SSE sequence:', ssePayloads.map(p => `${p.seq}:${p.ev}`).join(' '))

  // typed content rendered — exactly one assistant reply to this prompt
  await expect(page.locator('article.message.assistant')).toHaveCount(1)
})
