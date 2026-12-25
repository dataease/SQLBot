import { defineConfig } from '@playwright/test'
import base from './playwright.config.mjs'

export default defineConfig({
  ...base,
  webServer: [],
  projects: [{ name: 'chart-line', testMatch: 'chart-line.spec.mjs' }],
  outputDir: 'output/chart-line-results',
})
