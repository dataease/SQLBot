// Real product routes/components with controlled API and xpack identity adapters.
// Backend persistence/authorization/provider calls are tested separately in Python.
import { test, expect } from '@playwright/test'

test.skip(!process.env.PLAYWRIGHT_BASE_URL, 'An explicitly started frontend is required')
test.setTimeout(60_000)

async function setup(page, { language = 'en', id = '1', oid = '1', weight = 1 } = {}) {
  const state = {
    settings: { enable_custom_model: false, custom_model: null },
    mapped: ['1'],
    mutations: [],
    deleted: false,
  }
  const models = [
    { id: '10', name: 'System model', base_model: 'system', supplier: 15, model_type: 0, default_model: true, ws_mapping_count: 0 },
    { id: '20', name: 'Workspace model', base_model: 'workspace', supplier: 15, model_type: 0, default_model: false, ws_mapping_count: 1 },
    { id: '30', name: 'Replacement model', base_model: 'replacement', supplier: 15, model_type: 0, default_model: false, ws_mapping_count: 1 },
  ]
  await page.addInitScript(language => {
    for (const [key, value] of Object.entries({ 'user.token': 'offline-ui-test', 'user.language': language })) {
      localStorage.setItem(`sqlbot_v1_${key}`, JSON.stringify({ c: Date.now(), e: Date.now() + 3600000, v: JSON.stringify(value) }))
    }
  }, language)
  await page.route('**/*', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path.includes('/xpack_static/license-generator.umd.js')) {
      return route.fulfill({ contentType: 'application/javascript', body: 'window.LicenseGenerator={init:async()=>{},generateRouters:()=>{},getLicense:()=>({status:"invalid"})};' })
    }
    const json = data => route.fulfill({ contentType: 'application/json', body: JSON.stringify({ code: 0, data, msg: null }) })
    if (path.endsWith('/user/info')) return json({ id, oid, name: 'Test user', account: id === '1' ? 'admin' : 'member', language, weight, origin: 0, exp: 9999999999, time: 1 })
    if (path.endsWith(`/system/workspace/${oid}/model`)) {
      if (request.method() === 'PUT') {
        state.settings = request.postDataJSON()
        state.mutations.push(state.settings)
        return json({})
      }
      return json({ ...state.settings, models: models.slice(1), model_valid: ['20', '30'].includes(state.settings.custom_model) })
    }
    if (path.endsWith('/system/workspace')) return json([{ id: 1, name: 'Workspace A' }, { id: 2, name: 'Workspace B' }])
    if (path.includes('/system/workspace/uws/pager/')) return json({ items: [], total: 0 })
    if (path.endsWith('/system/aimodel/20/workspace_impact')) {
      return json([{ workspace_id: '1', workspace_name: 'Workspace A', uses_default: true, assistants: ['Existing assistant'], models: [models[2]] }])
    }
    if (path.endsWith('/system/aimodel/20/ws_mapping')) {
      if (request.method() !== 'GET') {
        state.mutations.push(request.postDataJSON())
        state.mapped = []
      }
      return json(state.mapped)
    }
    if (path.endsWith('/system/aimodel/20') && request.method() === 'DELETE') {
      state.mutations.push(request.postDataJSON())
      state.deleted = true
      return json(null)
    }
    if (path.endsWith('/system/aimodel')) return json(models.filter(item => !state.deleted || item.id !== '20'))
    // Unknown API calls stay offline; scripts/styles use the real Vite frontend.
    if (['xhr', 'fetch'].includes(request.resourceType())) return json([])
    return route.continue()
  })
  return state
}

test('workspace model dialog saves, cancels and reloads using the real management page', async ({ page }) => {
  const state = await setup(page)
  await page.goto('/#/system/workspace')
  await page.getByRole('button', { name: 'Model management', exact: true }).click()
  let dialog = page.getByRole('dialog', { name: 'Model management', exact: true })
  await expect(dialog.getByText('Workspace A', { exact: true })).toBeVisible()
  await dialog.getByText('Specify model', { exact: true }).click()
  await expect(dialog.getByText(/Leaving this empty disables/)).toBeVisible()
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(dialog).not.toBeVisible()
  expect(state.settings).toEqual({ enable_custom_model: true, custom_model: null })
  await page.reload()
  await page.getByRole('button', { name: 'Model management', exact: true }).click()
  dialog = page.getByRole('dialog', { name: 'Model management', exact: true })
  await expect(dialog.getByRole('radio', { name: 'Specify model', exact: true })).toBeChecked()
  await dialog.getByRole('combobox').click()
  await page.getByRole('option', { name: 'Workspace model', exact: true }).click()
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(state.mutations).toHaveLength(1)
  await page.getByRole('button', { name: 'Model management', exact: true }).click()
  await dialog.getByRole('combobox').click()
  await page.getByRole('option', { name: 'Replacement model', exact: true }).click()
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
  await expect.poll(() => state.settings.custom_model).toBe('30')
})

test('unavailable default remains visible and requires a replacement or explicit clearing', async ({ page }) => {
  const state = await setup(page)
  state.settings = { enable_custom_model: true, custom_model: '999' }
  await page.goto('/#/system/workspace')
  await page.getByRole('button', { name: 'Model management', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Model management', exact: true })
  await expect(dialog.getByRole('button', { name: 'Save', exact: true })).toBeDisabled()
  await expect(dialog.getByText(/Model deleted or authorization revoked/).first()).toBeVisible()
  await dialog.getByRole('combobox').click()
  await page.getByRole('option', { name: 'Replacement model', exact: true }).click()
  await expect(dialog.getByRole('button', { name: 'Save', exact: true })).toBeEnabled()
})

test('revoking authorization prompts for impact and cancellation sends no mutation', async ({ page }) => {
  const state = await setup(page)
  await page.goto('/#/system/model')
  const card = page.locator('.card').filter({ has: page.getByText('Workspace model', { exact: true }) })
  await card.locator('.type-value .hover-icon_with_bg').click()
  const drawer = page.getByRole('dialog', { name: 'Authorized Space List' })
  await expect(drawer.getByText('Workspace A', { exact: true })).toBeVisible()
  await drawer.locator('.action-btn').click()
  await page.locator('.ed-message-box').getByRole('button', { name: 'Remove', exact: true }).click()
  const impact = page.getByRole('dialog', { name: 'Affected workspaces', exact: true })
  await expect(impact.getByText(/Existing assistant/)).toBeVisible()
  await expect(impact.getByRole('button', { name: 'Confirm', exact: true })).toBeDisabled()
  await impact.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(state.mutations).toEqual([])
  await drawer.locator('.action-btn').click()
  await page.locator('.ed-message-box').getByRole('button', { name: 'Remove', exact: true }).click()
  await impact.locator('.ed-select__wrapper').click()
  await page.getByRole('option', { name: 'Replacement model', exact: true }).click()
  await impact.getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect.poll(() => state.mutations.length).toBe(1)
  expect(state.mutations[0]).toEqual({ ws_ids: ['1'], resolutions: [{ workspace_id: '1', custom_model: '30' }] })
})

test('deleting a model requires explicit acknowledgement of the unavailable default', async ({ page }) => {
  const state = await setup(page)
  await page.goto('/#/system/model')
  const card = page.locator('.card').filter({ has: page.getByText('Workspace model', { exact: true }) })
  await card.locator('.more').click()
  await card.getByText('Delete', { exact: true }).click()
  await page.locator('.ed-message-box').getByRole('button', { name: 'Delete', exact: true }).click()
  const impact = page.getByRole('dialog', { name: 'Affected workspaces', exact: true })
  await expect(impact.getByRole('button', { name: 'Confirm', exact: true })).toBeDisabled()
  await impact.locator('.ed-select__wrapper').click()
  await page.getByRole('option', { name: 'Keep unavailable default and suspend default calls', exact: true }).click()
  await impact.getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect.poll(() => state.deleted).toBe(true)
  expect(state.mutations).toEqual([[{ workspace_id: '1', custom_model: null }]])
  await expect(card).toHaveCount(0)
})

test('bulk authorization removal also requires an explicit impact resolution', async ({ page }) => {
  const state = await setup(page)
  await page.goto('/#/system/model')
  const card = page.locator('.card').filter({ has: page.getByText('Workspace model', { exact: true }) })
  await card.locator('.type-value .hover-icon_with_bg').click()
  const drawer = page.getByRole('dialog', { name: 'Authorized Space List' })
  await drawer.getByRole('row', { name: 'Workspace A', exact: true }).locator('.ed-checkbox__inner').click()
  await drawer.getByRole('button', { name: 'Remove', exact: true }).click()
  await page.locator('.ed-message-box').getByRole('button', { name: 'Remove', exact: true }).click()
  const impact = page.getByRole('dialog', { name: 'Affected workspaces', exact: true })
  await impact.locator('.ed-select__wrapper').click()
  await page.getByRole('option', { name: 'Keep unavailable default and suspend default calls', exact: true }).click()
  await impact.getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect.poll(() => state.mutations.length).toBe(1)
  expect(state.mutations[0]).toEqual({ ws_ids: ['1'], resolutions: [{ workspace_id: '1', custom_model: null }] })
})

async function openFailedChat(page, { entry = '开启问数', id, oid, weight, empty, noDefault, settings, fail } = {}) {
  const state = await setup(page, { language: 'zh-CN', id, oid, weight })
  const queries = []
  if (settings) state.settings = settings
  const message = settings ? '当前工作空间模型不可用' : '尚未配置默认大语言模型'
  await page.route('**/system/aimodel/default', route =>
    route.fulfill({ status: 500, json: message }))
  await page.route(/\/system\/(aimodel|workspace\/\d+\/model)$/, route => {
    const kind = route.request().url().endsWith('aimodel') ? 'platform' : 'workspace'
    queries.push(kind)
    if (kind === fail) return route.fulfill({ status: 500, json: '查询失败' })
    if (empty && kind === 'platform') return route.fulfill({ json: { code: 0, data: [] } })
    if (noDefault && kind === 'platform') {
      const model = { id: '10', name: '未设为默认', supplier: 15, base_model: 'test', model_type: 0, default_model: false, ws_mapping_count: 0 }
      return route.fulfill({ json: { code: 0, data: [model] } })
    }
    return route.fallback()
  })
  await page.goto('/#/chat/index')
  await page.getByRole('button', { name: entry, exact: true }).click()
  await expect(page.getByText('问数失败', { exact: true })).toBeVisible()
  await expect(page.getByText(message, { exact: true })).toBeVisible()
  expect(queries).toEqual([])
  return queries
}

for (const entry of ['开启问数', '新建对话']) {
  test(`chat configuration: ${entry} continues to datasource selection when ready`, async ({ page }) => {
    await setup(page, { language: 'zh-CN' })
    const queries = []
    page.on('request', request => {
      if (/\/system\/(aimodel|workspace\/\d+\/model)$/.test(request.url())) queries.push(request.url())
    })
    await page.goto('/#/chat/index')
    await page.getByRole('button', { name: entry, exact: true }).click()
    await expect(page.getByRole('dialog').getByRole('banner').getByText('选择数据源', { exact: true })).toBeVisible()
    expect(queries).toEqual([])
  })

  test(`chat configuration: ${entry} opens model creation on an empty platform`, async ({ page }) => {
    const queries = await openFailedChat(page, { entry, empty: true })
    await page.getByRole('button', { name: '去配置' }).click()
    await expect(page).toHaveURL(/#\/system\/model$/)
    await expect(page.getByText('暂无模型')).toBeVisible()
    expect(queries).not.toContain('workspace')
  })

  test(`chat configuration: ${entry} keeps workspace settings for an unavailable override`, async ({ page }) => {
    const settings = { enable_custom_model: true, custom_model: entry === '开启问数' ? null : '999' }
    const queries = await openFailedChat(page, { entry, settings })
    await page.getByRole('button', { name: '去配置' }).click()
    await expect(page).toHaveURL(/#\/system\/workspace\?workspaceId=1$/)
    await expect(page.getByRole('button', { name: '模型管理' })).toBeVisible()
    expect(queries).toEqual(['platform', 'workspace'])
  })
}

for (const weight of [0, 1]) {
  test(`chat configuration: member weight ${weight} cannot query settings`, async ({ page }) => {
    const queries = await openFailedChat(page, { id: '2', weight })
    await expect(page.getByRole('button', { name: '去配置' })).toHaveCount(0)
    await page.getByRole('button', { name: '知道了' }).click()
    await expect(page.getByText('问数失败')).toBeHidden()
    await expect(page).toHaveURL(/#\/chat\/index$/)
    expect(queries).toEqual([])
  })
}

test('chat configuration: cancel skips management queries', async ({ page }) => {
  const queries = await openFailedChat(page)
  await page.getByRole('button', { name: '取消' }).click()
  await expect(page.getByText('问数失败')).toBeHidden()
  await expect(page).toHaveURL(/#\/chat\/index$/)
  expect(queries).toEqual([])
})

for (const fail of ['platform', 'workspace']) {
  test(`chat configuration: failed ${fail} lookup stays on chat`, async ({ page }) => {
    const queries = await openFailedChat(page, { fail })
    await page.getByRole('button', { name: '去配置' }).click()
    await expect(page.getByText('查询失败')).toBeVisible()
    await expect(page).toHaveURL(/#\/chat\/index$/)
    expect(queries).toEqual(fail === 'platform' ? ['platform'] : ['platform', 'workspace'])
  })
}

test('chat configuration: workspace following a missing system default opens models', async ({ page }) => {
  const queries = await openFailedChat(page, { noDefault: true })
  await page.getByRole('button', { name: '去配置' }).click()
  await expect(page).toHaveURL(/#\/system\/model$/)
  await expect(page.getByText('未设为默认', { exact: true }).first()).toBeVisible()
  expect(queries.slice(0, 2)).toEqual(['platform', 'workspace'])
})

test('chat configuration: select the originating workspace and open its model settings', async ({ page }) => {
  await openFailedChat(page, { oid: '2', settings: { enable_custom_model: true, custom_model: '999' } })
  await page.getByRole('button', { name: '去配置' }).click()
  await expect(page.locator('.info-table .table-name .name')).toContainText('Workspace B')
  const lookup = page.waitForRequest('**/system/workspace/2/model')
  await page.getByRole('button', { name: '模型管理' }).click()
  await lookup
  await expect(page.getByRole('dialog').getByText('Workspace B', { exact: true })).toBeVisible()
})

for (const custom of [true, false]) {
  test(`chat configuration: valid ${custom ? 'workspace' : 'system'} model stays on chat`, async ({ page }) => {
    const settings = { enable_custom_model: custom, custom_model: custom ? '20' : null }
    const queries = await openFailedChat(page, { settings })
    await page.getByRole('button', { name: '去配置' }).click()
    await expect(page.getByText('发生错误，请稍后再试', { exact: true })).toBeVisible()
    await expect(page).toHaveURL(/#\/chat\/index$/)
    expect(queries).toEqual(['platform', 'workspace'])
  })
}

test('workspace selection: missing target never selects a different workspace', async ({ page }) => {
  await setup(page)
  await page.goto('/#/system/workspace?workspaceId=999')
  await expect(page.getByText('Workspace B', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Model management' })).toHaveCount(0)
  await page.getByText('Workspace B', { exact: true }).click()
  await expect(page.locator('.info-table .table-name .name')).toContainText('Workspace B')
})

for (const linked of [true, false]) {
  test(`workspace selection: refresh after switching from ${linked ? 'a chat link' : 'the menu'}`, async ({ page }) => {
    await setup(page)
    const path = '/#/system/workspace'
    await page.goto(linked ? path + '?workspaceId=1&source=chat' : path)
    const selected = page.locator('.info-table .table-name .name')
    await expect(selected).toContainText('Workspace A')
    await page.getByText('Workspace B', { exact: true }).click()
    await expect(selected).toContainText('Workspace B')
    await expect(page).toHaveURL(linked ? path + '?workspaceId=2&source=chat' : path)
    await page.reload()
    await expect(selected).toContainText(linked ? 'Workspace B' : 'Workspace A')
  })
}
