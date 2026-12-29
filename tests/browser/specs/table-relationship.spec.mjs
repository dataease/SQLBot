import { test, expect } from '@playwright/test'

const measure = page =>
  page.evaluate(() => {
    const container = document.getElementById('container').getBoundingClientRect()
    const node = document.querySelector('.x6-node').getBoundingClientRect()
    const port = document.querySelector('.x6-port-body').getBoundingClientRect()
    return {
      container: { top: container.top, bottom: container.bottom, left: container.left, right: container.right },
      node: { top: node.top, bottom: node.bottom, left: node.left, right: node.right, width: node.width, height: node.height },
      portBottom: port.bottom,
    }
  })

test('reopening with a single node keeps the node and all fields inside the canvas', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('.x6-node')).toHaveCount(1)
  await expect(page.locator('.x6-port-body')).toHaveCount(5)

  const { container, node, portBottom } = await measure(page)
  expect(node.width).toBeLessThanOrEqual(180.5)
  expect(node.top).toBeGreaterThanOrEqual(container.top - 0.5)
  expect(node.left).toBeGreaterThanOrEqual(container.left - 0.5)
  expect(node.right).toBeLessThanOrEqual(container.right + 0.5)
  expect(node.bottom).toBeLessThanOrEqual(container.bottom + 0.5)
  expect(portBottom).toBeLessThanOrEqual(container.bottom + 0.5)
})
