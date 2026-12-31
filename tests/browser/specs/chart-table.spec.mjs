import { test, expect } from '@playwright/test'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const frontend = fileURLToPath(new URL('../../../frontend/', import.meta.url))
const require = createRequire(path.join(frontend, 'package.json'))
let script, styles

test.beforeAll(async () => {
  const { build } = await import(require.resolve('vite'))
  const [{ output }] = await build({
    root: frontend,
    configFile: false,
    logLevel: 'error',
    define: { 'process.env.NODE_ENV': JSON.stringify('production') },
    resolve: { alias: { '@': path.join(frontend, 'src') } },
    build: {
      write: false,
      lib: {
        entry: path.join(frontend, 'src/views/chat/component/charts/Table.ts'),
        name: 'SQLBotCharts',
        formats: ['iife'],
      },
    },
  })
  script = output.find((file) => file.type === 'chunk').code
  styles = output.find((file) => file.fileName.endsWith('.css')).source
})

async function renderTable(page, values) {
  // Give the real locale module an origin for localStorage without running a server.
  await page.route('http://sqlbot.test/**', (route) =>
    route.fulfill({
      contentType: 'text/html',
      body: '<div style="width:600px;height:360px"><div id="chart"></div></div>',
    })
  )
  await page.goto('http://sqlbot.test/')
  await page.addStyleTag({ content: styles })
  await page.addScriptTag({ content: script })
  await page.evaluate(async (values) => {
    const chart = new window.SQLBotCharts.Table('chart')
    chart.init(
      [
        { name: 'Row', value: 'id' },
        { name: 'Profit', value: 'profit', formatNumber: true },
      ],
      values.map((profit, id) => ({ id, profit })),
      ['profit']
    )
    window.sheet = chart.table
    await window.sheet.render()
    // The initial ResizeObserver callback rebuilds the header even at the same size.
    await new Promise((resolve) => window.sheet.once('layout:after-render', resolve))
  }, values)
}

async function sortAndCheck(page, expectedIds, field = 'profit') {
  // S2 updates row order before the replacement header icons finish layout.
  const position = await page.waitForFunction((field) => {
    const cell = window.sheet.facet.getColCells().find((cell) => cell.getMeta().field === field)
    const icon = cell?.getActionIcons()[0]?.getBounds()
    const header = cell?.getBackgroundShape()?.getBounds()
    if (!icon || !header) return false

    const [x, y] = icon.center
    const [halfWidth, halfHeight] = icon.halfExtents
    if (![x, y, halfWidth, halfHeight].every(Number.isFinite)) return false
    if (halfWidth <= 0 || halfHeight <= 0) return false

    const [left, top] = header.min
    const [right, bottom] = header.max
    return x > left && x < right && y > top && y < bottom && { x, y }
  }, field)
  await page.locator('#chart').click({ position: await position.jsonValue() })
  await position.dispose()
  await expect
    .poll(() => page.evaluate(() => window.sheet.dataSet.getDisplayDataSet().map((row) => row.id)))
    .toEqual(expectedIds)
}

test('negative fractions sort below the integer with the same whole part', async ({ page }) => {
  await renderTable(page, [-2.5, 3, -2, -2.05, 0, -1, -1.1, 10])
  await sortAndCheck(page, [7, 1, 4, 5, 6, 2, 3, 0])
  await sortAndCheck(page, [0, 3, 2, 6, 5, 4, 1, 7])
})

test('decimal strings keep precision and numerically equal rows stay in input order', async ({
  page,
}) => {
  await renderTable(page, [
    '9007199254740992',
    '9007199254740993',
    ' +002.00 ',
    2,
    '2e0',
    '.1',
    '1e-8',
    '-0.0',
    0,
  ])
  await sortAndCheck(page, [1, 0, 2, 3, 4, 5, 6, 7, 8])
  await sortAndCheck(page, [7, 8, 6, 5, 2, 3, 4, 0, 1])
})

test('sorting preserves the order of nulls and the numeric and text groups', async ({ page }) => {
  await renderTable(page, ['beta', null, 3, null, 'alpha', '12'])
  await sortAndCheck(page, [0, 4, 5, 2, 1, 3])
  await sortAndCheck(page, [1, 3, 2, 5, 4, 0])
})

test('third click restores the original result order', async ({ page }) => {
  await renderTable(page, [1, 3, 2])
  await sortAndCheck(page, [1, 2, 0])
  await sortAndCheck(page, [0, 2, 1])
  await sortAndCheck(page, [0, 1, 2])
})

test('clearing one sort leaves other active columns in effect', async ({ page }) => {
  await renderTable(page, [1, 3, 2])
  await sortAndCheck(page, [2, 1, 0], 'id')
  await sortAndCheck(page, [1, 2, 0])
  await sortAndCheck(page, [0, 2, 1])
  await sortAndCheck(page, [2, 1, 0])
})

test('long decimal strings with different last digits stay distinct', async ({ page }) => {
  await renderTable(page, ['1234567890123456.04', '1234567890123456.03', '1234567890123456.05'])
  await sortAndCheck(page, [2, 0, 1])
  await sortAndCheck(page, [1, 0, 2])
})
