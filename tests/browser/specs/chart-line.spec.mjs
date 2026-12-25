import { test, expect } from '@playwright/test'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const frontend = fileURLToPath(new URL('../../../frontend/', import.meta.url))
const require = createRequire(path.join(frontend, 'package.json'))
let chartScript

test.beforeAll(async () => {
  const { build } = await import(require.resolve('vite'))
  const result = await build({
    root: frontend,
    configFile: false,
    logLevel: 'error',
    resolve: { alias: { '@': path.join(frontend, 'src') } },
    build: {
      write: false,
      lib: {
        entry: path.join(frontend, 'src/views/chat/component/charts/Line.ts'),
        name: 'SQLBotCharts',
        formats: ['iife'],
      },
    },
  })
  chartScript = result[0].output[0].code
})

const month = { type: 'x', name: 'Month', value: 'month' }
const sales = { type: 'y', name: 'Sales', value: 'sales', formatNumber: true }

async function renderLine(page, axes, rows) {
  await page.setContent('<div id="chart" style="width:640px;height:360px"></div>')
  await page.addScriptTag({ content: chartScript })
  return page.evaluate(
    async ({ axes, rows }) => {
      const line = new window.SQLBotCharts.Line('chart')
      line.init(axes, rows, [])
      await line.chart.render()
      const doc = line.chart.getContext().canvas.document
      const nodes = (name) => doc.getElementsByClassName(name)
      const labels = nodes('legend-category-item-label')
      const center = labels[0]?.getBounds().center
      const january = nodes('axis-label-item').find((node) => node.style.text === 'Jan')
      return {
        titles: nodes('axis-title').map((node) => node.style.text),
        legend: labels.map((node) => node.style.text),
        lineCount: nodes('element').filter((node) => node.__data__?.seriesIndex).length,
        colors: [...new Set(nodes('element').map((node) => node.style.stroke))],
        continuous: nodes('legend-continuous').length,
        firstItem: center && { x: center[0], y: center[1] },
        // G2 only shows the tooltip inside the range spanned by the line.
        january: january && { x: january.getBounds().center[0] + 8, y: 180 },
      }
    },
    { axes, rows }
  )
}

test('numeric years have separate legend items and filter the shared tooltip', async ({ page }) => {
  const result = await renderLine(
    page,
    [month, sales, { type: 'series', name: 'Year', value: 'year' }],
    [
      { month: 'Jan', year: 2022, sales: 1250 },
      { month: 'Feb', year: 2022, sales: 1700 },
      { month: 'Jan', year: 2023, sales: 2400 },
      { month: 'Feb', year: 2023, sales: 1900 },
    ]
  )
  expect(result.continuous).toBe(0)
  expect(result.legend).toEqual(['2022', '2023'])
  expect(result.colors).toHaveLength(2)
  expect(result.titles.sort()).toEqual(['Month', 'Sales'])
  const chart = page.locator('#chart')
  await chart.hover({ position: result.january })
  for (const item of ['Jan', '2022', '1,250', '2023', '2,400']) {
    await expect(chart.getByText(item, { exact: true })).toBeVisible()
  }
  await chart.click({ position: result.firstItem })
  await chart.hover({ position: result.january })
  await expect(chart.getByText('2,400', { exact: true })).toBeVisible()
  await expect(chart.getByText('1,250', { exact: true })).toHaveCount(0)
  await chart.click({ position: result.firstItem })
  await chart.hover({ position: result.january })
  await expect(chart.getByText('1,250', { exact: true })).toBeVisible()
})

test('string series keep their category labels with a numeric x axis', async ({ page }) => {
  const result = await renderLine(
    page,
    [
      { type: 'x', name: 'Day', value: 'day' },
      sales,
      { type: 'series', name: 'Month', value: 'month' },
    ],
    [
      { day: 1, month: '10', sales: 4810 },
      { day: 2, month: '10', sales: 4860 },
      { day: 1, month: '11', sales: 4720 },
      { day: 2, month: '11', sales: 4800 },
    ]
  )
  expect(result.legend).toEqual(['10', '11'])
  expect(result.titles.sort()).toEqual(['Day', 'Sales'])
})

test('folded lines show the metric group title and individual units', async ({ page }) => {
  const result = await renderLine(
    page,
    [
      month,
      { ...sales, 'multi-quota': true },
      { type: 'y', name: 'Margin', value: 'rate', 'multi-quota': true },
      { type: 'other-info', value: 'Financial metrics' },
    ],
    [
      { month: 'Jan', sales: 1250, rate: '12.5%' },
      { month: 'Feb', sales: 2000, rate: '20%' },
    ]
  )
  expect(result.legend).toEqual(['Sales', 'Margin'])
  expect(result.titles.sort()).toEqual(['Financial metrics', 'Month'])
  const chart = page.locator('#chart')
  await chart.hover({ position: result.january })
  await expect(chart.getByText('1,250', { exact: true })).toBeVisible()
  await expect(chart.getByText('12.5%', { exact: true })).toBeVisible()
})

test('a single line uses field names if labels are absent', async ({ page }) => {
  const result = await renderLine(
    page,
    [
      { type: 'x', value: 'month' },
      { ...sales, name: ' ' },
    ],
    [
      { month: 'Jan', sales: 1250 },
      { month: 'Feb', sales: 2400 },
    ]
  )
  expect(result.titles.sort()).toEqual(['month', 'sales'])
  expect(result.legend).toEqual([])
  expect(result.continuous).toBe(0)
})

for (const [firstKey, firstName, secondKey, secondName] of [
  ['sales', 'Revenue', 'profit', 'Revenue '],
  ['actual', 'sales', 'sales', ' '],
]) {
  test(`folded lines for ${firstKey} and ${secondKey} survive label normalization`, async ({
    page,
  }) => {
    const result = await renderLine(
      page,
      [
        month,
        { type: 'y', value: firstKey, name: firstName, 'multi-quota': true },
        { type: 'y', value: secondKey, name: secondName, 'multi-quota': true },
      ],
      [
        { month: 'Jan', [firstKey]: 40, [secondKey]: '12.5%' },
        { month: 'Feb', [firstKey]: 35, [secondKey]: '15%' },
        { month: 'Mar', [firstKey]: 45, [secondKey]: '20%' },
      ]
    )
    expect(result.lineCount).toBe(2)
    expect(result.colors).toHaveLength(2)
    expect(new Set(result.legend.map((label) => label.trim())).size).toBe(2)
    const chart = page.locator('#chart')
    await chart.hover({ position: result.january })
    for (const item of [...result.legend, '40', '12.5%']) {
      await expect(chart.getByText(item, { exact: true })).toBeVisible()
    }
  })
}
