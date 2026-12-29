import { test, expect } from '@playwright/test'

test.skip(!process.env.PLAYWRIGHT_BASE_URL, 'An explicitly started frontend is required')
test.setTimeout(60_000)

const failure = '提问失败，请稍后重试。'
const workspaceChanged = '工作空间已切换，当前对话无法继续。请刷新页面后重试。'
const serverError = { status: 500, json: 'Internal server detail' }
const stream = (...events) => ({
  contentType: 'text/event-stream',
  body: events.map(event => `data:${JSON.stringify(event)}\n\n`).join(''),
})

async function openChat(page, { nextOid = '1', reply = serverError } = {}) {
  const chat = { id: 42, brief: '销售记录', create_time: '2026-01-01 12:00:00' }
  const record = { id: 12541, chat_id: chat.id, question: '去年的销售额', create_time: chat.create_time, finish: true }
  const state = { questions: [], checks: 0, reply }
  await page.addInitScript(() => {
    for (const [key, value] of Object.entries({ 'user.token': 'offline-ui-test', 'user.language': 'zh-CN' })) {
      localStorage.setItem(`sqlbot_v1_${key}`, JSON.stringify({ c: Date.now(), e: Date.now() + 3600000, v: JSON.stringify(value) }))
    }
  })
  await page.route('**/*', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.endsWith('/xpack_static/license-generator.umd.js')) {
      return route.fulfill({
        contentType: 'application/javascript',
        body: 'window.LicenseGenerator={init:async()=>{},generateRouters:()=>{},getLicense:()=>({status:"invalid"})}',
      })
    }
    const json = data => route.fulfill({ json: { code: 0, data, msg: null } })
    const oid = state.questions.length ? nextOid : '1'
    if (path.endsWith('/user/info') && request.method() === 'GET') {
      if (state.questions.length) state.checks++
      return json({ id: '7', oid, account: 'tester', name: '用户', language: 'zh-CN', weight: 0, origin: 0, exp: 9999999999, time: 1 })
    }
    if (path.endsWith('/user/ws')) return json([{ id: '1', name: '空间一' }, { id: '2', name: '空间二' }])
    if (path.endsWith('/chat/list')) return json(oid === '1' ? [chat] : [{ id: 43, brief: '新空间记录' }])
    if (path.endsWith('/chat/42')) return json({ ...chat, records: [record] })
    if (path.endsWith('/chat/question') && request.method() === 'POST') {
      state.questions.push(request.postDataJSON())
      return route.fulfill(state.reply)
    }
    if (['xhr', 'fetch'].includes(request.resourceType())) return json([])
    return route.continue()
  })

  await page.goto('/#/chat/index')
  await page.getByText(chat.brief, { exact: true }).click({ timeout: 30_000 })
  await expect(page.getByText(record.question, { exact: true })).toBeVisible()
  return state
}

async function ask(page, question) {
  const input = page.locator('.chat-footer textarea')
  await input.fill(question)
  await input.press('Enter')
}

async function expectReady(page) {
  await expect(page.getByText('思考中', { exact: true })).toHaveCount(0)
  await expect(page.locator('.chat-footer textarea')).toBeEditable()
  await expect(page.locator('.chat-footer button.input-icon')).toBeEnabled()
}

test('HTTP 500 in the same workspace shows a safe error and allows a successful retry', async ({ page }) => {
  const state = await openChat(page)
  await ask(page, '今年的销售额')
  await expect(page.getByText(failure, { exact: true })).toBeVisible()
  await expect.poll(() => state.checks).toBe(1)
  await expectReady(page)
  await expect(page.locator('.ed-message-box')).toHaveCount(0)
  await expect(page.getByText(serverError.json)).toHaveCount(0)

  state.reply = stream({ type: 'id', id: 12542 }, { type: 'question', question: '重试成功' }, { type: 'finish' })
  await page.locator('.chat-record-list button.tool-btn').last().click()
  await expect(page.getByText('重试成功', { exact: true })).toBeVisible()
  await expectReady(page)
  expect(state.checks).toBe(1)
  expect(state.questions).toEqual([{ chat_id: 42, question: '今年的销售额' }, { chat_id: 42, question: '今年的销售额' }])
})

test('a workspace switch during regeneration allows canceling without reloading', async ({ page }) => {
  const state = await openChat(page, { nextOid: '2' })
  await page.locator('.chat-record-list button.tool-btn').click()
  const dialog = page.locator('.ed-message-box')
  await expect(dialog).toContainText(workspaceChanged)
  expect(state.checks).toBe(1)
  expect(state.questions).toEqual([{ chat_id: 42, question: '/regenerate 12541' }])
  await dialog.getByRole('button', { name: '取消' }).click()
  await expect(dialog).toBeHidden()
  await expect(page.getByText('去年的销售额', { exact: true })).toBeVisible()
  await expectReady(page)
})

test('a workspace switch during a question reloads into the new workspace only on confirmation', async ({ page }) => {
  const state = await openChat(page, { nextOid: '2' })
  await ask(page, '今年的销售额')
  const dialog = page.locator('.ed-message-box')
  await expect(dialog).toContainText(workspaceChanged)
  expect(state.checks).toBe(1)
  const reload = page.waitForRequest(request => request.isNavigationRequest() && request.frame() === page.mainFrame())
  await dialog.getByRole('button', { name: '刷新页面' }).click()
  await reload
  await expect(page.getByText('新空间记录', { exact: true })).toBeVisible({ timeout: 30_000 })
  expect(state.questions).toEqual([{ chat_id: 42, question: '今年的销售额' }])
})

test('a stream ending before its terminal event restores the question input', async ({ page }) => {
  await openChat(page, { reply: stream({ type: 'id', id: 12542 }) })
  await ask(page, '今年的销售额')
  await expect(page.getByText(failure, { exact: true })).toBeVisible()
  await expectReady(page)
})

test('a streamed business error ends thinking and keeps the message in the conversation', async ({ page }) => {
  const state = await openChat(page, { reply: stream({ code: 503, msg: '服务暂不可用' }) })
  await ask(page, '今年的销售额')
  await expect(page.locator('.chat-record-list').getByText('服务暂不可用', { exact: true })).toBeVisible()
  await expectReady(page)
  expect(state.checks).toBe(0)
})
