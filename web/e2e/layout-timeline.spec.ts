import path from 'node:path'
import { expect, test } from './fixtures'
import { tabKey } from './keyboardNavigation'
import { saveFigureAfter } from './reopenSavedFigure'

/**
 * 排版时间线（ADR 0101）的真浏览器闭环：
 *
 *   编辑 → 等自动节点 → 用 ⌥⌘S 命名「投稿前」→ 在「命名」视图里找到它 → 继续改 →
 *   打开预览对话框（画布不动、默认焦点在「关闭」、并排对比）→ 在对话框里恢复 →
 *   时间线里出现「恢复前」节点 → 用它恢复回来 → ⌘Z。
 *
 * jsdom 那一侧（`VersionDialog.test.tsx`）看得见「调了哪个接口」，看不见三件只有
 * 真浏览器 + 真后端才回答得了的事：节点真的落了盘、拍的缩略图真的合成得出来并且
 * 挂得上（canvas 编码 / 不被 taint）、预览对话框后面的画布真的没有被改。
 *
 * 自动节点的间隔用 `__TAVOTTO_TIMELINE_TIMING__` **注入**调小，产品默认值
 * （15 s 停顿 / 2 分钟间隔）一个字不改。
 */

const SHOTS = process.env.TAVOTTO_E2E_SHOTS

type Page = import('@playwright/test').Page
type Locator = import('@playwright/test').Locator

/**
 * 定位一律认 `data-*` 钩子，不认译文 / 可达名 / role / first()（web/AGENTS.md）；
 * 指代单例的先断言**恰好一个**再用——匹配到两个时 Playwright 的严格模式会报错，
 * 但 0 个时 `click()` 只会干等到超时，报出来的原因看不出是钩子没了。
 * 按文字找的只有**用户自己敲进去的内容**（画布上的「甲版标注」、节点名「投稿前」）：
 * 它们是被断言的数据本身，不是界面文案，换语言不变。
 */
async function only(loc: Locator, timeout?: number): Promise<Locator> {
  await expect(loc).toHaveCount(1, timeout ? { timeout } : undefined)
  return loc
}

/** 单个按钮稳定不代表展开行下面的控件也稳定；只等有限动效，不等进度脉冲。 */
async function settleInspectorMotion(page: Page) {
  await (await only(page.locator('[data-inspector-panel]'))).evaluate(async (root) => {
    const finite = root.getAnimations({ subtree: true }).filter((a) =>
      Number.isFinite(a.effect?.getComputedTiming().iterations ?? Infinity),
    )
    await Promise.all(finite.map((a) => a.finished.catch(() => undefined)))
  })
}

/** 素材卡上画布（画布上只有这一张 = 单图编辑），再退出图内编辑（出口按钮只在图内编辑时有） */
async function placeFigureAndBack(page: Page) {
  await (await only(page.locator('[data-card="Fig1_kinetics.pdf"]'), 30_000)).dblclick()
  await (await only(page.locator('[data-context-back]'))).click()
}

/**
 * 进单图编辑后后台自动重画 Type 3 的 PDF 原件会多发一次「带 `figure.frame = savefig` 覆盖」的试画渲染，
 * 成功后再给面板写一条覆盖（体验报告 v3.1 2A）。这些用例量的是「首次渲染那一次」的时序与属性页版面，
 * 并且数渲染请求：试画不是它们要扣住的那一次，让它失败（引擎渲染失败 = 保留原件，面板不变）就回到它们原本的前提。
 * 自动重画本身与「属性页不出现 1 项已修改」由 `single-figure-font-redraw.spec.ts` 看护。
 */
const isRedrawProbe = (route: import('@playwright/test').Route) => (route.request().postData() ?? '').includes('"savefig"')

/** 画布上的文字对象（不含时间线预览里画的那一份） */
const canvasText = (page: Page, text: string) =>
  page.locator('[data-canvas-stage]').getByText(text, { exact: true })

/**
 * ⌥⌘S 命名当下：顶部就地小框出现并聚焦（不开抽屉）；回车存完小框关闭
 */
async function nameNow(page: Page, name: string) {
  await page.keyboard.press('ControlOrMeta+Alt+S')
  const quick = await only(page.locator('[data-timeline-quick-name-input]'))
  await expect(quick).toBeFocused()
  await quick.fill(name)
  await quick.press('Enter')
  await expect(quick).toHaveCount(0)
}

/** 保存后通过同一项目的版本读取端点核对落盘内容，不只看发出的 POST。 */
async function nameAndReadNow(page: Page, name: string): Promise<{
  page: { w: number; h: number }
  objects: Record<string, unknown>[]
}> {
  const saving = page.waitForResponse((response) => {
    const request = response.request()
    return request.method() === 'POST' && new URL(request.url()).pathname.startsWith('/api/versions/') &&
      request.postDataJSON()?.name === name
  })
  await nameNow(page, name)
  const response = await saving
  expect(response.ok()).toBe(true)
  const result = await response.json()
  expect(typeof result.version?.id).toBe('string')
  const url = new URL(response.url())
  url.pathname += `/${encodeURIComponent(result.version.id)}`
  const saved = await page.request.get(url.toString())
  expect(saved.ok()).toBe(true)
  return (await saved.json()).doc
}

/** 窄栏仍容得下完整恢复按钮，且键盘动作确实改变保存的面板几何。 */
async function checkPanelRestoreActions(page: Page) {
  const inspector = await only(page.locator('[data-inspector-panel]'))
  const aspect = await only(inspector.locator('[data-panel-restore="aspect"]'))
  const size = await only(inspector.locator('[data-panel-restore="size"]'))
  await expect(inspector.locator('[data-panel-restore]')).toHaveCount(2)
  for (const button of [aspect, size]) {
    await expect(button).toBeVisible()
    await expect(button).toBeEnabled()
    await button.scrollIntoViewIfNeeded()
  }
  const layout = await inspector.evaluate((root) => {
    const panel = root.getBoundingClientRect()
    const buttons = [...root.querySelectorAll<HTMLElement>('[data-panel-restore]')].map((el) => {
      const r = el.getBoundingClientRect()
      const inside = (box: DOMRect) => box.left >= r.left - 1 && box.right <= r.right + 1 &&
        box.top >= r.top - 1 && box.bottom <= r.bottom + 1
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
      let textFits = true
      for (let text = walker.nextNode(); text; text = walker.nextNode()) {
        if (!text.textContent?.trim()) continue
        const range = document.createRange()
        range.selectNodeContents(text)
        if ([...range.getClientRects()].some((box) => !inside(box))) textFits = false
      }
      // 在中点与四边中点核真实命中；不拿圆角外面的矩形角点作假反例。
      const points = [
        [r.left + r.width / 2, r.top + r.height / 2],
        [r.left + 2, r.top + r.height / 2], [r.right - 2, r.top + r.height / 2],
        [r.left + r.width / 2, r.top + 2], [r.left + r.width / 2, r.bottom - 2],
      ]
      return {
        mode: el.dataset.panelRestore,
        x: r.x, y: r.y, w: r.width, h: r.height,
        inPanel: r.left >= panel.left && r.right <= panel.right && r.top >= panel.top && r.bottom <= panel.bottom,
        textFits,
        hittable: points.every(([x, y]) => el.contains(document.elementFromPoint(x, y))),
        tabIndex: el.tabIndex,
      }
    })
    return buttons
  })
  expect(layout.map((button) => button.mode)).toEqual(['aspect', 'size'])
  for (const button of layout) {
    expect(button.inPanel, JSON.stringify(layout)).toBe(true)
    expect(button.textFits, JSON.stringify(layout)).toBe(true)
    expect(button.hittable, JSON.stringify(layout)).toBe(true)
    expect(button.tabIndex).toBeGreaterThanOrEqual(0)
  }
  const [a, b] = layout
  const overlaps = Math.min(a.x + a.w, b.x + b.w) > Math.max(a.x, b.x) &&
    Math.min(a.y + a.h, b.y + b.h) > Math.max(a.y, b.y)
  expect(overlaps, JSON.stringify(layout)).toBe(false)

  // 先把两个恢复动作的非空前提摆出来：把图的宽高比弄歪。单图编辑里拖图的边 / 角改的是画布留白 / 图幅（ADR 0161），
  // 选区缩放手柄不再画，所以走属性栏：解开宽高比锁，再把 W 改宽（只改宽、高不跟）。
  const lock = await only(inspector.locator('[data-panel-aspect-lock]'))
  if ((await lock.getAttribute('aria-pressed')) === 'true') await lock.click()
  await expect(lock).toHaveAttribute('aria-pressed', 'false')
  const wField = await only(inspector.locator('[data-inspector-prop="panel.w"]'))
  const w0 = Number.parseFloat((await wField.inputValue()).replace(/[^\d.]/g, ''))
  await wField.fill(String(Math.round((w0 + 12) * 10) / 10))
  await wField.press('Enter')
  const distorted = await nameAndReadNow(page, 'restore-before')
  expect(distorted.objects).toHaveLength(1)
  const before = distorted.objects[0]
  expect(before.type).toBe('panel')
  expect(before.crop).toBeUndefined()
  expect(before.rotation ?? 0).toBe(0)
  const nw = Number(before.nativeW)
  const nh = Number(before.nativeH)
  expect(Math.abs(Number(before.w) / Number(before.h) - nw / nh)).toBeGreaterThan(0.05)
  expect(Math.abs(Number(before.w) - nw)).toBeGreaterThan(1)

  // focus 只设 Tab 流的起点，目标按钮必须由真正的键盘导航到达并执行。
  await size.focus()
  await page.keyboard.press(`Shift+${tabKey()}`)
  await expect(aspect).toBeFocused()
  await page.keyboard.press('Enter')
  const aspectDoc = await nameAndReadNow(page, 'restore-aspect')
  expect(aspectDoc.objects).toHaveLength(1)
  const restoredAspect = aspectDoc.objects[0]
  expect(restoredAspect.id).toBe(before.id)
  expect(Number(restoredAspect.w)).toBeCloseTo(Number(before.w), 8)
  expect(Number(restoredAspect.h)).toBeCloseTo(Number(before.w) * nh / nw, 8)
  expect(Math.abs(Number(restoredAspect.w) - nw)).toBeGreaterThan(1)

  await aspect.focus()
  await page.keyboard.press(tabKey())
  await expect(size).toBeFocused()
  await page.keyboard.press('Enter')
  const sizeDoc = await nameAndReadNow(page, 'restore-size')
  expect(sizeDoc.objects).toHaveLength(1)
  const restoredSize = sizeDoc.objects[0]
  expect(restoredSize.id).toBe(before.id)
  expect(Number(restoredSize.w)).toBeCloseTo(nw, 8)
  expect(Number(restoredSize.h)).toBeCloseTo(nh, 8)
  console.log(`inspector-restore-actions ${JSON.stringify({ layout, before, restoredAspect, restoredSize })}`)
}

async function addText(page: Page, text: string, x: number, y: number) {
  await (await only(page.locator('[data-tool="text"]'))).click()
  await (await only(page.locator('[data-canvas-stage]'))).click({ position: { x, y } })
  await page.keyboard.type(text)
  await page.keyboard.press('Escape')
  await expect(canvasText(page, text)).toBeVisible()
}

/**
 * 预览对话框里「怎么看」的分段控件，与**实际画出来的**是不是同一个模式。
 *
 * 实际模式从内容推，不从控件读（从控件读就是自己验自己）：两格画框 = 并排，有当前描边 =
 * 叠加，否则 = 这一刻。然后两条都要对上：`aria-checked` 那一格就是它；选中底（滑动的
 * `data-segmented-thumb`）落定之后的中心落在那一格里——高亮停在别的格上时，用户看到的
 * 「选中了哪个」与画面不一致。
 */
async function expectViewMatches(preview: Locator) {
  const shown = async () => {
    const frames = await preview.locator('[data-timeline-frame]').count()
    if (frames === 2) return 'side'
    if (await preview.locator('[data-timeline-overlay-current]').count()) return 'overlay'
    return 'moment'
  }
  const mode = await shown()
  const group = preview.locator('[data-timeline-view]')
  // aria-checked 在这里是被断言的**状态**，不是定位手段：先按 data-value 找到那一格
  await expect(await only(group.locator(`[data-value="${mode}"]`))).toHaveAttribute('aria-checked', 'true')
  await expect(group.locator('[data-value][aria-checked="true"]')).toHaveCount(1)
  await expect
    .poll(async () => {
      const thumb = await group.locator('[data-segmented-thumb]').boundingBox()
      const cell = await group.locator(`[data-value="${mode}"]`).boundingBox()
      if (!thumb || !cell) return 'missing'
      const cx = thumb.x + thumb.width / 2
      return cx >= cell.x && cx <= cell.x + cell.width ? 'aligned' : `thumb@${Math.round(cx)} cell@${Math.round(cell.x)}`
    })
    .toBe('aligned')
  return mode
}

test('排版时间线：自动节点 → 命名 → 预览不改排版 → 恢复 → 用「恢复前」恢复回来', async ({
  app,
  page,
}) => {
  test.setTimeout(240_000)
  await page.addInitScript(() => {
    ;(window as unknown as Record<string, unknown>).__TAVOTTO_TIMELINE_TIMING__ = {
      debounceMs: 300,
      minGapMs: 800,
    }
    // 缩略图合成的诊断：每个面板走了哪条图源、画没画上（`lib/timelineThumb` 的 trace）
    ;(window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__ = []
  })
  const a = await app()
  await page.goto(a.baseURL)

  // 面板上画布，回到排版
  await placeFigureAndBack(page)
  await addText(page, '甲版标注', 420, 240)

  // ── 右栏「时间线」页签打开时间线（顶栏时钟钮已并入，审计 A2）；等第一个自动节点 ──
  await expect(page.locator('[data-timeline-button]')).toHaveCount(0)
  await (await only(page.locator('[data-inspector-tab="timeline"]'))).click()
  const drawer = await only(page.locator('[data-timeline-panel]'))
  await expect(drawer).toBeVisible()
  const nodes = drawer.locator('[data-timeline-node]')
  await expect.poll(() => nodes.count(), { timeout: 30_000 }).toBeGreaterThan(0)
  await expect(drawer.locator('[data-timeline-kind="auto"]')).not.toHaveCount(0)

  // ── ⌥⌘S 命名「投稿前」：就地小框，不打开抽屉 ──────────────────────
  await (await only(page.locator('[data-inspector-tab="properties"]'))).click() // 先收起时间线：命名不该依赖它先开着
  await expect(drawer).toHaveCount(0)
  await page.keyboard.press('ControlOrMeta+Alt+S')
  const quick = await only(page.locator('[data-timeline-quick-name-input]'))
  await expect(quick).toBeFocused()
  await expect(drawer).toHaveCount(0)
  // 小框在视口里，不出屏
  const box = await only(page.locator('[data-timeline-quick-name]'))
  const bb = (await box.boundingBox())!
  const vp = page.viewportSize()!
  expect(bb.x).toBeGreaterThanOrEqual(0)
  expect(bb.x + bb.width).toBeLessThanOrEqual(vp.width)
  await quick.fill('投稿前')
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'timeline-quick-name.png') })
  await quick.press('Enter')
  await expect(box).toHaveCount(0)
  // Esc 关闭、点外面关闭
  await page.keyboard.press('ControlOrMeta+Alt+S')
  await expect(page.locator('[data-timeline-quick-name-input]')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(box).toHaveCount(0)
  // 命名框紧贴顶栏「命名排版」按钮下沿弹出（界面精简提案第 9 条）；侧栏开合不影响它的落点
  const keepButton = await only(page.locator('[data-keep-version]'))
  const expectUnderButton = async () => {
    await page.keyboard.press('ControlOrMeta+Alt+S')
    const q = await only(page.locator('[data-timeline-quick-name]'))
    await expect(page.locator('[data-timeline-quick-name-input]')).toBeFocused()
    let previous = ''
    await expect
      .poll(async () => {
        const kb = (await keepButton.boundingBox())!
        // 量弹层的面（`[data-popover]`），不是里面带内边距的命名框本体
        const qb = (await q.locator('xpath=ancestor::*[@data-popover][1]').boundingBox())!
        const current = JSON.stringify([kb, qb])
        const settled = current === previous
        previous = current
        if (!settled) return Infinity
        // 弹层在按钮下方（不盖住按钮）、左缘与按钮左缘对齐（弹层动画落定后 ≤ 2px）
        return qb.y >= kb.y + kb.height - 1 ? Math.abs(qb.x - kb.x) : Infinity
      })
      .toBeLessThanOrEqual(2)
    await page.keyboard.press('Escape')
    await expect(q).toHaveCount(0)
  }
  const leftOpen = page.locator('[data-rail][aria-expanded="true"]')
  const inspectorClose = page.locator('[data-inspector-close]')
  // 只开左栏：收起属性栏
  if ((await leftOpen.count()) === 0) await (await only(page.locator('[data-rail="elements"]'))).click()
  await expect(leftOpen.first()).toBeVisible()
  if ((await inspectorClose.count()) > 0) await inspectorClose.click()
  await expect(inspectorClose).toHaveCount(0)
  await expectUnderButton()
  // 只开属性栏：选中文字打开属性栏，收起左栏
  await page.keyboard.press('Escape') // 先取消选择，再点文字才会重新打开属性栏
  await canvasText(page, '甲版标注').click()
  await expect(inspectorClose).toHaveCount(1)
  await leftOpen.first().click()
  await expect(leftOpen).toHaveCount(0)
  await expectUnderButton()
  // 抽屉里的按钮照旧：点开展开，Esc 只收输入
  await page.locator('[data-inspector-tab="timeline"]').click()
  await expect(drawer).toBeVisible()
  await (await only(drawer.locator('[data-timeline-name-open]'))).click()
  const again = await only(drawer.locator('[data-timeline-name-input]'))
  await expect(again).toBeFocused()
  await again.press('Escape')
  await expect(again).toHaveCount(0)
  await expect(drawer).toBeVisible()
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'timeline-name-collapsed.png') })

  // ── 「命名」视图里找得到它（抽屉一直开着）──────────────────────────
  await (await only(drawer.locator('[data-timeline-filter="all"]'))).click()
  // 命名节点只有这一个；名字是用户起的，按名字核对的是数据，不是定位
  const named = await only(drawer.locator('[data-timeline-node][data-timeline-named]'))
  await expect(named.locator('[data-timeline-name]')).toHaveText('投稿前')
  await expect(named).toBeVisible()
  // 命名视图里只有命名节点
  await expect(drawer.locator('[data-timeline-node]:not([data-timeline-named])')).toHaveCount(0)
  // 缩略图是拍那一刻在浏览器里合成、单独 PUT 上去的：真浏览器里它得挂得上
  await expect(named.locator('img[data-timeline-thumb]')).toBeVisible({ timeout: 30_000 })
  // 不只是「挂上了一张图」：图里真的画进了面板（不是一张白纸）。数深色像素——
  // 白底 + 文字几个像素远不到这个量，面板那条曲线与坐标轴才到得了
  const inked = await named.locator('img[data-timeline-thumb]').evaluate(async (img: HTMLImageElement) => {
    await img.decode().catch(() => {})
    if (!img.naturalWidth) return -1
    const c = document.createElement('canvas')
    c.width = img.naturalWidth
    c.height = img.naturalHeight
    const ctx = c.getContext('2d')!
    ctx.drawImage(img, 0, 0)
    const px = ctx.getImageData(0, 0, c.width, c.height).data
    let dark = 0
    for (let i = 0; i < px.length; i += 4) if (px[i] + px[i + 1] + px[i + 2] < 600) dark++
    return dark
  })
  // 没画上面板时，把每次合成走了哪条图源带进失败信息（Windows 的 WebKit 上量到过只剩文字）
  const thumbTrace = await page.evaluate(
    () => (window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__,
  )
  expect(inked, JSON.stringify(thumbTrace)).toBeGreaterThan(200)
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'timeline-named-view.png') })

  // ── 继续改：再加一段文字 ───────────────────────────────────────────
  await page.locator('[data-inspector-tab="properties"]').click() // 收起时间线，腾出画布
  await expect(drawer).toHaveCount(0)
  await addText(page, '乙版标注', 420, 320)
  await expect(canvasText(page, '甲版标注')).toBeVisible()

  // ── 预览「投稿前」：模态对话框，画布一个字都不动 ────────────────────
  await page.keyboard.press('ControlOrMeta+Shift+H')
  await expect(drawer).toBeVisible()
  await (await only(drawer.locator('[data-timeline-filter="all"]'))).click()
  // 点一行弹出对比小卡片：左「那一刻」右「现在」自动并排；卡片角上的「放大查看」才开模态
  await (await only(named.locator('[data-timeline-row]'))).click()
  const card = await only(page.locator('[data-timeline-card]'))
  await expect(card.locator('[data-timeline-card-frame="moment"]')).toBeVisible()
  await expect(card.locator('[data-timeline-card-frame="current"]')).toBeVisible()
  // 那一刻只有甲；当前（甲 + 乙）那一格里才有乙
  const momentFrame = card.locator('[data-timeline-card-frame="moment"]')
  const currentFrame = card.locator('[data-timeline-card-frame="current"]')
  await expect(momentFrame.getByText('甲版标注', { exact: true })).toHaveCount(1)
  await expect(momentFrame.getByText('乙版标注', { exact: true })).toHaveCount(0)
  await expect(currentFrame.getByText('乙版标注', { exact: true })).toHaveCount(1)
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'timeline-compare-card.png') })
  await (await only(card.locator('[data-timeline-card-enlarge]'))).click()
  const preview = await only(page.locator('[data-dialog="timeline-preview"]'))
  await expect(preview).toBeVisible()
  await expect(preview).toContainText('投稿前')
  // 默认焦点在对话框容器上：回车不会误触恢复（页脚只有「恢复到这里」，关闭是右上角 ×）
  await expect(preview).toBeFocused()
  // 对话框里是那一刻：有甲、没有乙
  await expect(preview.getByText('甲版标注', { exact: true })).toBeVisible()
  await expect(preview.getByText('乙版标注', { exact: true })).toHaveCount(0)
  // 遮罩后面的真画布原样：乙还在
  await expect(canvasText(page, '乙版标注')).toHaveCount(1)
  expect(await expectViewMatches(preview)).toBe('moment')
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'timeline-preview-dialog.png') })
  // 与当前对比：并排时两格，当前那一格里有乙
  await (await only(preview.locator('[data-timeline-view] [data-value="side"]'))).click()
  await expect(preview.getByText('乙版标注', { exact: true })).toBeVisible()
  expect(await expectViewMatches(preview)).toBe('side')
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'timeline-preview-side.png') })
  await (await only(preview.locator('[data-timeline-view] [data-value="overlay"]'))).click()
  await expect(preview.locator('[data-timeline-overlay-current]')).toHaveCount(1)
  expect(await expectViewMatches(preview)).toBe('overlay')
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'timeline-preview-overlay.png') })
  await expect(canvasText(page, '乙版标注')).toHaveCount(1)

  // ── 在对话框里恢复 ──────────────────────────────────────────────────
  await (await only(preview.locator('[data-timeline-preview-restore]'))).click()
  await expect(preview).toHaveCount(0)
  await expect(canvasText(page, '乙版标注')).toHaveCount(0)
  await expect(canvasText(page, '甲版标注')).toBeVisible()

  // ── 时间线里出现「恢复前」节点；用它恢复回来 ──────────────────────
  await (await only(drawer.locator('[data-timeline-filter="named"]'))).click()
  const before = drawer.locator('[data-timeline-node]', {
    has: page.locator('[data-timeline-moment="before_restore"]'),
  })
  await expect(before).toHaveCount(1, { timeout: 15_000 })
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'timeline-before-restore.png') })
  await (await only(before.locator('[data-timeline-row]'))).click()
  await (await only(page.locator('[data-timeline-card-enlarge]'))).click()
  await expect(preview).toBeVisible()
  await expect(preview.getByText('乙版标注', { exact: true })).toBeVisible()
  await (await only(preview.locator('[data-timeline-preview-restore]'))).click()
  await expect(canvasText(page, '乙版标注')).toBeVisible()
  // 状态条说了「已恢复」：认消息键，不认译文
  await expect(await only(page.locator('[data-status-live]'))).toHaveAttribute(
    'data-status-key',
    'versions.restored',
  )

  // 恢复是一条历史：⌘Z 一步退回
  await page.keyboard.press('Escape') // 焦点离开抽屉里的按钮，交还全局快捷键
  await page.locator('[data-canvas-stage]').click({ position: { x: 40, y: 40 } })
  await page.keyboard.press('ControlOrMeta+z')
  await expect(canvasText(page, '乙版标注')).toHaveCount(0)

  // ── 重开（启动时恢复上次的项目）：时间线里多一个「打开项目」节点 ──────────
  // Workspace 挂上、文档恢复完之后才打这个点；在 projectStore 里打的那一下发生在
  // 时间线开始跑之前，是空的（Codex #679 P2）
  // 重开前先改一处：内容与上一个关键时刻相同的「打开」不记（#1575，用户 2026-10-31 拍板），
  // 撤销后的内容正好等于第二次恢复前那一条
  await addText(page, '丙版标注', 420, 400)
  await expect(await only(page.locator('[data-topbar] [data-save-state]'))).toBeVisible()
  await page.waitForTimeout(1500) // 让撤销之后那次自动保存落盘
  await page.reload()
  await expect(canvasText(page, '甲版标注')).toBeVisible({ timeout: 30_000 })
  await expect(canvasText(page, '丙版标注')).toBeVisible()
  await page.keyboard.press('ControlOrMeta+Shift+H')
  await expect(drawer).toBeVisible()
  // 这次重开一定有一个「打开」（画布上有内容）。第一次启动那一次画布还是空的：空白排版的「打开」不再打
  // （ADR 0211 第一期 4，不在用户项目里留只有空节点的 .vx）；只有当时用户的第一笔已经先于工作台就位落下时它才在，
  // 所以那一条不计数
  await expect
    .poll(() => drawer.locator('[data-timeline-moment="open"]').count(), { timeout: 15_000 })
    .toBeGreaterThanOrEqual(1)
})

test('两张不透明、内容相同的面板完全重叠：上层不被误判成「白画了」（缩略图合成，Codex #679）', async ({
  app,
  page,
}) => {
  await page.addInitScript(() => {
    ;(window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__ = []
  })
  const a = await app()
  await page.goto(a.baseURL)
  // 放一张图，⌘D 复制一张（副本偏移 4 mm），再用方向键推回原位（每下 0.5 mm）：两张完全重叠
  await placeFigureAndBack(page)
  await page.keyboard.press('ControlOrMeta+d')
  for (let i = 0; i < 8; i++) await page.keyboard.press('ArrowLeft')
  for (let i = 0; i < 8; i++) await page.keyboard.press('ArrowUp')
  const panels = page.locator('[data-canvas-stage] [data-object-id^="p_"]')
  await expect(panels).toHaveCount(2)
  await expect
    .poll(async () => {
      const [b0, b1] = await Promise.all((await panels.all()).map((p) => p.boundingBox()))
      return JSON.stringify(b0) === JSON.stringify(b1)
    })
    .toBe(true) // 前提：真的完全重叠（判据的主语）
  // 存一个命名节点：合成它的缩略图
  await nameNow(page, '重叠')
  // 每一次面板合成都画上了（没有一步是 blank——上层画上去主画布不变，旧判据会判成白画）
  await expect
    .poll(async () => {
      const t = (await page.evaluate(
        () => (window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__,
      )) as { steps?: string[] }[]
      return t.filter((e) => e.steps).length >= 2 ? JSON.stringify(t) : 'pending'
    })
    .not.toBe('pending')
  const trace = (await page.evaluate(
    () => (window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__,
  )) as { panel: string; steps?: string[] }[]
  const composed = trace.filter((e) => e.steps)
  expect(composed.length, JSON.stringify(trace)).toBeGreaterThanOrEqual(2)
  for (const e of composed) {
    expect(e.steps!.some((st) => st.endsWith(':blank')), JSON.stringify(trace)).toBe(false)
    expect(e.steps!.at(-1), JSON.stringify(trace)).toMatch(/:ok$/)
  }
})

test('带 overrides 的面板：归档前直接画编辑后的 SVG，归档后画同一版快照（Codex #679）', async ({
  app,
  page,
}) => {
  test.setTimeout(240_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.addInitScript(() => {
    ;(window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__ = []
  })
  const a = await app()
  await page.goto(a.baseURL)
  // 进图内编辑，给图例第一项改个字号：面板从此带着 overrides，renderStore 里是带改动的 SVG
  await (await only(page.locator('[data-card="Fig1_kinetics.pdf"]'), 30_000)).dblclick()
  const ready = page.locator('[data-authority="ready"]')
  await expect(await only(ready, 60_000)).toBeVisible()
  const gid = 'axes_0.legend.texts_0'
  const legend = await only(page.locator(`[data-element-svg] svg [id="${gid}"]`), 60_000)
  // Windows WebKit 偶尔不给 SVG 组返回自动化层的边界框。按画布使用的视口坐标实点图例。
  const center = () => legend.evaluate((node) => {
    const { x, y, width, height } = node.getBoundingClientRect()
    return width > 0 && height > 0 ? { x: x + width / 2, y: y + height / 2 } : null
  })
  let point: Awaited<ReturnType<typeof center>>
  await expect.poll(async () => (point = await center())).not.toBeNull()
  await page.mouse.click(point!.x, point!.y)
  // 右栏属性页的字号（`data-inspector-prop="fontsize"`；浮动栏里那份是 sizePt）
  const size = await only(page.locator('[data-inspector-prop="fontsize"]'))
  const was = Number(await size.inputValue())
  const patch = { gid, prop: 'fontsize', value: was + 3 }
  const trace = () => page.evaluate(() =>
    (window as unknown as { __TAVOTTO_THUMB_TRACE__: { panel: string; steps?: string[] }[] }).__TAVOTTO_THUMB_TRACE__,
  )
  const clear = () => page.evaluate(() => {
    ;(window as unknown as { __TAVOTTO_THUMB_TRACE__: unknown[] }).__TAVOTTO_THUMB_TRACE__.length = 0
  })

  // 自动保存把归档引用写回面板后，缩略图必须改用那份归档。只挡住保存请求，
  // 让第一份命名版本确定在回执之前取图，不赌机器速度。离开这个窗口后照常保存。
  const slot = /\/api\/autosave\/[^/?]+(?:\?.*)?$/
  let release!: () => void
  const gate = new Promise<void>((done) => { release = done })
  const hold = async (route: import('@playwright/test').Route) => {
    if (route.request().method() === 'PUT') await gate
    await route.continue()
  }
  await page.route(slot, hold)
  const saved = await saveFigureAfter(page, 'Fig1_kinetics.pdf', async () => {
    try {
      // 先等这次改字号的响应，再看 ready，避免把上一次就绪误当成这一版。
      const [render] = await Promise.all([
        page.waitForResponse((res) => {
          if (new URL(res.url()).pathname !== '/api/engine/render' || res.request().method() !== 'POST') return false
          const input = res.request().postDataJSON()
          return input.id === 'Fig1_kinetics.pdf' && input.patches.some((p: typeof patch) =>
            p.gid === gid && p.prop === patch.prop && p.value === patch.value,
          )
        }, { timeout: 60_000 }),
        size.fill(String(patch.value)).then(() => size.press('Enter')),
      ])
      expect(render.ok()).toBe(true)
      await expect(await only(ready, 60_000)).toBeVisible()
      await (await only(page.locator('[data-context-back]'))).click()
      await clear()
      const first = await nameAndReadNow(page, '改过字号')
      expect(first.objects).toHaveLength(1)
      expect(first.objects[0].overrides).toContainEqual(patch)
      expect(first.objects[0].figureSnapshot).toBeUndefined()
      // 带改动的 SVG 本身必须解码、画出非空像素。任何回退到素材图都失败。
      await expect.poll(trace, { timeout: 30_000 }).toContainEqual({ panel: first.objects[0].id, steps: ['svg:ok'] })
      for (const e of await trace()) expect(e.steps).toEqual(['svg:ok'])
    } finally {
      release()
      // 放行后不移除这个路由。移除会替仍在等待的处理器放行一次，和它自己的 continue 冲突。
      // 后续写入直接通过已兑现的 gate，用例结束后随 page 一并清理。
    }
  })

  await clear()
  // 两条位图路径（归档 PNG / 素材 URL）都会记成 url:ok。只核 HTTP 200 不能排除
  // 收到了正确的归档，却画了未编辑的素材图。保留实际传给缩略图画布的图源以核对字节。
  const drawn = await page.evaluateHandle(() => {
    // 记录画布真正收到的位图，把它与解码器输入的 Blob 配对。空跑一次解码不能算通过。
    const input = new WeakMap<ImageBitmap, Blob>()
    const drawn: { image: ImageBitmap; blob: Blob; pixels: ImageData }[] = []
    window.createImageBitmap = new Proxy(window.createImageBitmap, {
      async apply(decode, receiver, args) {
        const image: ImageBitmap = await Reflect.apply(decode, receiver, args)
        if (args[0] instanceof Blob) input.set(image, args[0])
        return image
      },
    })
    const proto = CanvasRenderingContext2D.prototype
    const original = proto.drawImage
    const pixels = (img: HTMLImageElement | ImageBitmap) => {
      const canvas = document.createElement('canvas')
      canvas.width = img.width
      canvas.height = img.height
      const ctx = canvas.getContext('2d')!
      Reflect.apply(original, ctx, [img, 0, 0])
      return ctx.getImageData(0, 0, canvas.width, canvas.height)
    }
    proto.drawImage = new Proxy(original, {
      apply(draw, ctx, args) {
        const result = Reflect.apply(draw, ctx, args)
        const image = args[0]
        const blob = input.get(image)
        if (blob) drawn.push({ image, blob, pixels: pixels(image) })
        return result
      },
    })
    return async (url: string) => {
      const ref = new Image()
      ref.src = url
      await ref.decode()
      const expected = pixels(ref)
      const bytes = atob(url.slice(url.indexOf(',') + 1))
      for (const { blob, image, pixels: actual } of drawn) {
        if (blob.size !== bytes.length) continue
        const data = new Uint8Array(await blob.arrayBuffer())
        if (!data.every((b, i) => b === bytes.charCodeAt(i))) continue
        // close() 后宽高为零。还要和旧版 <img> 解出的完整 RGBA 逐像素相同。
        if (image.width !== 0 || image.height !== 0) return 'not released'
        if (actual.width !== expected.width || actual.height !== expected.height) return 'size changed'
        if (!actual.data.every((b, i) => b === expected.data[i])) return 'pixels changed'
        return 'matched'
      }
      return 'missing archive bytes'
    }
  })
  // 同一次请求的有序覆盖、归档引用及响应字节都要和落盘的版本匹配。
  // Chromium 事后读取图片的 Response.body() 可能为空，转发真实回包前保留原始字节。
  const previews: { input: { id: string; patches: unknown[]; figure_snapshot: unknown }; bytes: Buffer }[] = []
  await page.route('**/api/engine/preview_png**', async (route) => {
    const req = route.request()
    if (req.method() !== 'POST' || req.postDataJSON().figure_snapshot?.snapshotId !== saved.ref.snapshotId) {
      return route.continue()
    }
    const response = await route.fetch()
    if (response.ok() && response.headers()['content-type']?.includes('image/png')) {
      previews.push({ input: req.postDataJSON(), bytes: await response.body() })
    }
    await route.fulfill({ response })
  })
  const second = await nameAndReadNow(page, '字号已归档')
  expect(second.objects).toHaveLength(1)
  const panel = second.objects[0]
  expect(panel.figureSnapshot).toEqual(saved.ref)
  expect(panel.overrides).toContainEqual(patch)
  await expect.poll(trace, { timeout: 30_000 }).toContainEqual({ panel: panel.id, steps: ['url:ok'] })
  expect(previews.length).toBeGreaterThan(0)
  for (const { input, bytes } of previews) {
    expect(input.id).toBe(panel.fileId)
    expect(input.patches).toEqual(panel.overrides)
    expect(input.figure_snapshot).toEqual(saved.ref)
    expect(bytes.length).toBeGreaterThan(0)
    const src = 'data:image/png;base64,' + bytes.toString('base64')
    expect(await drawn.evaluate((check, url) => check(url), src)).toBe('matched')
  }
})

test('首次渲染在水平翻转按下与松开间完成：控件不挪动，保存保留翻转', async ({
  app,
  page,
}) => {
  test.setTimeout(240_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  // 首次渲染的回包精确夹在按下与松开之间：原来冷启动提示消失会把下方控件
  // 上移 21px，mouseup 落到透明度行，原生 click 根本没有提交水平翻转。
  let held: import('@playwright/test').Route | undefined
  await page.route('**/api/engine/render**', async (route) => {
    if (isRedrawProbe(route)) return route.abort()
    if (!held) held = route
    else await route.continue()
  })
  const a = await app()
  await page.goto(a.baseURL)
  // 首次渲染仍在途时回到排版：这条只量原生点击和保存状态。
  await placeFigureAndBack(page)
  await expect.poll(() => !!held).toBe(true)
  await nameNow(page, '冷启动中')
  // 属性页「更多」里的「水平翻转」（面板放上来之后是选中的）
  const more = await only(page.locator('[data-panel-more]'))
  if ((await more.getAttribute('aria-expanded')) !== 'true') await more.click()
  const flip = await only(page.locator('[data-panel-flip="h"]'))
  await flip.click({ trial: true }) // 滚到可操作位置；不发 pointerdown / click
  await settleInspectorMotion(page)
  const controls = () => page.locator('[data-inspector-panel]').evaluate((root) =>
    [...root.querySelectorAll('button, input')].map((el) => {
      const r = el.getBoundingClientRect()
      return { tag: el.tagName, x: r.x, y: r.y, w: r.width, h: r.height }
    }),
  )
  // 回包还被扣着：画布上仍不是精确渲染（属性页不再出进度字，2026-11-27）
  await expect(page.locator('[data-canvas-stage] [data-display="exact"]')).toHaveCount(0)
  const box = (await flip.boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await page.mouse.down()
  // 按下的按钮自己下沉 1px 是设计（按钮质感）。从按住之后量起：回包还扣着，之后任何位移都只能来自渲染就绪。
  await settleInspectorMotion(page)
  const beforeControls = await controls()
  let afterControls: Awaited<ReturnType<typeof controls>>
  try {
    await held!.continue()
    await expect(page.locator('[data-canvas-stage] [data-display="exact"]')).toHaveCount(1, { timeout: 60_000 })
    // React 的派生尺寸与提示一并落地后再松手，量实际按钮 / 输入框位置，不量 class。
    await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
    afterControls = await controls()
  } finally {
    await page.mouse.up()
  }
  expect.soft(afterControls!, '渲染就绪不应把正在操作的属性控件挪走').toEqual(beforeControls)
  const savedDoc = await nameAndReadNow(page, '翻转')
  expect(savedDoc.objects).toHaveLength(1)
  expect(savedDoc.objects[0].flipH, '原生点击必须真正写进命名节点的文档').toBe(true)
  await expect(flip).toHaveAttribute('data-active', 'true')
})

test('同一 SVG、同一几何只差水平翻转：节点缩略图是左右镜像', async ({ app, page }) => {
  test.setTimeout(240_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.addInitScript(() => {
    ;(window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__ = []
  })
  let renderRequests = 0
  page.on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/engine/render') renderRequests++
  })
  const a = await app()
  await page.goto(a.baseURL)
  await placeFigureAndBack(page)
  const display = await only(page.locator('[data-canvas-stage] [data-display]'))
  await expect(display).toHaveAttribute('data-display', 'exact', { timeout: 60_000 })
  await settleInspectorMotion(page)
  await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
  // 素材 PDF 与本机重建 SVG 的字体 / tight 图幅可能不同。先完成原生尺寸同步，
  // 再通过真正的「相对画布水平居中」动作落位，两次快照才只差 flipH。
  await (await only(page.locator('[data-single-align] [data-inspector-align-mode="hcenter"]'))).click()
  await page.evaluate(() => {
    ;(window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__ = []
  })
  const sourceRequests = renderRequests
  const sourceKey = await display.getAttribute('data-display-key')
  expect(sourceKey).not.toBeNull()
  const plainDoc = await nameAndReadNow(page, '原样')
  expect(plainDoc.objects).toHaveLength(1)
  const plainPanel = plainDoc.objects[0]
  expect(plainPanel.flipH ?? false).toBe(false)
  expect(Number(plainPanel.x) + Number(plainPanel.w) / 2).toBeCloseTo(plainDoc.page.w / 2, 8)
  const more = await only(page.locator('[data-panel-more]'))
  if ((await more.getAttribute('aria-expanded')) !== 'true') await more.click()
  await settleInspectorMotion(page)
  const flip = await only(page.locator('[data-panel-flip="h"]'))
  await flip.click()
  const flippedDoc = await nameAndReadNow(page, '翻转')
  expect(flippedDoc.page).toEqual(plainDoc.page)
  expect(flippedDoc.objects).toEqual([{ ...plainPanel, flipH: true }])
  await expect(flip).toHaveAttribute('data-active', 'true')
  await expect(display).toHaveAttribute('data-display-key', sourceKey!)
  await page.keyboard.press('ControlOrMeta+Shift+H')
  const drawer = await only(page.locator('[data-timeline-panel]'))
  const thumbOf = (name: string) =>
    drawer.locator('[data-timeline-node][data-timeline-named]', {
      has: page.locator('[data-timeline-name]', { hasText: name }),
    }).locator('img[data-timeline-thumb]')
  await expect(await only(thumbOf('原样'), 30_000)).toBeVisible({ timeout: 30_000 })
  await expect(await only(thumbOf('翻转'), 30_000)).toBeVisible({ timeout: 30_000 })
  const [plainSrc, flippedSrc] = [
    await thumbOf('原样').getAttribute('src'),
    await thumbOf('翻转').getAttribute('src'),
  ]
  // 判据只量同一图源、同一居中几何的翻转。冷启动前素材 PDF → 本机 SVG 的
  // 比较还同时改变字形与原生图幅，不满足这条相关性门槛的前提。
  expect(renderRequests, '两个命名节点之间不应有另一份引擎产物').toBe(sourceRequests)
  const trace = (await page.evaluate(
    () => (window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__,
  )) as { steps?: string[] }[]
  const composed = trace.filter((entry) => entry.steps)
  expect(composed.length).toBeGreaterThanOrEqual(2)
  for (const entry of composed) expect(entry.steps, JSON.stringify(trace)).toEqual(['svg:ok'])
  const m = await page.evaluate(
    async ([p, f]) => {
      const load = async (src: string) => {
        const img = new Image()
        img.src = src
        await img.decode()
        const c = document.createElement('canvas')
        c.width = img.naturalWidth
        c.height = img.naturalHeight
        const ctx = c.getContext('2d')!
        ctx.drawImage(img, 0, 0)
        return { data: ctx.getImageData(0, 0, c.width, c.height).data, w: c.width, h: c.height }
      }
      const A = await load(p!)
      const B = await load(f!)
      const profile = (x: { data: Uint8ClampedArray; w: number; h: number }) => {
        const cols = new Array<number>(x.w).fill(0)
        for (let y = 0; y < x.h; y++)
          for (let c = 0; c < x.w; c++) {
            const i = (y * x.w + c) * 4
            cols[c] += 765 - (x.data[i] + x.data[i + 1] + x.data[i + 2])
          }
        return cols
      }
      const corr = (u: number[], v: number[]) => {
        const n = u.length
        const mu = u.reduce((s, x) => s + x, 0) / n
        const mv = v.reduce((s, x) => s + x, 0) / n
        let num = 0
        let du = 0
        let dv = 0
        for (let i = 0; i < n; i++) {
          num += (u[i] - mu) * (v[i] - mv)
          du += (u[i] - mu) ** 2
          dv += (v[i] - mv) ** 2
        }
        return num / Math.sqrt(du * dv)
      }
      let plain = 0
      for (let i = 0; i < A.data.length; i += 4)
        for (let k = 0; k < 3; k++) plain += Math.abs(A.data[i + k] - B.data[i + k])
      const pa = profile(A)
      const pb = profile(B)
      // 面板在页面上的左右位置（有墨的列的中点）：居中才能拿整张图的镜像当面板的镜像
      const inked = pa.map((v, i) => (v > 0 ? i : -1)).filter((i) => i >= 0)
      const center = (inked[0] + inked[inked.length - 1]) / 2
      return {
        plain,
        mirrored: corr(pb, [...pa].reverse()),
        unmirrored: corr(pb, pa),
        center,
        size: [A.w, A.h, B.w, B.h],
      }
    },
    [plainSrc, flippedSrc],
  )
  const why = JSON.stringify({
    m,
    trace: await page.evaluate(() => (window as unknown as Record<string, unknown>).__TAVOTTO_THUMB_TRACE__),
  })
  expect(m.size[0], why).toBe(m.size[2])
  expect(Math.abs(m.center - m.size[0] / 2), why).toBeLessThan(3) // 前提：面板在缩略图里左右居中
  expect(m.plain, why).toBeGreaterThan(50_000) // 两张确实不一样
  expect(m.mirrored, why).toBeGreaterThan(0.85) // 翻转那张的左右分布 = 原样的倒过来
  expect(m.mirrored - m.unmirrored, why).toBeGreaterThan(0.3) // 而不是原样本身
})

// 协议驱动状态，真实浏览器量布局：同一段文案的中英文换行、两档合法栏宽都要量。
// 只替换 SSE 的时序，不碰 documentStore / renderStore，也不注入第二份状态判据。
for (const locale of ['zh-CN', 'en-US']) {
  for (const width of [360, 320]) {
    test(`属性栏引擎提示不挪动控件：冷 / 热 / stale / ready (${locale}, ${width}px)`, async ({ app, page }) => {
      test.setTimeout(180_000)
      await page.setViewportSize({ width: 1440, height: 1000 })
      await page.addInitScript(({ locale, width }) => {
        localStorage.setItem('tavotto.locale', locale)
        localStorage.setItem('tavotto.ui', JSON.stringify({ prefsVersion: 2, rightWidth: width }))
        const sources: EventTarget[] = []
        class TestEvents extends EventTarget {
          readonly url: string
          readyState = 1
          constructor(url: string) { super(); this.url = url; sources.push(this) }
          close() { this.readyState = 2 }
        }
        window.EventSource = TestEvents as unknown as typeof EventSource
        ;(window as unknown as Record<string, unknown>).__TAVOTTO_TEST_EVENT__ = (kind: string, data: unknown) => {
          for (const source of sources) source.dispatchEvent(new MessageEvent(kind, { data: JSON.stringify(data) }))
        }
      }, { locale, width })
      const held: import('@playwright/test').Route[] = []
      const started = Date.now()
      const requests = new Map<import('@playwright/test').Request, {
        heldAt: number; releasedAt?: number; status?: number; failed?: string
      }>()
      await page.route('**/api/engine/render**', (route) => {
        if (isRedrawProbe(route)) return route.abort()
        held.push(route)
        requests.set(route.request(), { heldAt: Date.now() - started })
      })
      page.on('requestfailed', (request) => {
        const record = requests.get(request)
        const reason = request.failure()?.errorText ?? ''
        if (record) record.failed = /^net::[A-Z_]+$/.test(reason) ? reason : 'requestfailed'
      })
      page.on('response', (response) => {
        const record = requests.get(response.request())
        if (record) record.status = response.status()
      })
      const releaseRender = async (index: number) => {
        requests.get(held[index].request())!.releasedAt = Date.now() - started
        await held[index].continue()
      }
      const expectExact = async () => {
        try {
          await expect(page.locator('[data-canvas-stage] [data-display="exact"]')).toHaveCount(1, { timeout: 60_000 })
        } catch (error) {
          const displays = await page.locator('[data-canvas-stage] [data-display]').evaluateAll((nodes) =>
            nodes.map((node) => node.getAttribute('data-display')),
          ).catch(() => [])
          console.error('inspector-render-readiness', JSON.stringify({
            locale, width, held: held.length, requests: [...requests.values()].slice(-16), displays,
          }))
          throw error
        }
      }
      const emit = (kind: string, data: Record<string, unknown>) => page.evaluate(({ kind, data }) => {
        const send = (window as unknown as { __TAVOTTO_TEST_EVENT__: (kind: string, data: unknown) => void }).__TAVOTTO_TEST_EVENT__
        send(kind, data)
      }, { kind, data })
      const a = await app()
      await page.goto(a.baseURL)
      await placeFigureAndBack(page)
      await expect.poll(() => held.length).toBe(1)
      const more = await only(page.locator('[data-panel-more]'))
      if ((await more.getAttribute('aria-expanded')) !== 'true') await more.click()
      await (await only(page.locator('[data-panel-flip="h"]'))).click({ trial: true })
      await settleInspectorMotion(page)
      const inspector = await only(page.locator('[data-inspector-panel]'))
      expect((await inspector.boundingBox())!.width).toBe(width)
      const measure = () => inspector.evaluate((root) => {
        const rect = (el: Element) => {
          const r = el.getBoundingClientRect()
          return { x: r.x, y: r.y, w: r.width, h: r.height }
        }
        const status = root.querySelector('[data-panel-engine-status]')!
        // 身份头路径行右端的状态胶囊（如「已锁定」）在固定高的那一行里出现 / 消失，
        // 不挪动任何东西；这把尺子量的是属性表本身（2026-10-07 §9.2 身份头固定两行）
        const controls = [...root.querySelectorAll('button, input')].filter((el) => !el.closest('[data-identity]'))
        return { status: rect(status), controls: controls.map(rect) }
      })
      const baseline = await measure()
      const measurements: { state: string; geometry: Awaited<ReturnType<typeof measure>> }[] = []
      const check = async (state: string, visible: string[]) => {
        await expect.poll(() => inspector.locator('[data-panel-engine-message]:visible').evaluateAll((nodes) =>
          nodes.map((el) => (el as HTMLElement).dataset.panelEngineMessage),
        )).toEqual(visible)
        const geometry = await measure()
        expect(geometry, state).toEqual(baseline)
        // 引擎提示一行放得下、不盖到下一节（三条都量：不可见的也占着真实布局；Codex #1110 P2）
        const fit = await inspector.evaluate((root) => {
          const sec = root.querySelector('[data-panel-engine-status]')!.closest('section')!
          const nextTop = sec.nextElementSibling!.getBoundingClientRect().top
          return [...root.querySelectorAll<HTMLElement>('[data-panel-engine-message]')].map((el) => ({
            kind: el.dataset.panelEngineMessage,
            oneLine: el.scrollWidth <= el.clientWidth + 1 || getComputedStyle(el).textOverflow === 'ellipsis',
            height: el.getBoundingClientRect().height,
            overflowBelow: el.getBoundingClientRect().bottom - nextTop,
          }))
        })
        for (const m of fit) {
          expect(m.height, `${state} ${m.kind} 高度`).toBeLessThanOrEqual(12.5)
          expect(m.overflowBelow, `${state} ${m.kind} 盖到下一节`).toBeLessThanOrEqual(0.5)
          expect(m.oneLine, `${state} ${m.kind} 单行`).toBe(true)
        }
        measurements.push({ state, geometry })
      }
      // 构建中 / 冷启动不在属性页出字（进度由画布角标与元素树说，2026-11-27）；「脚本已更新」构建中也不出
      await check('warm', [])
      await emit('render.started', { id: 'Fig1_kinetics.pdf', cold: true, cost: 'light' })
      await check('cold', [])
      await emit('render.started', { id: 'Fig1_kinetics.pdf', cold: false, cost: 'light' })
      await check('warm again', [])
      await releaseRender(0)
      await expectExact()
      await emit('render.done', { id: 'Fig1_kinetics.pdf' })
      await check('ready', [])
      await emit('panel.file_changed', { stems: ['Fig1_kinetics'], reason: 'watcher' })
      await expect.poll(() => held.length).toBe(2)
      // 「脚本已变」等这一轮构建结束（构建正在把它刷新掉）
      await check('stale while rebuilding', [])
      await emit('render.started', { id: 'Fig1_kinetics.pdf', cold: true, cost: 'light' })
      await check('cold and stale', [])
      await releaseRender(1)
      await expectExact()
      await emit('render.done', { id: 'Fig1_kinetics.pdf' })
      await check('rebuilt', [])
      // 留下真实高度而不是把预测值写成通过；CI 日志在成功时也能取回这些数字。
      console.log(`inspector-engine-layout ${locale} ${width}px ${JSON.stringify(measurements)}`)
      const { horizontalOffenders } = await import('./overflow')
      expect(await horizontalOffenders(page, '[data-inspector-panel]')).toEqual([])
      await checkPanelRestoreActions(page)
      expect(await horizontalOffenders(page, '[data-inspector-panel]')).toEqual([])
    })
  }
}
