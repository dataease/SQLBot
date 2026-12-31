import { BaseChart, type ChartAxis, type ChartData } from '@/views/chat/component/BaseChart.ts'
import {
  copyToClipboard,
  type S2DataConfig,
  S2Event,
  type S2MountContainer,
  type S2Options,
  type SortMethod,
  TableSheet,
  type SortFuncParam,
} from '@antv/s2'
import { debounce, filter, includes } from 'lodash-es'
import { i18n } from '@/i18n'
import { formatNumber } from '@/views/chat/component/charts/utils.ts'
import '@antv/s2/dist/s2.min.css'

const { t } = i18n.global

// 大数可能以字符串返回。仅为排序提取符号、数量级和有效数字，保留原始单元格。
// 例如 002.50 和 25e-1 的小数点都在首位有效数字之后，有效数字都是 25。
function sortKey(value: unknown) {
  if (value == null) return null
  const text = String(value)
  const match = /^([+-]?)(\d+(?:\.\d*)?|\.\d+)(?:e([+-]?\d+))?$/i.exec(text.trim())
  if (!match) return text

  const [, sign, coefficient, exponent = '0'] = match
  const [integer, fraction = ''] = coefficient.split('.')
  const digits = (integer + fraction).replace(/^0+/, '')
  let end = digits.length
  while (end > 0 && digits[end - 1] === '0') end--
  return {
    sign: digits === '' ? 0 : sign === '-' ? -1 : 1,
    magnitude: BigInt(digits.length - fraction.length) + BigInt(exponent),
    digits: digits.slice(0, end),
  }
}

type SortKey = ReturnType<typeof sortKey>

function compareKeys(a: SortKey, b: SortKey) {
  if (a === null) return b === null ? 0 : -1
  if (b === null) return 1
  if (typeof a === 'string') return typeof b === 'string' ? a.localeCompare(b) : 1
  if (typeof b === 'string') return -1

  // 负数 < 正数
  if (a.sign !== b.sign) return a.sign - b.sign
  if (a.sign === 0) return 0

  let order = 0
  if (a.magnitude !== b.magnitude) {
    order = a.magnitude < b.magnitude ? -1 : 1
  } else if (a.digits !== b.digits) {
    order = a.digits < b.digits ? -1 : 1
  }
  // 都是正数
  if (a.sign > 0) return order
  // 都是负数：绝对值大的实际值小，比较结果取反
  return -order
}

const createSmartSortFunc = (sortMethod: string) => {
  const direction = sortMethod === 'asc' ? 1 : -1
  return ({ data = [], sortFieldId }: SortFuncParam) =>
    data
      .map((row) => ({
        row,
        key: sortKey(typeof row === 'string' ? row : row[sortFieldId]),
      }))
      .sort((a, b) => direction * compareKeys(a.key, b.key))
      .map(({ row }) => row)
}

export class Table extends BaseChart {
  table?: TableSheet = undefined

  container: S2MountContainer | null = null

  debounceRender: any

  resizeObserver: ResizeObserver

  constructor(id: string) {
    super(id, 'table')
    this.container = document.getElementById(id)

    this.debounceRender = debounce(async (width?: number, height?: number) => {
      if (this.table) {
        this.table.changeSheetSize(width, height)
        await this.table.render(false)
      }
    }, 200)

    this.resizeObserver = new ResizeObserver(([entry] = []) => {
      const [size] = entry.borderBoxSize || []
      this.debounceRender(size.inlineSize, size.blockSize)
    })

    if (this.container?.parentElement) {
      this.resizeObserver.observe(this.container.parentElement)
    }
  }

  init(axis: Array<ChartAxis>, data: Array<ChartData>, formatNumberFields: Array<string>) {
    super.init(
      filter(axis, (a) => !a.hidden), //隐藏多指标的other-info列
      data,
      formatNumberFields
    )

    const s2DataConfig: S2DataConfig = {
      sortParams:
        this.axis?.map((a) => {
          return {
            sortFieldId: a.value,
          }
        }) ?? [],
      fields: {
        columns: this.axis?.map((a) => a.value) ?? [],
      },
      meta:
        this.axis?.map((a) => {
          return {
            field: a.value,
            name: a.name,
            formatter: (value: any) => {
              const formatted = a.formatNumber ? formatNumber(value) : value
              return String(formatted)
            },
          }
        }) ?? [],
      data: this.data,
    }

    const sortState: Record<string, string> = {}

    const handleSortClick = (params: any) => {
      const { meta } = params
      const s2 = meta.spreadsheet
      if (s2 && meta.isLeaf) {
        const fieldId = meta.field
        const currentMethod = sortState[fieldId] || 'none'
        const sortOrder = ['none', 'desc', 'asc']
        const nextMethod = sortOrder[(sortOrder.indexOf(currentMethod) + 1) % sortOrder.length]
        sortState[fieldId] = nextMethod
        s2.emit(S2Event.RANGE_SORT, [
          {
            sortFieldId: fieldId,
            sortMethod: nextMethod as SortMethod,
            // S2 合并同一列的新旧配置，取消排序时必须显式清除之前的比较函数。
            sortFunc: nextMethod === 'none' ? undefined : createSmartSortFunc(nextMethod),
          },
        ])
        s2.render()
      }
    }

    const s2Options: S2Options = {
      width: 600,
      height: 360,
      showDefaultHeaderActionIcon: false,
      headerActionIcons: [
        {
          icons: ['GlobalDesc'],
          belongsCell: 'colCell',
          displayCondition: (node: any) => node.isLeaf && sortState[node.field] === 'desc',
          onClick: handleSortClick,
        },
        {
          icons: ['GlobalAsc'],
          belongsCell: 'colCell',
          displayCondition: (node: any) => node.isLeaf && sortState[node.field] === 'asc',
          onClick: handleSortClick,
        },
        {
          icons: ['SortDown'],
          belongsCell: 'colCell',
          displayCondition: (node: any) =>
            node.isLeaf && (!sortState[node.field] || sortState[node.field] === 'none'),
          onClick: handleSortClick,
        },
      ],
      tooltip: {
        operation: {
          sort: true,
        },
        dataCell: {
          enable: true,
          content: (cell) => {
            const meta = cell.getMeta()
            const container = document.createElement('div')
            container.style.padding = '8px 0'
            container.style.minWidth = '100px'
            container.style.maxWidth = '400px'
            container.style.display = 'flex'
            container.style.alignItems = 'center'
            container.style.padding = '8px 16px'
            container.style.cursor = 'pointer'
            container.style.color = '#606266'
            container.style.fontSize = '14px'
            container.style.whiteSpace = 'pre-wrap'

            const formattedValue = includes(this.formatNumberFields, meta.valueField)
              ? formatNumber(meta.fieldValue)
              : meta.fieldValue
            const text = document.createTextNode(String(formattedValue))
            container.appendChild(text)

            return container
          },
        },
      },
      // 如果有省略号, 复制到的是完整文本
      interaction: {
        copy: {
          enable: true,
          withFormat: false,
          withHeader: false,
        },
        brushSelection: {
          dataCell: true,
          rowCell: true,
          colCell: true,
        },
      },
      placeholder: {
        cell: '-',
        empty: {
          icon: 'Empty',
          description: 'No Data',
        },
      },
    }

    if (this.container) {
      this.table = new TableSheet(this.container, s2DataConfig, s2Options)
      // right click
      this.table.on(S2Event.GLOBAL_COPIED, (data) => {
        ElMessage.success(t('qa.copied'))
        console.debug('copied: ', data)
      })
      this.table.getCanvasElement().addEventListener('contextmenu', (event) => {
        event.preventDefault()
      })
      this.table.on(S2Event.GLOBAL_CONTEXT_MENU, (event) => copyData(event, this.table))
      // this.table.on(S2Event.RANGE_SORT, (sortParams) => {
      //   console.log('sortParams:', sortParams)
      // })
    }
  }

  render() {
    this.table?.render()
  }

  destroy() {
    this.table?.destroy()
    this.resizeObserver?.disconnect()
  }
}

function copyData(event: any, s2?: TableSheet) {
  event.preventDefault()
  if (!s2) {
    return
  }
  const cells = s2.interaction.getCells()

  if (cells.length == 0) {
    return
  } else if (cells.length == 1) {
    const c = cells[0]
    const cellMeta = s2.facet.getCellMeta(c.rowIndex, c.colIndex)
    if (cellMeta) {
      let value = cellMeta.fieldValue
      if (value === null || value === undefined) {
        value = '-'
      }
      value = value + ''
      copyToClipboard(value).finally(() => {
        ElMessage.success(t('qa.copied'))
        console.debug('copied:', cellMeta.fieldValue)
      })
    }
    return
  } else {
    let currentRowIndex = -1
    let currentRowData: Array<string> = []
    const rowData: Array<string> = []
    for (let i = 0; i < cells.length; i++) {
      const c = cells[i]
      const cellMeta = s2.facet.getCellMeta(c.rowIndex, c.colIndex)
      if (!cellMeta) {
        continue
      }
      if (currentRowIndex == -1) {
        currentRowIndex = c.rowIndex
      }
      if (c.rowIndex !== currentRowIndex) {
        rowData.push(currentRowData.join('\t'))
        currentRowData = []
        currentRowIndex = c.rowIndex
      }
      let value = cellMeta.fieldValue
      if (value === null || value === undefined) {
        value = '-'
      }
      value = value + ''
      currentRowData.push(value)
    }
    rowData.push(currentRowData.join('\t'))
    const finalValue = rowData.join('\n')
    copyToClipboard(finalValue).finally(() => {
      ElMessage.success(t('qa.copied'))
      console.debug('copied:\n', finalValue)
    })
  }
}
