import { defineConfig } from 'vitest/config'

export default defineConfig({
  test: {
    environment: 'node',
    include: ['src/lib/export/__tests__/**/*.test.ts'],
  },
})
