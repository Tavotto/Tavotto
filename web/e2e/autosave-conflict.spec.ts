import type { Page } from '@playwright/test'
import { expect, test, waitForDocumentReady } from './fixtures'

async function addOne(page: Page, file: string) {
  const rail = page.locator('[data-rail="assets"]')
  if ((await rail.getAttribute('aria-expanded')) !== 'true') await rail.click()
  // 菜单收起时会归还焦点。分两步聚焦再按键，WebKit 可能把 Enter 送回菜单。
  // 空白画布没有上一张图的渲染，直接点这张卡上的「添加」，只发一次操作。
  const card = page.locator(`[data-card="${file}"]`)
  await card.hover()
  await card.locator('[data-card-add]').click()
  await expect(page.locator('[data-canvas-stage] [data-object-id]')).toHaveCount(1, { timeout: 30_000 })
}

async function newBlank(page: Page) {
  const current = () => page.evaluate(() => localStorage.getItem('tavotto.currentDoc'))
  const previous = await current()
  await page.locator('[data-document-menu]').click()
  await page.locator('[data-new-document]').click()
  await expect(page.locator('[data-new-document]')).toHaveCount(0)
  await waitForDocumentReady(page)
  await expect.poll(current).not.toBe(previous)
  await expect(page.locator('[data-canvas-stage] [data-object-id]')).toHaveCount(0)
  const id = await current()
  if (!id) throw new Error('No new document')
  return id
}

test('写前发现外部排版时切换文档，原稿和本机编辑都保留，新文档照常保存', async ({ app, page }) => {
  const { baseURL } = await app()
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  const first = await newBlank(page)
  const projects = await page.request.get(`${baseURL}/api/projects`)
  expect(projects.ok()).toBe(true)
  const { default: pj } = await projects.json() as { default: string }
  expect(pj).toBeTruthy()

  // 另一个窗口先保存。经过真后端落盘并读回，将同一槽位的原始字节作为见证。
  const slot = (id: string) => `/api/autosave/${encodeURIComponent(id)}`
  const url = (id: string) => `${baseURL}${slot(id)}?pj=${encodeURIComponent(pj)}`
  const other = {
    schema: 3, project: { id: first, name: 'External version' },
    canvases: [{ id: 'c1', name: 'Original', page: { w: 225, h: 110 }, objects: [], guides: [] }],
    activeCanvasId: 'c1', createdAt: 1756800000000, updatedAt: 1756800000000,
  }
  const seeded = await page.request.put(url(first) + '&base_revision=absent', { data: other })
  expect(seeded.ok()).toBe(true)
  const before = await page.request.get(url(first))
  expect(before.ok()).toBe(true)
  expect((await before.json()).project.name).toBe(other.project.name)
  const original = await before.body()

  // 只控制冲突摘要返回的顺序。切走会冲刷最新文档，在首次探测后面再排一笔。
  let release!: () => void
  const hold = new Promise<void>((resolve) => { release = resolve })
  let reading = false
  let attempted = 0
  page.on('request', (req) => {
    if (new URL(req.url()).pathname === slot(first) && req.method() === 'PUT') attempted++
  })
  await page.route((u) => u.pathname === slot(first) + '/summary', async (route) => {
    reading = true
    await hold
    await route.continue()
  })
  const copy = () => page.evaluate((id) => localStorage.getItem('tavotto.autosave.' + id), first)
  let second: string
  let pending: string | null
  try {
    await addOne(page, 'Fig2_correlation.pdf')
    await expect.poll(() => reading, { timeout: 30_000 }).toBe(true)
    second = await newBlank(page)
    pending = await copy()
    expect(pending).toContain('Fig2_correlation.pdf')
  } finally {
    release()
  }
  // 以同一串行队列里 B 的成功回执收尾，不能靠等待几百毫秒推断 A 没写。
  const saved = page.waitForResponse((r) =>
    new URL(r.url()).pathname === slot(second) && r.request().method() === 'PUT' && r.ok(),
  )
  await addOne(page, 'Fig1_kinetics.pdf')
  await saved
  const next = await page.request.get(url(second))
  expect(next.ok()).toBe(true)
  expect((await next.json()).canvases[0].objects[0].fileId).toBe('Fig1_kinetics.pdf')
  const after = await page.request.get(url(first))
  expect(after.ok()).toBe(true)
  expect.soft(attempted).toBe(0)
  expect.soft((await after.body()).equals(original)).toBe(true)
  expect(await copy()).toBe(pending)

  // 再从最近排版实际找回本机稿，核对那一个面板的身份。
  const local = JSON.parse(pending!) as { project: { name: string }, canvases: { objects: { id: string }[] }[] }
  expect(local.canvases[0].objects).toHaveLength(1)
  await page.locator('[data-document-menu]').click()
  const entry = page.getByRole('menuitem').filter({ hasText: local.project.name + ' · ' })
  await expect(entry).toHaveCount(1)
  await entry.click()
  await expect.poll(() => page.evaluate(() => localStorage.getItem('tavotto.currentDoc'))).toBe(first)
  await expect(page.locator('[data-canvas-stage] [data-object-id]')).toHaveCount(0)
  const recover = page.locator('[data-recovery-action="recover"]')
  await expect(page.locator('[data-doc-status-pill="recovery"]')).toBeVisible()
  if (!(await recover.isVisible())) await page.locator('[data-doc-status-pill="recovery"]').click()
  await recover.click()
  await expect(page.locator(`[data-canvas-stage] [data-object-id="${local.canvases[0].objects[0].id}"]`)).toBeVisible()
})
