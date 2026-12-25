import { BaseG2Chart } from '@/views/chat/component/BaseG2Chart.ts'
import type { ChartAxis, ChartData } from '@/views/chat/component/BaseChart.ts'
import type { G2Spec } from '@antv/g2'
import {
  formatNumber,
  getAxesWithFilter,
  prepareChartData,
} from '@/views/chat/component/charts/utils.ts'
import { some } from 'lodash-es'

function axisName(field: ChartAxis) {
  return String(field.name ?? '').trim() || field.value
}

// Folded rows use the display name as their series key. Reserve existing labels
// before disambiguating names that collide after trimming or field fallback.
function lineMetrics(fields: ChartAxis[]) {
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

export class Line extends BaseG2Chart {
  constructor(id: string) {
    super(id, 'line')
  }

  init(axis: Array<ChartAxis>, data: Array<ChartData>, formatNumberFields: Array<string>) {
    super.init(axis, data, formatNumberFields)

    const axes = getAxesWithFilter(this.axis)

    if (axes.x.length == 0 || axes.y.length == 0) {
      console.debug({ instance: this })
      return
    }

    const x = axes.x
    axes.y = lineMetrics(axes.y)
    const yTitle = axes.multiQuota
      ? String(axes.multiQuotaName ?? '').trim() || axes.y.map((field) => field.name).join(' / ')
      : axes.y[0].name
    const { y, series, data: chartData, formatValue } = prepareChartData(axes, data)

    console.debug({
      'render-info': { x: x, y: y, series: series, data: chartData },
      instance: this,
    })

    const options: G2Spec = {
      ...this.chart.options(),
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
          labelFormatter: (value: any) => {
            const formatted = some(axes.y, 'formatNumber') ? formatNumber(value) : value
            return String(formatted)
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
          labels: this.showLabel
            ? [
                {
                  text: (data: any) => {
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
              ]
            : [],
          tooltip: (data: any) => {
            if (series.length > 0) {
              const s = series[0].formatNumber
                ? formatNumber(data[series[0].value])
                : data[series[0].value]
              return {
                name: s,
                value: formatValue(data),
              }
            } else {
              return {
                name: y[0].name,
                value: formatValue(data),
              }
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
    } as G2Spec

    this.chart.options(options)
  }
}
