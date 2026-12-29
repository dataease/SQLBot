import { createApp, h } from 'vue'
import { createI18n } from 'vue-i18n'
import ElementPlus from 'element-plus-secondary'
import 'element-plus-secondary/dist/index.css'
import TableRelationship from 'table-relationship'
import zh from '@/i18n/zh-CN.json'
import en from '@/i18n/en.json'

const makeNode = (id, x, y, fields) => ({
  id,
  shape: 'er-rect',
  position: { x, y },
  size: { width: 180, height: 51 },
  attrs: {
    label: {
      text: id,
      textAnchor: 'left',
      refX: 34,
      refY: 28,
      textWrap: { width: 120, height: 24, ellipsis: true },
    },
  },
  ports: fields.map((field, index) => ({
    id: `${id}-${index}`,
    group: 'list',
    attrs: {
      portNameLabel: { text: field },
    },
  })),
})
const node = makeNode('orders', 120, 120, [
  'customer_id',
  'discount',
  'id',
  'order_no',
  'status',
])
window.relationCells = [node]

createApp({
  render: () =>
    h('div', { id: 'host' }, [
      h(TableRelationship, {
        id: 1,
        dragging: false,
      }),
    ]),
})
  .use(ElementPlus)
  .use(createI18n({ legacy: false, locale: 'zh-CN', messages: { 'zh-CN': zh, en } }))
  .mount('#app')
