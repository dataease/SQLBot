const { formatNumber, getAxesWithFilter, prepareChartData } = require('./utils')

function axisName(field) {
  return String(field.name ?? '').trim() || field.value
}

// Folded rows use the display name as their series key. Reserve existing labels
// before disambiguating names that collide after trimming or field fallback.
function lineMetrics(fields) {
  const labels = fields.map(axisName)
  const reserved = new Set(labels)
  return fields.map((field, index) => {
    const label = labels[index]
    let name = label
    if (labels.indexOf(label) !== index) {
      for (let suffix = 2; reserved.has(name); suffix++) {
        name = `${label} (${suffix})`
      }
      reserved.add(name)
    }
    return { ...field, name }
  })
}

function getLineOptions(baseOptions, axis, data) {
  const axes = getAxesWithFilter(axis)

  if (axes.x.length === 0 || axes?.y?.length === 0) {
    return
  }

  const x = axes.x
  axes.y = lineMetrics(axes.y)
  const yTitle = axes.multiQuota
    ? String(axes.multiQuotaName ?? '').trim() || axes.y.map((field) => field.name).join(' / ')
    : axes.y[0].name
  const { y, series, data: chartData, formatValue } = prepareChartData(axes, data)

  const options = {
    ...baseOptions,
    type: 'view',
    data: chartData,
    encode: {
      x: x[0].value,
      y: y[0].value,
      color: series.length > 0 ? series[0].value : undefined,
    },
    axis: {
      x: {
        title: axisName(x[0]),
        labelFontSize: 12,
        labelAutoHide: {
          type: 'hide',
          keepHeader: true,
          keepTail: true,
        },
        labelAutoRotate: false,
        labelAutoWrap: true,
        labelAutoEllipsis: true,
      },
      y: {
        title: yTitle,
        labelFormatter: (value) => {
          return String(formatNumber(value))
        },
      },
    },
    scale: {
      color: series.length > 0 ? { type: 'ordinal' } : undefined,
      x: {
        nice: true,
      },
      y: {
        nice: true,
        type: 'linear',
      },
    },
    children: [
      {
        type: 'line',
        encode: {
          shape: 'smooth',
        },
        labels: [
          {
            text: (data) => {
              const value = data[y[0].value]
              if (value === undefined || value === null) {
                return ''
              }
              return formatValue(data)
            },
            style: {
              dx: -10,
              dy: -12,
            },
            transform: [
              { type: 'contrastReverse' },
              { type: 'exceedAdjust' },
              { type: 'overlapHide' },
            ],
          },
        ],
        tooltip: (data) => {
          if (series.length > 0) {
            return {
              name: data[series[0].value],
              value: formatValue(data),
            }
          } else {
            return { name: y[0].name, value: formatValue(data) }
          }
        },
      },
      {
        type: 'point',
        style: {
          fill: 'white',
        },
        encode: {
          size: 1.5,
        },
        tooltip: false,
      },
    ],
  }

  return options
}

module.exports = { getLineOptions }
