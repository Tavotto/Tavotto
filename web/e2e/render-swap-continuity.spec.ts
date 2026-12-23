import type { Page, Route } from '@playwright/test'
import { expect, liveElementBox, openElementsTab, test } from './fixtures'

/**
 * Keep the displayed bitmap until its replacement actually loads. The real
 * engine supplies the figure and manifest; the response is forced to the
 * supported raster representation so this small fixture reaches the bitmap
 * path. Only the replacement image's load is held at a controlled gate.
 */
test('raster 参数编辑：新图加载期间保留已显示的图', async ({ app, page }) => {
  test.setTimeout(240_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.addInitScript(() => {
    const proof = window as typeof window & {
      delayed: boolean
      pngs: Record<string, string>
      serial: number
    }
    proof.delayed = false
    proof.pngs = {}
    proof.serial = 0
    const set = Element.prototype.setAttribute
    Element.prototype.setAttribute = function (name, value) {
      if (proof.delayed && this instanceof HTMLImageElement && name === 'src' && value.startsWith('data:image/png;base64,')) {
        const id = String(++proof.serial)
        proof.pngs[id] = value.split(',')[1]
        value = `/__e2e_delayed_png/${id}`
      }
      return set.call(this, name, value)
    }
  })

  let signalRequest!: () => void
  const requestSeen = new Promise<void>((resolve) => { signalRequest = resolve })
  let release!: () => void
  const gate = new Promise<void>((resolve) => { release = resolve })
  await page.route('**/__e2e_delayed_png/*', async (route) => {
    const id = route.request().url().split('/').at(-1)!
    const png = await page.evaluate((key) =>
      (window as typeof window & { pngs: Record<string, string> }).pngs[key], id)
    signalRequest()
    await gate
    await route.fulfill({ status: 200, contentType: 'image/png', body: Buffer.from(png, 'base64') })
  })
  await page.route('**/api/engine/render**', async (route) => {
    const response = await route.fetch({ timeout: 120_000 })
    if (!response.ok()) return route.fulfill({ response })
    const body = await response.json()
    body.preview = { mode: 'raster', reason: 'fallback', svg_bytes: body.preview?.svg_bytes ?? 0, rasterized_artist_count: 0 }
    body.svg = null
    await route.fulfill({ response, json: body })
  })

  const a = await app()
  try {
    await page.goto(a.baseURL)
    const card = page.locator('[data-card="Fig1_kinetics.pdf"]')
    await expect(card).toHaveCount(1, { timeout: 30_000 })
    await card.dblclick()
    const authority = page.locator('[data-authority="ready"]')
    await expect(authority).toHaveCount(1, { timeout: 120_000 })
    await openElementsTab(page)
    const tree = page.locator('[data-tree="elements"]')
    await expect(tree).toHaveCount(1, { timeout: 30_000 })
    const axes = tree.locator('[data-el="axes_0"]')
    if (await axes.getAttribute('aria-expanded') === 'false') {
      await axes.focus()
      await axes.press('ArrowRight')
    }
    const title = tree.locator('[data-el="axes_0.title"]')
    await expect(title).toHaveCount(1)
    await title.click()
    const size = page.locator('[data-inspector-prop="fontsize"]')
    await expect(size).toHaveCount(1)
    const value = Number(await size.inputValue())
    const display = page.locator('[data-display]')
    await expect(display).toHaveCount(1)
    const old = await display.locator('img:not([aria-hidden])').getAttribute('src')
    expect(old).toMatch(/^data:image\/png;base64,/)

    await page.evaluate(() => { (window as typeof window & { delayed: boolean }).delayed = true })
    await size.fill(String(value + 3))
    await size.press('Enter')
    await requestSeen

    // The pending request is deliberately unresolved: the visible element
    // must still be the loaded old image, even with reduced motion enabled.
    const visible = display.locator('img:not([aria-hidden])')
    await expect(visible).toHaveCount(1)
    await expect(visible).toHaveAttribute('src', old!)
    expect(await visible.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true)
    release()
    await expect(visible).not.toHaveAttribute('src', old!, { timeout: 30_000 })
  } finally {
    release()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})

test('重新构建丢失矢量画面：保留上一帧，拒收新几何，重试带回用户的字号', async ({ app, page }) => {
  test.setTimeout(240_000)
  const a = await app()
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(a.baseURL)
  await page.locator('[data-card="Fig1_kinetics.pdf"]').dblclick({ timeout: 30_000 })
  const ready = page.locator('[data-authority="ready"]')
  await expect(ready).toHaveCount(1, { timeout: 120_000 })
  await openElementsTab(page)
  const tree = page.locator('[data-tree="elements"]')
  const axes = tree.locator('[data-el="axes_0"]')
  if (await axes.getAttribute('aria-expanded') === 'false') await axes.press('ArrowRight')
  const title = tree.locator('[data-el="axes_0.title"]')
  await title.click()
  const size = page.locator('[data-inspector-prop="fontsize"]')
  const edited = String(Number(await size.inputValue()) + 3)
  const applied = page.waitForResponse(r => r.url().includes('/api/engine/render') && r.ok() &&
    r.request().postDataJSON().patches.some((p: { gid: string; prop: string; value: number }) =>
      p.gid === 'axes_0.title' && p.prop === 'fontsize' && String(p.value) === edited))
  // Capture the live PNG before the save receipt can legitimately switch the
  // layout to the archived SVG. Hold only the handoff, never fabricate pixels.
  let releaseSave!: () => void
  const save = new Promise<void>(resolve => { releaseSave = resolve })
  let releaseArchive!: () => void
  const archive = new Promise<void>(resolve => { releaseArchive = resolve })
  let waiting = false
  await page.route('**/api/autosave/**', async route => {
    if (route.request().method() === 'PUT') await save
    await route.continue()
  })
  await page.route('**/api/figure-preview**', async route => {
    if (route.request().method() !== 'POST') return route.continue()
    const patches = route.request().postDataJSON().patches
    if (patches.some((p: { gid: string; prop: string; value: number }) =>
      p.gid === 'axes_0.title' && p.prop === 'fontsize' && String(p.value) === edited)) {
      waiting = true
      await archive
    }
    await route.continue()
  })
  try {
    await size.fill(edited)
    await size.press('Enter')
    await applied
    await expect(ready).toHaveCount(1)
    await page.locator('[data-context-back]').click()
    const panel = page.locator('[data-object-id]')
    await expect(panel).toHaveCount(1)
    const display = panel.locator('[data-display]')
    await expect(display).toHaveAttribute('data-display', 'exact')
    const oldKey = await display.getAttribute('data-display-key')
    // The layout view uses a bitmap outside the inline SVG editor.
    const visible = display.locator('img:not([aria-hidden])')
    await expect(visible).toBeVisible()
    await expect.poll(() => visible.evaluate((img: HTMLImageElement) =>
      img.complete && img.naturalWidth > 0 && img.src.startsWith('data:image/png;base64,')),
      { timeout: 30_000 }).toBe(true)
    const previous = await visible.evaluateHandle((img: HTMLImageElement) => ({ img, src: img.src }))
    const holdsPrevious = () => visible.evaluate((img: HTMLImageElement, before) =>
      img === before.img && img.src === before.src && img.complete && img.naturalWidth > 0, previous)
    releaseSave()
    await expect.poll(() => waiting, { timeout: 30_000 }).toBe(true)
    await expect(visible).toBeVisible()
    expect(await holdsPrevious()).toBe(true)

    // Use actual worker output. Only the SVG is removed, after a successful
    // re-render of the same variant, without touching the document or the file.
    let dropped = false
    await page.route('**/api/engine/render**', async route => {
      const response = await route.fetch({ timeout: 120_000 })
      const body = await response.json()
      if (!response.ok() || !body.svg || !body.manifest || body.preview?.mode === 'raster') {
        return route.fulfill({ response })
      }
      dropped = true
      delete body.svg
      await route.fulfill({ response, json: body })
    }, { times: 1 })
    await panel.click({ button: 'right' })
    await page.locator('[data-quick-item="rebuild"]').click()
    await expect.poll(() => dropped, { timeout: 90_000 }).toBe(true)
    await expect(panel.locator('[data-panel-render-live]')).toHaveText('渲染失败')
    await expect(display).toHaveAttribute('data-display', 'fallback')
    await expect(display).toHaveAttribute('data-display-key', oldKey!)
    await expect(visible).toBeVisible()
    expect(await holdsPrevious()).toBe(true)
    releaseArchive()
    await page.getByRole('button', { name: '重试渲染', exact: true }).click()
    await expect(display).toHaveAttribute('data-display', 'exact', { timeout: 90_000 })
    await expect(display).toHaveAttribute('data-display-key', oldKey!)
    await panel.dblclick()
    await expect(ready).toHaveCount(1, { timeout: 30_000 })
    await openElementsTab(page)
    if (await axes.getAttribute('aria-expanded') === 'false') await axes.press('ArrowRight')
    await title.click()
    await expect(size).toHaveValue(edited)
  } finally {
    releaseSave()
    releaseArchive()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})

async function redrawnCurves(
  page: Page,
  baseURL: string,
  afterFirst?: () => Promise<void>,
  interceptRender?: (route: Route) => Promise<void>,
) {
  // 只控制先后次序。等待真引擎时停住页面时钟，避免慢机器先走到读字体超时。
  const now = Date.now()
  await page.clock.install({ time: now })
  // 导航只加载空项目。等素材卡就绪再拦下双击触发的请求，避免拦截首页导航。
  await page.goto(baseURL)
  const card = page.locator('[data-card="Fig1_kinetics.pdf"]')
  await expect(card).toHaveCount(1, { timeout: 30_000 })
  if (interceptRender) await page.route('**/api/engine/render**', interceptRender)
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  let type3 = false
  let slot = ''
  await page.route('**/api/panel-font-facts**', async route => {
    const response = await route.fetch()
    const facts = await response.json()
    type3 = facts.readable && facts.type3 && facts.id === 'Fig1_kinetics.pdf'
    await gate
    await route.fulfill({ response })
  })
  page.on('response', res => {
    const path = new URL(res.url()).pathname
    if (!path.startsWith('/api/autosave/') || res.request().method() !== 'PUT' || !res.ok()) return
    const doc = res.request().postDataJSON()
    const panel = doc.canvases.flatMap((c: { objects: unknown[] }) => c.objects)
      .find((o: { fileId: string }) => o.fileId === 'Fig1_kinetics.pdf')
    if (panel?.overrides?.length) slot = path
  })
  await page.clock.pauseAt(now + 120_000)
  const ready = page.locator('[data-authority="ready"]')
  try {
    await card.dblclick()
    await expect.poll(async () => {
      await page.clock.runFor(32)
      return type3 && await ready.count() === 1
    }, { timeout: 90_000 }).toBe(true)
    await page.clock.runFor(64)
  } finally {
    release()
    await page.clock.resume()
  }
  await afterFirst?.()
  await expect.poll(() => slot, { timeout: 60_000 }).not.toBe('')
  const saved = await page.evaluate(async target => {
    const doc = await (await fetch(target)).json()
    return doc.canvases.flatMap((c: { objects: unknown[] }) => c.objects)
      .find((o: { fileId: string }) => o.fileId === 'Fig1_kinetics.pdf')
  }, slot)
  expect(saved.overrides).toEqual([
    { gid: 'figure', prop: 'frame', value: 'savefig' },
    { gid: 'figure', prop: 'text_box_centering', value: 'glyph' },
  ])
  const curves = async () => {
    await expect(ready).toHaveCount(1, { timeout: 60_000 })
    const svg = page.locator(`[data-element-svg="${saved.id}"] > svg`)
    return Promise.all([0, 1].map(i => svg.locator(`[id="axes_0.lines_${i}"] > path`).getAttribute('d')))
  }
  const before = await curves()
  expect(before.every(d => d?.includes('L'))).toBe(true)
  expect(before[0]).not.toBe(before[1])
  const selector = `[data-object-id="${saved.id}"]`
  return { before, curves, selector, panel: page.locator(selector) }
}

test('首图先于字体结果，自动重画必须落盘并在重开后保持两条曲线', async ({ app, page }) => {
  const { panel, before, curves } = await redrawnCurves(page, (await app()).baseURL)
  await page.reload()
  await expect(panel).toHaveCount(1, { timeout: 60_000 })
  // 重开时，预览 PNG 到达前可能先挂出备用 SVG。只有该面板的命中层表明
  // 已进入图内编辑（同步中或就绪），有 SVG 本身不能替代进入编辑的双击。
  if (await panel.locator('[data-authority]').count() === 0) await panel.dblclick()
  expect(await curves()).toEqual(before)
})

// 只替代壳的事件通道。渲染、保存回执与重开都经过真实后端。
async function installCloseChannel(page: Page) {
  type Shell = Window & { closeWindow: () => void; decisions: string[] }
  await page.addInitScript(() => {
    const callbacks = new Map<number, () => void>()
    const shell = window as unknown as Shell
    shell.decisions = []
    Object.assign(window, {
      __TAVOTTO_REMOTE_ENGINE__: true,
      __TAURI_EVENT_PLUGIN_INTERNALS__: { unregisterListener() {} },
      __TAURI_INTERNALS__: {
        transformCallback(fn: () => void) {
          const id = callbacks.size + 1
          callbacks.set(id, fn)
          return id
        },
        async invoke(command: string, args: { event?: string; handler: number; decision: string }) {
          if (command === 'plugin:event|listen') {
            if (args.event === 'tavotto:close-requested') shell.closeWindow = callbacks.get(args.handler)!
            return args.handler
          }
          if (command === 'resolve_close_request') shell.decisions.push(args.decision)
        },
      },
    })
  })
  const answers = () => page.evaluate(() => (window as unknown as Shell).decisions)
  return { answers, close: () => page.evaluate(() => (window as unknown as Shell).closeWindow()) }
}

test('保存并关闭等到正在重画的那一张也落盘，再答复壳', async ({ app, page }) => {
  test.setTimeout(180_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { answers, close } = await installCloseChannel(page)
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  let trials = 0
  const intercept = async (route: Route) => {
    const patches = route.request().postDataJSON().patches
    if (!patches.some((p: { prop: string }) => p.prop === 'frame')) return route.continue()
    trials++
    const response = await route.fetch({ timeout: 90_000 })
    await gate
    await route.fulfill({ response })
  }
  try {
    const { panel, before, curves } = await redrawnCurves(page, (await app()).baseURL, async () => {
      await expect.poll(() => trials, { timeout: 60_000 }).toBe(1)
      await close()
      const save = page.locator('[data-close-guard="save"]')
      await expect(save).toBeVisible()
      const first = page.waitForResponse(r => r.url().includes('/api/autosave/') &&
        r.request().method() === 'PUT' && r.ok())
      await save.click()
      const put = await first
      expect(await put.finished()).toBeNull()
      const saved = put.request().postDataJSON()
      const original = saved.canvases[0].objects.find((p: { fileId: string }) => p.fileId === 'Fig1_kinetics.pdf')
      expect(original.overrides).toEqual([])
      await expect(page.locator('[data-save-shown="settled"]')).toHaveCount(1)
      expect(await answers()).toEqual(['hold'])
      release()
    }, intercept)
    await expect.poll(answers).toEqual(['hold', 'close'])
    expect(trials).toBe(1)
    await page.reload()
    await expect(panel).toHaveCount(1, { timeout: 60_000 })
    if (await panel.locator('[data-authority]').count() === 0) await panel.dblclick()
    expect(await curves()).toEqual(before)
  } finally {
    release()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})

test('保存并关闭接受刚改过标题的图形快照回执，重开恢复字号和两条曲线', async ({ app, page }) => {
  test.setTimeout(180_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { close, answers } = await installCloseChannel(page)
  const { panel, curves } = await redrawnCurves(page, (await app()).baseURL)
  const clickTitle = async () => {
    const box = await liveElementBox(page, 'axes_0.title')
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2)
  }
  await clickTitle()
  const field = page.locator('[data-inspector-gid="axes_0.title"] [data-inspector-prop="fontsize"]')
  const edited = Number(await field.inputValue()) + 3
  type Edit = { gid: string; prop: string; value: number }
  const changed = (p: Edit) =>
    p.gid === 'axes_0.title' && p.prop === 'fontsize' && p.value === edited
  const updated = page.waitForResponse(r => r.url().includes('/api/engine/render') && r.ok() &&
    r.request().postDataJSON().patches.some(changed))
  let release!: () => void
  const save = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/autosave/**', async route => {
    if (route.request().method() === 'PUT') await save
    await route.continue()
  })
  try {
    // 先让本机自动保存进入队列，再按保存并关闭。两个请求可以包含完全相同的编辑，
    // project_write 对应的项目回执才是重开的依据。
    const local = page.waitForRequest(request => {
      const url = new URL(request.url())
      return url.pathname.startsWith('/api/autosave/') && request.method() === 'PUT' &&
        !url.searchParams.has('project_write') && request.postDataJSON().canvases[0].objects
          .some((p: { fileId: string; overrides?: Edit[] }) =>
            p.fileId === 'Fig1_kinetics.pdf' && p.overrides?.some(changed))
    })
    await field.fill(String(edited))
    await field.press('Enter')
    expect(await (await updated).finished()).toBeNull()
    const before = await curves()
    const queued = await local
    const slot = new URL(queued.url())
    const sameSlot = (url: URL) =>
      url.pathname === slot.pathname && url.searchParams.get('pj') === slot.searchParams.get('pj')
    await close()
    const button = page.locator('[data-close-guard="save"]')
    await expect(button).toBeVisible()
    const written = page.waitForResponse(r => {
      const url = new URL(r.url())
      return sameSlot(url) && r.request().method() === 'PUT' && url.searchParams.has('project_write')
    })
    await button.click()
    release()
    const put = await written
    expect(put.ok()).toBe(true)
    const saved = await put.json()
    expect(saved.project_layout?.state).toBe('saved')
    const proposal = put.request().postDataJSON().canvases[0].objects
      .find((p: { fileId: string }) => p.fileId === 'Fig1_kinetics.pdf')
    expect(proposal.overrides.some(changed)).toBe(true)
    const ref = saved.figure_snapshots[proposal.id]
    expect(ref?.sourceId).toBe(proposal.fileId)
    expect(ref).not.toEqual(proposal.figureSnapshot)
    await expect.poll(answers).toEqual(['hold', 'close'])
    // 重开时只挡住编辑渲染。此时磁盘上的原图不含用户改过的字号，
    // 可见的必须是服务端为已保存的这一版返回的图，且不能借它开启几何操作。
    let resume!: () => void
    const held = new Promise<void>(resolve => { resume = resolve })
    const archived = new Set<string>()
    let pending = false
    await page.route('**/api/figure-preview**', async route => {
      const input = route.request().postDataJSON()
      if (input?.figure_snapshot?.snapshotId !== ref.snapshotId) return route.continue()
      const response = await route.fetch()
      const data = await response.json()
      if (response.ok() && input.patches.some(changed) && data.figure_snapshot?.snapshotId === ref.snapshotId) {
        archived.add(data.svg)
      }
      await route.fulfill({ response })
    })
    await page.route('**/api/engine/render**', async route => {
      if (route.request().postDataJSON()?.patches?.some(changed)) {
        pending = true
        await held
      }
      await route.continue()
    })
    try {
      const reading = page.waitForResponse(r => r.request().method() === 'GET' && sameSlot(new URL(r.url())))
      await page.reload()
      const read = await reading
      expect(read.ok()).toBe(true)
      const restored = (await read.json()).canvases[0].objects.find((p: { id: string }) => p.id === proposal.id)
      expect(restored.overrides).toEqual(proposal.overrides)
      expect(restored.figureSnapshot).toEqual(ref)
      await expect(panel).toHaveCount(1, { timeout: 60_000 })
      if (await panel.locator('[data-authority]').count() === 0) await panel.dblclick()
      await expect.poll(() => pending, { timeout: 30_000 }).toBe(true)
      await expect(panel.locator('[data-authority="syncing"]')).toHaveCount(1)
      const visible = panel.locator('[data-display] img:not([aria-hidden])')
      await expect(visible).toBeVisible({ timeout: 15_000 })
      const svg = await visible.evaluate(async (el: HTMLImageElement) => {
        await el.decode()
        if (!el.currentSrc.startsWith('blob:')) return null
        return (await fetch(el.currentSrc)).text()
      })
      expect(svg).toBeTruthy()
      expect(archived.has(svg!)).toBe(true)
      await expect(panel.locator('[data-element-svg]')).toHaveCount(0)
    } finally {
      resume()
    }
    expect(await curves()).toEqual(before)
    await clickTitle()
    await expect(field).toHaveValue(String(edited))
  } finally {
    release()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})

test('按下标题后收到自动重画，松开没拖动时仍保存同一张图', async ({ app, page }) => {
  test.setTimeout(180_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  let trials = 0
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  const intercept = async (route: Route) => {
    const patches = route.request().postDataJSON().patches
    if (!patches.some((p: { prop: string }) => p.prop === 'frame')) return route.continue()
    const response = await route.fetch({ timeout: 90_000 })
    trials++
    await gate
    await route.fulfill({ response })
  }
  const field = page.locator('[data-inspector-gid="axes_0.title"] [data-inspector-prop="fontsize"]')
  try {
    const { panel, before, curves } = await redrawnCurves(page, (await app()).baseURL, async () => {
      await expect.poll(() => trials, { timeout: 60_000 }).toBe(1)
      const box = await page.locator('[data-element-svg] [id="axes_0.title"]').boundingBox()
      expect(box).toBeTruthy()
      await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2)
      await page.mouse.down()
      try {
        await expect(field).toBeVisible()
        const delivered = page.waitForResponse(r => r.url().includes('/api/engine/render') && r.ok())
        release()
        expect(await (await delivered).finished()).toBeNull()
        await page.evaluate(() => new Promise<void>(resolve =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
        await expect(field).toBeVisible()
      } finally {
        await page.mouse.up()
      }
    }, intercept)
    expect(trials).toBe(1)
    await expect(field).toBeVisible()
    await page.reload()
    await expect(panel).toHaveCount(1, { timeout: 60_000 })
    if (await panel.locator('[data-authority]').count() === 0) await panel.dblclick()
    expect(await curves()).toEqual(before)
  } finally {
    release()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})

test('重开双击时第二次按下与松开之间换成 PNG，仍能进入图内编辑', async ({ app, page }) => {
  const { selector, panel, before, curves } = await redrawnCurves(page, (await app()).baseURL)
  // 真实的两份预览，只控制交接时机。等请求已完成再按，松开前确认绘图节点真的换掉。
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  let loaded = false
  await page.route('**/api/engine/preview_png**', async route => {
    const response = await route.fetch({ timeout: 60_000 })
    loaded = response.ok()
    await gate
    await route.fulfill({ response })
  })
  try {
    await page.reload()
    await expect.poll(() => loaded, { timeout: 60_000 }).toBe(true)
    const svg = panel.locator('[data-element-svg] > svg')
    await expect(svg).toHaveCount(1)
    await expect(panel.locator('[data-authority]')).toHaveCount(0)
    const box = await liveElementBox(page, { selector })
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2)
    await page.mouse.down({ clickCount: 2 })
    try {
      release()
      await expect(svg).toHaveCount(0)
      await expect(panel.locator('img:not([aria-hidden])')).toBeVisible()
    } finally {
      await page.mouse.up({ clickCount: 2 })
    }
    await expect(panel.locator('[data-authority="ready"]')).toHaveCount(1)
    expect(await curves()).toEqual(before)
  } finally {
    release()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})
