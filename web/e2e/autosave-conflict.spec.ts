import { mkdirSync } from 'node:fs'
import type { Page } from '@playwright/test'
import { expect, showAllProjects, test, waitForDocumentReady } from './fixtures'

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
  const entry = page.locator(`[data-recent-document="${first}"]`)
  await expect(entry).toContainText(local.project.name)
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

test('最近排版连续打开两项，迟到的第一份不能接管画布、挪动恢复稿或带走新编辑', async ({ app, page }) => {
  const { baseURL } = await app()
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  const home = await newBlank(page)
  const projects = await page.request.get(baseURL + '/api/projects')
  expect(projects.ok()).toBe(true)
  const { default: pj } = await projects.json() as { default: string }
  expect(pj).toBeTruthy()
  const slot = (id: string) => '/api/autosave/' + id
  const url = (id: string) => baseURL + slot(id) + '?pj=' + encodeURIComponent(pj)
  const cards = [{ id: 'd_slow', name: 'First on disk' }, { id: 'd_fast', name: 'Last chosen' }]
  const [slow, fast] = cards
  const doc = (project: typeof slow) => ({
    schema: 3, project,
    canvases: [{ id: 'c1', name: 'Page', page: { w: 225, h: 110 }, objects: [], guides: [] }],
    activeCanvasId: 'c1', createdAt: 1756800000000, updatedAt: 1756800000000,
  })
  for (const project of cards) {
    const response = await page.request.put(url(project.id) + '&base_revision=absent', { data: doc(project) })
    expect(response.ok()).toBe(true)
  }
  const original = await page.request.get(url(slow.id))
  expect(original.ok()).toBe(true)
  const copy = JSON.stringify(doc({ id: slow.id, name: 'Independent recovery copy' }))
  await page.evaluate(({ cards, copy, pj }) => {
    const other = JSON.parse(localStorage.getItem('tavotto.docIndex') ?? '[]')
    localStorage.setItem('tavotto.docIndex', JSON.stringify([
      ...cards.map(c => ({ ...c, savedAt: Date.now(), objects: 0, projectId: pj })), ...other,
    ]))
    localStorage.setItem('tavotto.autosave.' + cards[0].id, copy)
  }, { cards, copy, pj })
  // 真保存刷新菜单，从当前文档进入两份预置的排版。
  const homeSaved = page.waitForResponse((r) =>
    r.request().method() === 'PUT' && new URL(r.url()).pathname === slot(home) && r.ok())
  await addOne(page, 'Fig2_correlation.pdf')
  await homeSaved
  const open = async (id: string) => {
    await page.locator('[data-document-menu]').click()
    const row = page.locator(`[data-recent-document="${id}"]`)
    await expect(row).toHaveCount(1)
    await row.click()
    await expect(row).toHaveCount(0)
  }
  let release!: () => void
  const hold = new Promise<void>((resolve) => { release = resolve })
  let held = false
  const slowWrites: string[] = []
  await page.route(u => u.pathname === slot(slow.id), async (route) => {
    if (route.request().method() !== 'GET') {
      slowWrites.push(route.request().method())
      await route.continue()
      return
    }
    const response = await route.fetch()
    held = true
    await hold
    await route.fulfill({ response })
  })
  const current = () => page.evaluate(() => localStorage.getItem('tavotto.currentDoc'))
  const delayed = page.waitForResponse((r) => r.request().method() === 'GET' && new URL(r.url()).pathname === slot(slow.id))
  try {
    await open(slow.id)
    await expect.poll(() => held).toBe(true)
    await open(fast.id)
    await expect.poll(current).toBe(fast.id)
    await expect(page.locator('[data-document-menu]')).toContainText(fast.name)
  } finally {
    release()
  }
  const first = await delayed
  expect(first.ok()).toBe(true)
  await first.finished()
  // 以实际编辑成功写入收尾。即使在收到旧响应之前已显示新标题，仍须验证编辑去了哪里。
  const saved = page.waitForResponse((r) => {
    const path = new URL(r.url()).pathname
    return [slot(slow.id), slot(fast.id)].includes(path) && r.request().method() === 'PUT' && r.ok() &&
      r.request().postData()?.includes('Fig1_kinetics.pdf') === true
  })
  await addOne(page, 'Fig1_kinetics.pdf')
  const written = await saved
  expect.soft(new URL(written.url()).pathname).toBe(slot(fast.id))
  expect.soft(await current()).toBe(fast.id)
  expect.soft(slowWrites).toEqual([])
  expect.soft(await page.evaluate(id => localStorage.getItem('tavotto.autosave.' + id), slow.id)).toBe(copy)
  expect.soft(await page.evaluate(id => localStorage.getItem('tavotto.recovery.' + id), slow.id)).toBeNull()
  const after = await page.request.get(url(slow.id))
  expect(after.ok()).toBe(true)
  expect.soft((await after.body()).equals(await original.body())).toBe(true)
  const final = await page.request.get(url(fast.id))
  expect(final.ok()).toBe(true)
  expect((await final.json()).canvases[0].objects.map((o: { fileId: string }) => o.fileId)).toEqual(['Fig1_kinetics.pdf'])
})

test('另一标签页换了副本，同一时间和同名的旧提示也不能丢弃或直接恢复新稿', async ({ app, page }) => {
  const { baseURL } = await app()
  const start = Date.now()
  await page.clock.install({ time: start })
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  const home = await newBlank(page)
  const projects = await page.request.get(baseURL + '/api/projects')
  expect(projects.ok()).toBe(true)
  const { default: pj } = await projects.json() as { default: string }
  expect(pj).toBeTruthy()
  const id = 'd_two_tabs'
  const name = 'Recovery review'
  const key = 'tavotto.recovery.' + id
  const path = '/api/autosave/' + id
  const url = baseURL + path + '?pj=' + encodeURIComponent(pj)
  const at = 1756800000000
  const version = (x: number) => ({
    schema: 3, project: { id, name }, createdAt: at, updatedAt: at, activeCanvasId: 'c_1',
    canvases: [{ id: 'c_1', name: 'Page', page: { w: 225, h: 110 }, guides: [], objects: [
      { id: 't_' + x, x, y: 10, w: 25, h: 7, type: 'text', text: 'A', sizePt: 9, bold: false, color: '#000', align: 'left' },
    ] }],
  })
  expect((await page.request.put(url + '&base_revision=absent', { data: version(1) })).ok()).toBe(true)
  await page.evaluate(({ id, name, key, pj, pending }) => {
    const list = JSON.parse(localStorage.getItem('tavotto.docIndex') ?? '[]')
    localStorage.setItem('tavotto.docIndex', JSON.stringify([
      { id, name, projectId: pj, savedAt: Date.now(), objects: 1 }, ...list,
    ]))
    localStorage.setItem(key, pending)
  }, { id, name, key, pj, pending: JSON.stringify(version(2)) })
  const saved = page.waitForResponse((r) =>
    r.request().method() === 'PUT' && new URL(r.url()).pathname === '/api/autosave/' + home && r.ok())
  await addOne(page, 'Fig2_correlation.pdf')
  await saved
  await page.locator('[data-document-menu]').click()
  // 打开后会落一次当前快照，以下只比较用户审阅期间磁盘上的那份。
  const snapshot = page.waitForResponse(r => r.request().method() === 'PUT' && new URL(r.url()).pathname === path && r.ok())
  await page.locator(`[data-recent-document="${id}"]`).click()
  await snapshot
  // 等当前主稿的自动测高完成。固定前端时钟，恢复后再跨过自动保存窗口。
  await page.clock.pauseAt(start + 120_000)
  const original = await page.request.get(url)
  expect(original.ok()).toBe(true)
  const before = await original.body()
  expect((await original.json()).canvases[0].objects[0].id).toBe('t_1')
  const current = page.locator('[data-canvas-stage] [data-object-id="t_1"] [data-text-body]')
  await expect(current).toBeVisible()
  const keep = page.locator('[data-recovery-action="keep-main"]')
  const restore = page.locator('[data-recovery-action="recover"]')
  const pill = page.locator('[data-doc-status-pill="recovery"]')
  await expect(pill).toBeVisible()
  // 同一 origin 的另一个标签页只写本机稿，绝不挂载第二个工作台。
  const writes: string[] = []
  page.on('request', req => {
    if (req.method() === 'PUT' && new URL(req.url()).pathname === path) {
      writes.push(req.postDataJSON().canvases[0].objects[0]?.id)
    }
  })
  const writer = await page.context().newPage()
  try {
    await writer.goto(baseURL + '/api/projects')
    // 新标签页可能抢走焦点、关掉正在打开的浮层。先回到工作台打开旧提示，再让后台页改稿。
    await page.bringToFront()
    if (!(await keep.isVisible())) await pill.click()
    await expect(keep).toBeVisible()
    for (const [action, x] of [[keep, 3], [restore, 4]] as const) {
      const raw = JSON.stringify(version(x))
      await writer.evaluate(({ key, raw }) => localStorage.setItem(key, raw), { key, raw })
      await expect.poll(() => page.evaluate(key => localStorage.getItem(key), key)).toBe(raw)
      await action.click()
      expect(await writer.evaluate(key => localStorage.getItem(key), key)).toBe(raw)
      await expect(current).toBeVisible()
      await expect(page.locator('[data-recovery-review="changed"]')).toBeVisible()
    }
    await restore.click()
    await expect(page.locator('[data-canvas-stage] [data-object-id="t_4"] [data-text-body]')).toBeVisible()
    await page.clock.fastForward(31_000)
    await page.clock.runFor(64)
    const after = await page.request.get(url)
    expect(after.ok()).toBe(true)
    expect(writes).toEqual([])
    expect((await after.body()).equals(before)).toBe(true)
    expect(await writer.evaluate(key => localStorage.getItem(key), key)).toBe(JSON.stringify(version(4)))
  } finally {
    await page.clock.resume()
    await writer.close()
  }
})

test('A 保存等待项目确认期间切到 B 的恢复稿，旧确认不能让 B 落盘', async ({ app, page }) => {
  const { baseURL } = await app()
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  const home = await newBlank(page)
  const projects = await page.request.get(baseURL + '/api/projects')
  expect(projects.ok()).toBe(true)
  const { default: pj } = await projects.json() as { default: string }
  expect(pj).toBeTruthy()
  const id = 'd_review'
  const name = 'Second review'
  const first = 'FirstNamed'
  const key = 'tavotto.recovery.' + id
  const path = '/api/autosave/' + id
  const url = baseURL + path + '?pj=' + encodeURIComponent(pj)
  const version = (mark: string, docName: string) => ({
    schema: 3, project: { id: mark === 'first' ? 'first' : id, name: docName }, createdAt: 1756800000000, updatedAt: 1756800000000,
    activeCanvasId: 'c_1',
    canvases: [{ id: 'c_1', name: 'Page', page: { w: 225, h: 110 }, guides: [], objects: [
      { id: 't_' + mark, x: 10, y: 10, w: 25, h: 7, type: 'text', text: mark, sizePt: 9, bold: false, color: '#000', align: 'left' },
    ] }],
  })
  const named = version('first', first)
  named.canvases[0].objects = []
  const initial = await page.request.post(baseURL + '/api/layouts/' + first + '?target=project&pj=' + encodeURIComponent(pj),
    { data: named })
  expect(initial.ok()).toBe(true)
  expect((await page.request.put(url + '&base_revision=absent', { data: version('disk', name) })).ok()).toBe(true)
  const pending = JSON.stringify(version('local', name))
  await page.evaluate(({ id, name, key, pj, pending }) => {
    const list = JSON.parse(localStorage.getItem('tavotto.docIndex') ?? '[]')
    localStorage.setItem('tavotto.docIndex', JSON.stringify([
      { id, name, projectId: pj, savedAt: Date.now(), objects: 1 }, ...list,
    ]))
    localStorage.setItem(key, pending)
  }, { id, name, key, pj, pending })

  const homeSaved = page.waitForResponse((r) =>
    r.request().method() === 'PUT' && new URL(r.url()).pathname === '/api/autosave/' + home && r.ok())
  await addOne(page, 'Fig2_correlation.pdf')
  await homeSaved
  let phase: 'offline' | 'saving' | 'released' = 'offline'
  let failed = 0
  let held = false
  let release!: () => void
  const gate = new Promise<void>((resolve) => { release = resolve })
  await page.route(u => u.pathname.startsWith('/api/layout-session/project-file/') && u.pathname.endsWith('/confirm'), async route => {
    if (phase === 'offline') {
      failed++
      await route.fulfill({ status: 503, json: { error: 'down' } })
    } else {
      if (phase === 'saving') {
        held = true
        await gate
      }
      await route.continue()
    }
  })
  const stage = page.locator('[data-canvas-stage]')
  try {
    await page.locator('[data-document-menu]').click()
    await page.locator('[data-open-document]').click()
    const row = page.locator(`[data-layout-row="${first}"]`)
    await row.click()
    await expect(row).toBeHidden()
    await expect(stage.locator('[data-object-id]')).toHaveCount(0)
    await expect.poll(() => failed).toBe(1)
    phase = 'saving'
    await page.keyboard.press('ControlOrMeta+s')
    await expect.poll(() => held).toBe(true)
    await page.locator('[data-document-menu]').click()
    const snapshot = page.waitForResponse(r => r.request().method() === 'PUT' && new URL(r.url()).pathname === path && r.ok())
    await page.locator(`[data-recent-document="${id}"]`).click()
    await snapshot
    await expect(stage.locator('[data-object-id="t_disk"]')).toBeVisible()
    const before = await page.request.get(url)
    expect((await before.json()).canvases[0].objects[0].id).toBe('t_disk')
    const restore = page.locator('[data-recovery-action="recover"]')
    if (!(await restore.isVisible())) await page.locator('[data-doc-status-pill="recovery"]').click()
    await restore.click()
    await expect(stage.locator('[data-object-id="t_local"]')).toBeVisible()
    const writes: string[] = []
    page.on('request', req => {
      if (req.method() === 'PUT' && new URL(req.url()).pathname === path) {
        writes.push(req.postDataJSON().canvases[0].objects[0]?.id)
      }
    })
    phase = 'released'
    release()
    const warning = page.locator('[data-status-tone="error"][data-state="open"]')
    await expect(warning).toContainText('按下保存之后切换了排版或项目')
    await expect(warning).toBeVisible()
    const after = await page.request.get(url)
    expect(writes).toEqual([])
    expect((await after.body()).equals(await before.body())).toBe(true)
    expect(await page.evaluate(k => localStorage.getItem(k), key)).toBe(pending)
    // 真正按在 B 上的保存可以写入。
    const accepted = page.waitForResponse(r => r.request().method() === 'PUT' && new URL(r.url()).pathname === path && r.ok())
    await page.keyboard.press('ControlOrMeta+s')
    await accepted
    expect(writes).toEqual(['t_local'])
    expect((await (await page.request.get(url)).json()).canvases[0].objects[0].id).toBe('t_local')
  } finally {
    release()
  }
})

test('恢复时再次改写，保留磁盘原稿并把画布编辑存成独立副本', async ({ app, page }) => {
  const { baseURL } = await app()
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  const first = await newBlank(page)
  const path = '/api/autosave/' + encodeURIComponent(first)
  const { default: pj } = await (await page.request.get(baseURL + '/api/projects')).json() as { default: string }
  expect(pj).toBeTruthy()
  const url = baseURL + path + '?pj=' + encodeURIComponent(pj)
  const external = {
    schema: 3, project: { id: first, name: 'Outside save' },
    canvases: [{ id: 'c1', name: 'Original', page: { w: 225, h: 110 }, objects: [], guides: [] }],
    activeCanvasId: 'c1', createdAt: 1756800000000, updatedAt: 1756800000000,
  }
  // 只注入保存的 409。原稿写入、改名保存、新文件读取和画布移交都走真实服务。
  let puts = 0
  let original: Buffer | undefined
  await page.route((u) => u.pathname === path, async (route) => {
    if (route.request().method() !== 'PUT') return route.continue()
    if (++puts === 1) {
      const seeded = await page.request.put(url + '&base_revision=absent', { data: external })
      expect(seeded.ok()).toBe(true)
      original = await (await page.request.get(url)).body()
    }
    await route.fulfill({ status: 409, json: { code: 'document_recovery_required', error: 'controlled' } })
  })
  await addOne(page, 'Fig2_correlation.pdf')
  await expect.poll(() => puts).toBe(1)
  await expect(page.locator('[data-doc-status-pill="conflict"]')).toBeVisible()
  const notice = page.locator('[data-toast-layout][data-state="open"]').filter({ hasText: 'recover-*.bak' })
  const save = notice.locator('[data-toast-action]')
  await expect(save).toHaveText(/存成副本|Save a copy/)
  // 空白排版还没有项目文件绑定，分叉应进入独立的本机槽位。
  const saved = page.waitForResponse((r) => {
    const name = new URL(r.url()).pathname
    return r.request().method() === 'PUT' && /^\/api\/autosave\/[^/]+$/.test(name) && name !== path && r.ok()
  }, { timeout: 30_000 })
  await save.click()
  const stored = new URL((await saved).url())
  const copyId = decodeURIComponent(stored.pathname.split('/').pop()!)
  expect(copyId).not.toBe(first)
  await expect.poll(() => page.evaluate(() => localStorage.getItem('tavotto.currentDoc'))).toBe(copyId)
  const copy = await page.request.get(baseURL + stored.pathname + '?pj=' + encodeURIComponent(pj))
  expect(copy.ok()).toBe(true)
  expect((await copy.json()).canvases[0].objects[0].fileId).toBe('Fig2_correlation.pdf')
  await waitForDocumentReady(page)
  await expect(page.locator('[data-canvas-stage] [data-object-id]')).toHaveCount(1)
  expect(puts).toBe(1)
  expect(original).toBeDefined()
  expect(await (await page.request.get(url)).body()).toEqual(original)
})

test('两个标签页交接时切走又重开，旧窗口的保存操作不能留给新一次打开', async ({ app, page, context }) => {
  const { baseURL } = await app()
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  const first = await newBlank(page)
  const slot = '/api/autosave/' + encodeURIComponent(first)
  const written = page.waitForResponse(r =>
    r.request().method() === 'PUT' && new URL(r.url()).pathname === slot && r.ok())
  await addOne(page, 'Fig1_kinetics.pdf')
  const url = new URL((await written).url())
  url.searchParams.delete('base_revision')
  const original = await page.request.get(url.href)
  expect(original.ok()).toBe(true)
  const project = await original.json()
  const id = project.canvases[0].objects[0].id
  expect(id).toBeTruthy()

  const tab = await context.newPage()
  await tab.goto(baseURL)
  await waitForDocumentReady(tab)
  const contested = tab.locator('[data-doc-window-role="contested"]')
  const take = contested.locator('[data-doc-window-action="take"]')
  const current = () => tab.evaluate(() => localStorage.getItem('tavotto.currentDoc'))
  const panel = tab.locator(`[data-canvas-stage] [data-object-id="${id}"]`)
  await expect(panel).toHaveCount(1)
  await expect(contested).toBeVisible()
  await tab.keyboard.press('ControlOrMeta+s')
  await expect(contested).toHaveAttribute('data-doc-window-held', '')
  // 两个标签页用真的 BroadcastChannel 交接。只延后接管读取，允许第二次打开读取同一文件。
  let release!: () => void
  const barrier = new Promise<void>(r => { release = r })
  let pending = false
  await tab.route(u => u.pathname === slot, async route => {
    if (!pending && route.request().method() === 'GET') {
      pending = true
      await barrier
    }
    await route.continue()
  })
  try {
    await take.click()
    await expect.poll(() => pending).toBe(true)
    await expect(page.locator('[data-doc-window-role="yielded"]')).toHaveCount(1)
    await newBlank(tab)
    await tab.locator('[data-document-menu]').click()
    const recent = tab.locator(`[data-recent-document="${first}"]`)
    await expect(recent).toHaveCount(1)
    await recent.click()
    await expect.poll(current).toBe(first)
    await expect(contested).toBeVisible()
    await expect(take).toBeDisabled()
    await expect(contested).not.toHaveAttribute('data-doc-window-held', '')
  } finally {
    release()
  }
  await expect(take).toBeEnabled()
  await expect(contested).not.toHaveAttribute('data-doc-window-held', '')
  await expect(panel).toHaveCount(1)
  expect(await current()).toBe(first)
  expect((await (await page.request.get(url.href)).json()).canvases).toEqual(project.canvases)
})

for (const [viaHome, failure, title] of [
  [false, 'quota', '删除最后一个对象遇到磁盘冲突和存储已满，取消切换后仍能撤销'],
  [true, 'quota', '从主页取消切换项目后，原稿最后一次删除仍可撤销'],
  [false, 'missing', '本机写后读不到，取消切换后仍能撤销最后一次删除'],
] as const)
test(title, async ({ app, page }, info) => {
  const { baseURL } = await app()
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  const id = await newBlank(page)
  const slot = '/api/autosave/' + encodeURIComponent(id)
  // 进入文字工具时默认文案就可能写过一版。注入冲突之前要等用户实际输入的那一版落盘。
  const saved = page.waitForResponse(r => {
    if (r.request().method() !== 'PUT' || new URL(r.url()).pathname !== slot || !r.ok()) return false
    return r.request().postDataJSON().canvases?.[0]?.objects?.[0]?.text === 'Keep this label'
  })
  const stage = page.locator('[data-canvas-stage]')
  const item = stage.locator('[data-object-id] [data-text-body]').filter({ hasText: /^Keep this label$/ })
  await page.locator('[data-tool="text"]').click()
  await stage.click({ position: { x: 420, y: 240 } })
  await page.keyboard.type('Keep this label')
  await page.keyboard.press('Escape')
  await expect(item).toBeVisible()
  const url = new URL((await saved).url())
  const read = () => page.request.get(baseURL + slot + '?pj=' + encodeURIComponent(url.searchParams.get('pj')!))
  const original = await read()
  expect(original.ok()).toBe(true)
  const bytes = await original.body()
  const object = (await original.json()).canvases[0].objects[0]
  expect(object.text).toBe('Keep this label')
  await failLocalSave(page, id, failure)
  let writes = 0
  await page.route(u => u.pathname === slot, async route => {
    if (route.request().method() !== 'PUT') return route.continue()
    writes++
    await route.fulfill({ status: 409, json: { code: 'external_change', error: 'controlled' } })
  })
  await item.click()
  await page.keyboard.press('Delete')
  await expect(stage.locator('[data-object-id]')).toHaveCount(0)
  const conflict = page.locator('[data-doc-status-pill="conflict"]')
  await expect(conflict).toBeVisible()
  if (viaHome) {
    // 真正打开另一个空目录，只有上一项目当前排版的两个存储出口失效。
    const dir = info.outputPath('Next project')
    mkdirSync(dir, { recursive: true })
    const from = await page.evaluate(() => sessionStorage.getItem('tavotto:project'))
    expect(from).toBeTruthy()
    const home = page.locator('[data-home-button]')
    await expect(home).toHaveCount(1)
    await home.click()
    await showAllProjects(page)
    await page.locator('[data-picker-path]').fill(dir)
    const submit = page.locator('[data-picker-submit]')
    const error = page.locator('[data-picker-error]')
    // 确认真错误会显示，再检查用户取消不会误报。重试走真实项目服务。
    await page.route(u => u.pathname === '/api/projects/open', route =>
      route.fulfill({ status: 503, json: { error: 'controlled' } }), { times: 1 })
    await submit.click()
    await expect(error).toBeVisible()
    const open = page.waitForResponse(r => new URL(r.url()).pathname === '/api/projects/open')
    await submit.click()
    const next = await open
    expect(next.ok()).toBe(true)
    const other = (await next.json()).id
    expect(other).toBeTruthy()
    expect(other).not.toBe(from)
    await expect(page.locator('[data-confirm-ok]')).toBeVisible()
    await page.locator('[data-confirm-cancel]').click()
    await expect(submit).toBeEnabled()
    await expect(error).toHaveCount(0)
    expect(await page.evaluate(() => sessionStorage.getItem('tavotto:project'))).toBe(from)
    await page.locator('[data-home-back]').click()
    await page.locator('[data-home-back-current]').click()
  } else {
    await page.locator('[data-document-menu]').click()
    await page.locator('[data-new-document]').click()
    await expect(page.locator('[data-confirm-ok]')).toBeVisible()
    await page.locator('[data-confirm-cancel]').click()
  }
  await expect(conflict).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem('tavotto.currentDoc'))).toBe(id)
  await expect(stage.locator('[data-object-id]')).toHaveCount(0)
  await page.keyboard.press('ControlOrMeta+z')
  await expect(item).toBeVisible()
  await expect(stage.locator(`[data-object-id="${object.id}"]`)).toHaveCount(1)
  expect(writes).toBe(1)
  expect(await (await read()).body()).toEqual(bytes)
})

async function failLocalSave(page: Page, id: string, failure: 'quota' | 'missing' = 'quota') {
  // 只让这份文档的本机兜底失败，浏览器其它存储和之前的真实 PUT 不受影响。
  await page.evaluate(({ id, failure }) => {
    const set = Storage.prototype.setItem
    Storage.prototype.setItem = function (key, value) {
      if (key === 'tavotto.autosave.' + id || key === 'tavotto.recovery.' + id
          || key.startsWith('tavotto.recoveryExtra.' + id.length + '.' + id + '.')) {
        if (failure === 'missing') {
          set.call(this, key, value)
          this.removeItem(key)
          return
        }
        throw new DOMException('full', 'QuotaExceededError')
      }
      return set.call(this, key, value)
    }
  }, { id, failure })
}

test('等待离开确认时另一窗口换掉本机稿，不能打开或写回已过期的稿件', async ({ app, page, context }) => {
  const { baseURL } = await app()
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  const home = await newBlank(page)
  const projects = await page.request.get(baseURL + '/api/projects')
  expect(projects.ok()).toBe(true)
  const { default: pj } = await projects.json() as { default: string }
  expect(pj).toBeTruthy()
  const target = { id: 'd_local_replaced', name: 'Local working copy' }
  const slot = '/api/autosave/' + target.id
  const key = 'tavotto.autosave.' + target.id
  const url = baseURL + slot + '?pj=' + encodeURIComponent(pj)
  const version = (pos: number) => JSON.stringify({
    schema: 3, project: target, activeCanvasId: 'c1', createdAt: 1756800000000, updatedAt: 1756800000000,
    canvases: [{ id: 'c1', name: 'Page', page: { w: 225, h: 110 }, objects: [], guides: [{ axis: 'x', pos }] }],
  })
  const earlier = version(10)
  const later = version(20)
  await page.evaluate(({ key, earlier, target, pj }) => {
    const other = JSON.parse(localStorage.getItem('tavotto.docIndex') ?? '[]')
    localStorage.setItem('tavotto.docIndex', JSON.stringify([
      { ...target, savedAt: Date.now(), objects: 0, projectId: pj }, ...other,
    ]))
    localStorage.setItem(key, earlier)
  }, { key, earlier, target, pj })
  const saved = page.waitForResponse(r =>
    r.request().method() === 'PUT' && new URL(r.url()).pathname === '/api/autosave/' + home && r.ok())
  await addOne(page, 'Fig2_correlation.pdf')
  await saved
  const other = await context.newPage()
  // 同一 origin 的第二个窗口只写本机稿，不另外启动编辑器或抢占当前排版。
  await other.route('**/draft-writer', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html>' }))
  await other.goto(baseURL + '/draft-writer')
  const local = () => page.evaluate(key => localStorage.getItem(key), key)
  expect(await local()).toBe(earlier)
  const writes: string[] = []
  page.on('request', r => {
    if (r.method() === 'PUT' && new URL(r.url()).pathname === slot) writes.push(r.postData() ?? '')
  })
  await failLocalSave(page, home)
  const open = async () => {
    await page.locator('[data-document-menu]').click()
    await page.locator(`[data-recent-document="${target.id}"]`).click()
    await expect(page.locator('[data-confirm-ok]')).toBeVisible()
  }
  const read = page.waitForResponse(r => r.request().method() === 'GET' && new URL(r.url()).pathname === slot)
  await open()
  expect((await read).status()).toBe(404)
  await other.evaluate(({ key, later }) => localStorage.setItem(key, later), { key, later })
  await expect.poll(local).toBe(later)
  await other.close()
  await page.locator('[data-confirm-ok]').click()
  const warning = page.locator('[data-status-tone="error"][data-state="open"]')
  await expect(warning).toContainText('暂时读不到这份排版')
  await expect(warning).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem('tavotto.currentDoc'))).toBe(home)
  await expect(page.locator('[data-canvas-stage] [data-object-id]')).toHaveCount(1)
  expect(await local()).toBe(later)
  expect((await page.request.get(url)).status()).toBe(404)
  expect(writes).toHaveLength(0)
  // 用户重新选择后可保存当前版本，所有发出的 PUT 都必须是新稿。
  const published = page.waitForResponse(r => r.request().method() === 'PUT' && new URL(r.url()).pathname === slot && r.ok())
  await open()
  await page.locator('[data-confirm-ok]').click()
  await published
  const disk = await page.request.get(url)
  expect(disk.ok()).toBe(true)
  expect((await disk.json()).canvases[0].guides).toEqual([{ axis: 'x', pos: 20 }])
  expect(writes.length).toBeGreaterThan(0)
  for (const raw of writes) expect(JSON.parse(raw).canvases[0].guides).toEqual([{ axis: 'x', pos: 20 }])
})
