import { defineConfig } from '@playwright/test'
import base from './playwright.config.mjs'

export default defineConfig({
  ...base,
  webServer: [],
  projects: [{ name: 'chart-table', testMatch: 'chart-table.spec.mjs' }],
  outputDir: 'output/chart-table-results',
})
