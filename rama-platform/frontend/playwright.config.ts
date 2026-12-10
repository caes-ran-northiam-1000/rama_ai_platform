import { defineConfig } from '@playwright/test'

// RG-D.2.3 — canonical V5 E2E foundation.
// Tests run against the REAL FastAPI backend serving the production
// rama-platform/frontend/dist build — never Vite dev/preview, never
// mocked APIs. The harness boots its own backend on a test port with
// an isolated data root (see e2e/global-setup.ts).
export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  globalTeardown: './e2e/global-teardown.ts',
  timeout: 120_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [
    ['list'],
    ['html', { outputFolder: 'e2e-report', open: 'never' }],
  ],
  outputDir: 'e2e-artifacts',
  use: {
    baseURL: process.env.RAMA_E2E_BASE_URL ?? 'http://127.0.0.1:8899',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
  },
  projects: [{ name: 'chromium', use: { browserName: 'chromium' } }],
})
