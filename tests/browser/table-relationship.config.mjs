import { defineConfig } from '@playwright/test'
import base from './playwright.config.mjs'

export default defineConfig({
  ...base,
  webServer: {
    command: 'node fixtures/table-relationship/server.mjs',
    url: 'http://127.0.0.1:4291',
    reuseExistingServer: false,
    timeout: 30000,
  },
  projects: [
    {
      name: 'table-relationship',
      testMatch: 'table-relationship.spec.mjs',
      use: { baseURL: 'http://127.0.0.1:4291' },
    },
  ],
  outputDir: 'output/table-relationship-results',
})
