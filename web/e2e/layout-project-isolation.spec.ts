import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { test, expect } from './fixtures'

const REPO = path.resolve(import.meta.dirname, '..', '..')

/**
 * 一个项目的排版不许漏进另一个项目（#715 Windows 真机验收 P1，2026-10-01）。
 *
 * 稳定端口（#718）之后，先后打开的项目共用同一个 origin、同一份 localStorage。验收现场：项目 F 里
 * 放了一张图 → 关掉 Tavotto → 打开新项目 G，G 一打开就是 F 的排版，G 的目录里还写出了同一个
 * doc_id 的时间线节点（`G/tavottofile/versions/<F 的 doc_id>.json`）。
 *
 * 这里用**同一个服务、同一个浏览器 context**（= 同一个 origin、同一份 localStorage、同一个数据目录）
 * 复现「关掉、再打开另一个项目」：F 的标签页关掉，后端把默认项目换成 G，开一个新标签页
 * （sessionStorage 是空的，与一次新启动同一处境）。修复前 G 落在 F 的排版上，这条红。
 */
for (const legacyIndex of [false, true]) {
test(`同一个 origin 先后打开两个项目：B 不显示 A 的排版，B 的目录里没有 A 的排版${legacyIndex ? '（本机索引不知道归属：靠后端证据）' : ''}`, async ({ app, browser }) => {
  const a = await app()
  const projG = mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-projG-'))
  cpSync(path.join(REPO, 'examples', 'figures'), projG, { recursive: true })
  try {
    const ctx = await browser.newContext()
    const tabF = await ctx.newPage()
    await tabF.goto(a.baseURL)
    const card = (p: typeof tabF) => p.locator('[data-card="Fig1_kinetics.pdf"]')
    await expect(card(tabF)).toBeVisible({ timeout: 30_000 })
    // 判据落在后端真的收下了：自动保存与「上次开着的」两条 PUT 都回 2xx（等待器先挂上）
    const ok = (r: { status(): number }) => r.status() >= 200 && r.status() < 300
    const autosaved = tabF.waitForResponse(
      (r) => r.request().method() === 'PUT' && r.url().includes('/api/autosave/') && ok(r),
      { timeout: 30_000 },
    )
    const remembered = tabF.waitForResponse(
      (r) => r.request().method() === 'PUT' && r.url().includes('/api/layout-session/last') && ok(r),
      { timeout: 30_000 },
    )
    // 与验收现场同一个动作：双击素材卡放上画布（画布上只有这一张 = 单图编辑），量画布上的对象
    await card(tabF).dblclick({ timeout: 30_000 })
    await expect(tabF.locator('[data-object-id]')).toHaveCount(1)
    await autosaved
    await remembered
    const docF = await tabF.evaluate(() => localStorage.getItem('tavotto.currentDoc'))
    // 前提：全局 currentDoc 记着 F 的排版——下面量的正是「它会不会被 G 认下」
    expect(docF).toBeTruthy()
    await tabF.close()

    // 「关掉 Tavotto、打开新项目 G」：后端的默认项目换成 G，新标签页 = 新的 sessionStorage
    const opened = await fetch(`${a.baseURL}/api/projects/open`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: projG, default: true }),
    })
    expect(opened.ok).toBe(true)
    const pjG = ((await opened.json()) as { id: string }).id

    const tabG = await ctx.newPage()
    if (legacyIndex) {
      // 升级前的形状（#773）：本机最近文档索引里没有归属。前端判不出，只能问后端；后端的槽位归属
      // 记着 F（它在 F 里自动保存过），而 G 里素材一张不差——素材证据不能压过归属记录。
      // 在 G 的页面脚本跑之前抹（F 关标签页时的兜底冲刷会把归属写回去）
      await tabG.addInitScript(() => {
        const raw = JSON.parse(localStorage.getItem('tavotto.docIndex') ?? '[]') as Record<string, unknown>[]
        localStorage.setItem(
          'tavotto.docIndex',
          JSON.stringify(raw.map(({ projectId: _p, projectName: _n, ...rest }) => rest)),
        )
      })
    }
    const askedG = tabG.waitForResponse(
      (r) => r.request().method() === 'GET' && r.url().includes('/api/layout-session') && ok(r),
      { timeout: 30_000 },
    )
    await tabG.goto(a.baseURL)
    // 工作台起来了（左栏停在哪一页是本机 UI 偏好，跟着 origin 走——不拿素材卡当就绪信号）
    await expect(tabG.locator('[data-project-switcher]')).toBeVisible({ timeout: 30_000 })
    // 前提：这个标签页开着的确实是 G（不是 F），而且启动恢复已经问过后端「G 上次开着哪份」
    expect(await tabG.evaluate(() => sessionStorage.getItem('tavotto:project'))).toBe(pjG)
    await askedG
    // 恢复在问完后端之后还要读盘、装文档：给它时间。修复前这里出现的是 F 的那一个对象
    await tabG.waitForTimeout(2_000)
    await expect(tabG.locator('[data-object-id]')).toHaveCount(0)
    if (legacyIndex) {
      // 前提：G 看到的本机索引里，F 那份确实不知道归属（量的是「问后端」那条路）
      const owner = await tabG.evaluate((id) => {
        const raw = JSON.parse(localStorage.getItem('tavotto.docIndex') ?? '[]') as { id: string; projectId?: string }[]
        return raw.find((e) => e.id === id)?.projectId ?? null
      }, docF)
      expect(owner).toBeNull()
    }
    expect(await tabG.evaluate((pj) => localStorage.getItem(`tavotto.projectDoc.${pj}`), pjG)).toBeNull()
    const lastG = (await (await fetch(`${a.baseURL}/api/layout-session?pj=${pjG}`)).json()) as {
      last: { doc_id: string } | null
    }
    expect(lastG.last?.doc_id ?? null).not.toBe(docF)
    // G 的目录里没有 F 那份排版的任何副本（时间线节点按 doc_id 落在 tavottofile/versions/）
    const versions = path.join(projG, 'tavottofile', 'versions')
    const leaked = existsSync(versions) ? readdirSync(versions).filter((n) => n.startsWith(`${docF}.`)) : []
    expect(leaked).toEqual([])
    await ctx.close()
  } finally {
    rmSync(projG, { recursive: true, force: true })
  }
})
}

for (const action of ['编辑', '导出'] as const) {
test(`B 中查看 A 的最近排版，同名素材始终显示 A 的像素，取消后再${action}`, async ({ app, page }, info) => {
  const f = info.outputPath('figures-a')
  const g = info.outputPath('figures-b')
  const file = 'same.png'
  for (const [dir, color] of [[f, '#ff0000'], [g, '#0000ff']]) {
    mkdirSync(dir, { recursive: true })
    const png = await page.evaluate(fill => {
      const canvas = document.createElement('canvas')
      canvas.width = 480
      canvas.height = 320
      const ctx = canvas.getContext('2d')!
      ctx.fillStyle = fill
      ctx.fillRect(0, 0, canvas.width, canvas.height)
      return canvas.toDataURL()
    }, color)
    writeFileSync(path.join(dir, file), Buffer.from(png.split(',')[1], 'base64'))
  }
  const a = await app({ figures: f })
  expect((await page.request.put(a.baseURL + '/api/preferences/export-defaults', {
    data: { formats: ['png'], dpi: '127', withProof: false, strictInspection: false },
  })).ok()).toBe(true)
  const card = (p: typeof page) => p.locator('[data-card="same.png"]')
  const project = (p: typeof page) => p.evaluate(() => sessionStorage.getItem('tavotto:project'))
  const current = (p: typeof page) => p.evaluate(() => localStorage.getItem('tavotto.currentDoc'))
  const image = (p: typeof page) => p.locator('[data-canvas-stage] [data-object-id] img').filter({ visible: true })
  const frame = async (p: typeof page, target = image(p)) => {
    await expect(target).toHaveCount(1)
    return target.evaluate(async node => {
      if (!(node instanceof HTMLImageElement)) throw new Error('Expected an image')
      await node.decode()
      const ctx = document.createElement('canvas').getContext('2d')!
      ctx.drawImage(node, 0, 0, 1, 1)
      return { pj: new URL(node.currentSrc).searchParams.get('pj'), rgba: [...ctx.getImageData(0, 0, 1, 1).data] }
    })
  }
  await page.goto(a.baseURL)
  await expect(card(page)).toBeVisible({ timeout: 30_000 })
  const first = await project(page)
  expect(first).toBeTruthy()
  const stored = page.waitForResponse(r => r.request().method() === 'PUT' && r.url().includes('/api/autosave/') && r.ok())
  await card(page).dblclick()
  await stored
  const doc = await current(page)
  expect(doc).toBeTruthy()
  const red = { pj: first, rgba: [255, 0, 0, 255] }
  expect(await frame(page)).toEqual(red)

  const opened = await fetch(`${a.baseURL}/api/projects/open`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path: g, default: true }),
  })
  expect(opened.ok).toBe(true)
  const second = ((await opened.json()) as { id: string }).id
  expect(second).not.toBe(first)
  const other = await page.context().newPage()
  await page.close()
  await other.goto(a.baseURL)
  await expect(card(other)).toBeVisible({ timeout: 30_000 })
  expect(await project(other)).toBe(second)
  const savedSecond = other.waitForResponse(r => r.request().method() === 'PUT' && r.url().includes('/api/autosave/') && r.ok())
  await card(other).dblclick()
  await savedSecond
  const blue = { pj: second, rgba: [0, 0, 255, 255] }
  expect(await frame(other)).toEqual(blue)
  expect(await current(other)).not.toBe(doc)
  await other.locator('[data-document-menu]').click()
  await other.locator(`[data-recent-document="${doc}"]`).click()
  await other.locator('[data-confirm-ok]').click()
  await expect.poll(() => current(other)).toBe(doc)
  expect(await project(other)).toBe(second)
  expect(await frame(other)).toEqual(red)
  const recorded = () => other.evaluate(id => {
    const docs = JSON.parse(localStorage.getItem('tavotto.docIndex') ?? '[]') as { id: string; projectId: string }[]
    return docs.find(entry => entry.id === id)?.projectId
  }, doc)
  expect(await recorded()).toBe(first)
  const posts: { path: string; pj: string | null }[] = []
  other.on('request', req => {
    const url = new URL(req.url())
    if (req.method() === 'POST' && url.pathname.startsWith('/api/export/')) {
      posts.push({ path: url.pathname, pj: url.searchParams.get('pj') })
    }
  })
  await other.keyboard.press('ControlOrMeta+e')
  const dialog = other.locator('[data-dialog="export"]')
  const confirm = other.locator('[data-confirm-ok]')
  await expect(confirm).toBeVisible()
  await expect(dialog).toHaveCount(0)
  await other.locator('[data-confirm-cancel]').click()
  await expect(confirm).toHaveCount(0)
  expect(await project(other)).toBe(second)
  expect(await current(other)).toBe(doc)
  expect(await recorded()).toBe(first)
  expect(await frame(other)).toEqual(red)
  expect(posts).toEqual([])
  if (action === '编辑') {
    const selected = other.locator('[data-canvas-stage] [data-object-id]')
    await selected.click()
    expect(await recorded()).toBe(first)
    await other.keyboard.press('ArrowRight')
    await expect.poll(recorded).toBe(second)
    await expect.poll(() => frame(other)).toEqual(blue)
    await other.close()
    return
  }
  // 原项目不在时，留在当前页。恢复访问后可以再次尝试，不能改用 B 的同名图。
  const statusOfA = (url: URL) => url.pathname === '/api/project' && url.searchParams.get('pj') === first
  // 另一份读请求可以无回应。等候期间能直接取消，不能触发导出或关闭仍可用的项目。
  let resume!: () => void
  const paused = new Promise<void>(resolve => { resume = resolve })
  await other.route(statusOfA, async route => {
    await paused
    await route.abort('aborted').catch(() => {})
  }, { times: 1 })
  const lookup = other.waitForRequest(req => statusOfA(new URL(req.url())))
  await other.keyboard.press('ControlOrMeta+e')
  await confirm.click({ timeout: 15_000 })
  await lookup
  const progress = other.locator('[data-status-tone="progress"]')
  try {
    await progress.locator('[data-toast-action]').click({ timeout: 5_000 })
    await expect(progress).toHaveCount(0)
    await expect(confirm).toHaveCount(0)
  } finally {
    resume()
  }
  expect(await project(other)).toBe(second)
  expect(await current(other)).toBe(doc)
  expect(posts).toEqual([])
  await other.route(statusOfA, route => route.fulfill({ json: { open: false } }), { times: 1 })
  await other.keyboard.press('ControlOrMeta+e')
  await confirm.click({ timeout: 15_000 })
  const failed = other.locator('[data-toast-layout][data-toast-tone="error"]')
  await expect(failed).toBeVisible()
  await expect(confirm).toHaveCount(0)
  await expect(dialog).toHaveCount(0)
  expect(await project(other)).toBe(second)
  expect(await current(other)).toBe(doc)
  expect(await recorded()).toBe(first)
  expect(await frame(other)).toEqual(red)
  expect(posts).toEqual([])
  await failed.locator('[data-toast-action]').click()
  await confirm.click({ timeout: 15_000 })
  await expect(dialog).toBeVisible({ timeout: 30_000 })
  expect(await project(other)).toBe(first)
  expect(await current(other)).toBe(doc)
  expect(await recorded()).toBe(first)
  expect(await frame(other)).toEqual(red)
  const stage = dialog.locator('[data-export-preview-stage]')
  await expect(stage).toBeVisible()
  const preview = stage.locator('img').filter({ visible: true })
  expect(await frame(other, preview)).toEqual(red)
  await expect(dialog.locator('[data-export-start]')).toBeEnabled()
  expect(posts.filter(p => p.path === '/api/export/start')).toEqual([])
  const sent = other.waitForResponse(r => new URL(r.url()).pathname === '/api/export/start' && r.request().method() === 'POST', { timeout: 15_000 })
  await dialog.locator('[data-export-start]').click()
  const start = await sent
  const pj = new URL(start.url()).searchParams.get('pj')
  const job = await start.json()
  expect(start.ok()).toBe(true)
  expect(pj).toBe(first)
  expect(posts.every(p => p.pj === first)).toBe(true)
  expect(posts.filter(p => p.path === '/api/export/start')).toHaveLength(1)
  const query = new URLSearchParams({ pj: first!, job_id: job.job_id })
  let outputs: { name: string; status: string; format: string }[] = []
  await expect.poll(async () => {
    const response = await other.request.get(`${a.baseURL}/api/export/state?${query}`)
    expect(response.ok()).toBe(true)
    const result = await response.json()
    outputs = result.outputs
    return result.status
  }, { timeout: 60_000 }).toBe('done')
  const png = outputs.filter(item => item.format === 'png')
  expect(png).toHaveLength(1)
  const [output] = png
  expect(output.status).toBe('done')
  const bytes = readFileSync(path.join(job.export_dir, output.name))
  const rgba = await other.evaluate(async base64 => {
    const img = new Image()
    img.src = 'data:image/png;base64,' + base64
    await img.decode()
    const ctx = document.createElement('canvas').getContext('2d')!
    ctx.drawImage(img, img.naturalWidth >> 1, img.naturalHeight >> 1, 1, 1, 0, 0, 1, 1)
    return [...ctx.getImageData(0, 0, 1, 1).data]
  }, bytes.toString('base64'))
  expect({ pj, rgba }).toEqual(red)
  expect(await recorded()).toBe(first)
  await other.close()
})
}
