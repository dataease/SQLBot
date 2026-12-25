const assert = require('node:assert/strict')
const { test } = require('node:test')
const { getLineOptions } = require('../charts/line.js')

const month = { type: 'x', name: 'Month', value: 'month' }
const sales = { type: 'y', name: 'Sales', value: 'sales' }

test('numeric years are distinct line series, while sales stay numeric', () => {
  const year = { type: 'series', name: 'Year', value: 'year' }
  const rows = [
    { month: 'Jan', year: 2022, sales: 1250 },
    { month: 'Jan', year: 2023, sales: 2400 },
  ]
  const chart = getLineOptions({}, [month, sales, year], rows)
  assert.equal(chart.scale.color?.type, 'ordinal')
  assert.equal(chart.scale.y.type, 'linear')
  assert.equal(chart.encode.color, 'year')
  assert.equal(chart.axis.x.title, 'Month')
  assert.equal(chart.axis.y.title, 'Sales')
  assert.deepEqual(
    chart.data.map((row) => row.year),
    [2022, 2023]
  )
  assert.deepEqual(chart.children[0].tooltip(chart.data[0]), { name: 2022, value: '1,250' })
})

test('single lines fall back to field names without adding a color scale', () => {
  const chart = getLineOptions(
    {},
    [
      { type: 'x', value: 'month' },
      { ...sales, name: ' ' },
    ],
    [{ month: 'Jan', sales: 0 }]
  )
  assert.equal(chart.axis.x.title, 'month')
  assert.equal(chart.axis.y.title, 'sales')
  assert.equal(chart.scale.color, undefined)
  assert.deepEqual(chart.children[0].tooltip(chart.data[0]), { name: 'sales', value: '0' })
})

test('folded lines use the metric group or field labels for the y title', () => {
  const axes = [
    month,
    { ...sales, 'multi-quota': true },
    { type: 'y', value: 'rate', 'multi-quota': true },
  ]
  const rows = [{ month: 'Jan', sales: 200, rate: '12.5%' }]
  const group = { type: 'other-info', value: 'Financial metrics' }
  const chart = getLineOptions({}, [...axes, group], rows)
  assert.equal(chart.axis.y.title, 'Financial metrics')
  assert.equal(getLineOptions({}, axes, rows).axis.y.title, 'Sales / rate')
  assert.deepEqual(chart.data.map(chart.children[0].tooltip), [
    { name: 'Sales', value: '200' },
    { name: 'rate', value: '12.5%' },
  ])
})

for (const [firstKey, firstName, secondKey, secondName] of [
  ['sales', 'Revenue', 'profit', 'Revenue '],
  ['actual', 'sales', 'sales', ' '],
]) {
  test(`folding keeps ${firstKey} and ${secondKey} separate after label normalization`, () => {
    const axes = [
      month,
      { type: 'y', value: firstKey, name: firstName, 'multi-quota': true },
      { type: 'y', value: secondKey, name: secondName, 'multi-quota': true },
    ]
    const rows = [
      { month: 'Jan', [firstKey]: 40, [secondKey]: '12.5%' },
      { month: 'Feb', [firstKey]: 35, [secondKey]: '15%' },
    ]
    const chart = getLineOptions({}, axes, rows)
    const labels = [...new Set(chart.data.map((row) => row[chart.encode.color]))]
    assert.equal(labels.length, 2)
    assert.equal(chart.axis.y.title, labels.join(' / '))
    assert.deepEqual(chart.data.map(chart.children[0].tooltip), [
      { name: labels[0], value: '40' },
      { name: labels[1], value: '12.5%' },
      { name: labels[0], value: '35' },
      { name: labels[1], value: '15%' },
    ])
  })
}

test('line labels reserve an existing numbered alias before disambiguation', () => {
  const metrics = ['Amount', 'Amount ', 'Amount (2)'].map((name, index) => ({
    type: 'y',
    name,
    value: 'metric' + index,
    'multi-quota': true,
  }))
  const chart = getLineOptions(
    {},
    [month, ...metrics],
    [{ month: 'Jan', metric0: 1, metric1: 2, metric2: 3 }]
  )
  assert.deepEqual(
    chart.data.map((row) => row[chart.encode.color]),
    ['Amount', 'Amount (3)', 'Amount (2)']
  )
  assert.equal(metrics[1].name, 'Amount ')
})
