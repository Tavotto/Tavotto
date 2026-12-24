import { expect, test, waitForDocumentReady } from './fixtures'

/**
 * 时间线行上的操作在真浏览器里走得通（Codex #679）。
 *
 * jsdom 的用例派发的是裸 `dblclick`，量不到真实双击：浏览器先发两次 click 再发 dblclick。
 * 改造前单击就开模态预览，遮罩盖住这一行，第二下落不到行上——「双击改名」宣称有、实际
 * 用不了，而单测一直是绿的。这里用 Playwright 的 `dblclick()`（带前导 click 序列）量。
 *
 * 定位一律认 data-* 钩子并先断言恰好一个；按文字核对的只有用户敲进去的节点名。
 */

type Page = import('@playwright/test').Page
type Locator = import('@playwright/test').Locator

async function only(loc: Locator, timeout?: number): Promise<Locator> {
  await expect(loc).toHaveCount(1, timeout ? { timeout } : undefined)
  return loc
}

/**
 * 让时间线上**恰好有一个**节点，而且它走的是产品的真实路径：
 *
 * 空白排版的「打开」「离开」不再打点（ADR 0211 第一期 4：不在用户项目里留只有空节点的 `.vx`），所以不能再靠
 * 「第一次启动时的打开项目节点」。这里先在画布上放一段文字、等自动保存落盘，再重载一次——重载后文档恢复出来是
 * 有内容的，「打开项目」关键时刻照常打一个节点。自动节点的停顿 / 间隔经 `__TAVOTTO_TIMELINE_TIMING__` 注入成
 * 一小时（不改产品默认值），用例期间一个也不会拍，所以行数是确定的 1，不靠卡时间窗。
 */
async function openWithOneNode(page: Page, baseURL: string) {
  await page.addInitScript(() => {
    ;(window as unknown as Record<string, unknown>).__TAVOTTO_TIMELINE_TIMING__ = {
      debounceMs: 3_600_000,
      minGapMs: 3_600_000,
    }
  })
  await page.goto(baseURL)
  await waitForDocumentReady(page)
  const saved = page.waitForResponse(
    (r) =>
      r.request().method() === 'PUT' && r.url().includes('/api/autosave/') && r.status() >= 200 && r.status() < 300,
    { timeout: 30_000 },
  )
  await (await only(page.locator('[data-tool="text"]'), 30_000)).click()
  await (await only(page.locator('[data-canvas-stage]'))).click({ position: { x: 400, y: 300 } })
  await page.keyboard.type('起点')
  await page.keyboard.press('Escape')
  const text = page.locator('[data-canvas-stage]').getByText('起点', { exact: true })
  await expect(text).toBeVisible()
  await saved
  await page.reload()
  await waitForDocumentReady(page)
  await expect(text).toBeVisible({ timeout: 30_000 })
}

/** 打开时间线，拿到那唯一的一个节点：`openWithOneNode` 重载之后（有内容的）「打开项目」关键时刻 */
async function drawerWithOneNode(page: Page) {
  await (await only(page.locator('[data-inspector-tab="timeline"]'), 30_000)).click()
  const drawer = await only(page.locator('[data-timeline-panel]'))
  const node = await only(drawer.locator('[data-timeline-node]'), 15_000)
  return { drawer, node }
}

test('复制失败后立即打开对比卡片，菜单的延迟焦点归还不能关掉它', async ({ app, page }) => {
  const a = await app()
  const start = Date.now()
  await page.clock.install({ time: start })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openWithOneNode(page, a.baseURL)
  const { node } = await drawerWithOneNode(page)
  let injected = 0
  await page.route('**/api/versions/*/*/duplicate*', async route => {
    injected++
    await route.fulfill({ status: 409, json: { error: 'copy unavailable' } })
  })
  const trigger = await only(node.locator('[data-timeline-more]'))
  await trigger.click()
  const duplicate = await only(page.getByRole('menuitem', { name: '复制版本', exact: true }))
  await page.clock.pauseAt(start + 120_000)
  try {
    await duplicate.click()
    await expect(page.locator('[data-timeline-error-kind="action"]')).toBeVisible()
    expect(injected).toBe(1)
    await expect(duplicate).toHaveCount(0)
    await (await only(node.locator('[data-timeline-row]'))).click()
    const card = await only(page.locator('[data-timeline-card]'))
    await expect(card).toBeVisible()
    const focused = () => card.evaluate(el => el.contains(document.activeElement))
    expect(await focused()).toBe(true)
    await page.clock.runFor(100)
    await expect(card).toBeVisible()
    expect(await focused()).toBe(true)
    await expect(page.locator('[data-timeline-error-kind="action"]')).toBeVisible()
  } finally {
    await page.clock.resume()
  }
  await (await only(page.locator('[data-timeline-card-enlarge]'))).click()
  await expect(await only(page.locator('[data-dialog="timeline-preview"]'))).toBeVisible()
})

test('双击一行进入改名（前导 click 不开模态），回车存成命名节点', async ({ app, page }) => {
  const a = await app()
  await openWithOneNode(page, a.baseURL)
  const { drawer, node } = await drawerWithOneNode(page)
  await (await only(node.locator('[data-timeline-row]'))).dblclick()
  // 双击的前两下 click 只选中：没有模态盖住这一行
  await expect(page.locator('[data-dialog="timeline-preview"]')).toHaveCount(0)
  const input = await only(drawer.locator('[data-timeline-rename]'))
  await expect(input).toBeFocused()
  await input.fill('投稿前')
  await input.press('Enter')
  const named = await only(drawer.locator('[data-timeline-node][data-timeline-named]'), 15_000)
  await expect(named.locator('[data-timeline-name]')).toHaveText('投稿前')
})

test('单击一行弹出对比卡片（悬停不冒按钮）；⋯ 里的「改名」进入改名，卡片的「放大查看」打开预览', async ({ app, page }) => {
  const a = await app()
  await openWithOneNode(page, a.baseURL)
  const { drawer, node } = await drawerWithOneNode(page)
  const row = await only(node.locator('[data-timeline-row]'))
  // 悬停只有轻微底色，不再冒「预览」「恢复到这里」两颗按钮
  await row.hover()
  await expect(node.locator('[data-timeline-row-actions]')).toHaveCount(0)
  await row.click()
  await expect(row).toHaveAttribute('aria-expanded', 'true')
  await expect(await only(page.locator('[data-timeline-card]'))).toBeVisible()
  await expect(page.locator('[data-dialog="timeline-preview"]')).toHaveCount(0)
  await page.keyboard.press('Escape') // Esc 收起卡片，时间线页签还在
  await expect(page.locator('[data-timeline-card]')).toHaveCount(0)
  await expect(drawer).toBeVisible()
  // 一行的动作只有一颗 ⋯（2026-10-07 设计审计 §10.2）；菜单 portal 在 body 上
  await (await only(node.locator('[data-timeline-more]'))).click()
  await (await only(page.locator('[data-timeline-rename-button]'))).click()
  await expect(await only(drawer.locator('[data-timeline-rename]'))).toBeFocused()
  await page.keyboard.press('Escape') // 放弃改名
  await expect(drawer.locator('[data-timeline-rename]')).toHaveCount(0)
  await row.click()
  await (await only(page.locator('[data-timeline-card-enlarge]'))).click()
  await expect(await only(page.locator('[data-dialog="timeline-preview"]'))).toBeVisible()
})

for (const [locale, width] of [['zh-CN', 320], ['en-US', 320], ['zh-CN', 480]] as const) {
  test(`时间线是右栏页签，最窄 ${width}px 下列表与页签行不溢出，预览对话框照常打开 (${locale})`, async ({ app, page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.addInitScript(
      ({ locale, width }) => {
        localStorage.setItem('tavotto.locale', locale)
        localStorage.setItem('tavotto.ui', JSON.stringify({ prefsVersion: 2, rightWidth: width }))
      },
      { locale, width },
    )
    const a = await app()
    await openWithOneNode(page, a.baseURL)
    const { node } = await drawerWithOneNode(page)
    // 在右栏里，而不是盖在画布上的浮卡
    await expect(page.locator('[data-inspector-panel] [data-timeline-panel]')).toHaveCount(1)
    await expect(page.locator('[data-timeline-drawer]')).toHaveCount(0)
    await expect(page.locator('[data-inspector-tab="timeline"]')).toHaveAttribute('aria-selected', 'true')
    const { horizontalOffenders } = await import('./overflow')
    expect(await horizontalOffenders(page, '[data-inspector-panel]')).toEqual([])
    await row(node).click()
    expect(await horizontalOffenders(page, '[data-inspector-panel]')).toEqual([])
    const shots = process.env.TAVOTTO_SHOTS
    if (shots) await page.screenshot({ path: `${shots}/timeline-tab-${locale}-${width}.png` })
    const card = await only(page.locator('[data-timeline-card]'))
    await expect(card).toBeVisible()
    // 最窄的右栏下卡片也整张落在视口里（Radix 会翻边 / 贴边）
    const box = (await card.boundingBox())!
    const vp = page.viewportSize()!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(vp.width)
    if (shots) await page.screenshot({ path: `${shots}/timeline-card-${locale}-${width}.png` })
    await (await only(card.locator('[data-timeline-card-enlarge]'))).click()
    await expect(await only(page.locator('[data-dialog="timeline-preview"]'))).toBeVisible()
  })
}

const row = (node: Locator) => node.locator('[data-timeline-row]')

test('多张画布：时间线默认只显示当前画布自己的节点，切到「全部画布」才混在一起', async ({ app, page }) => {
  const a = await app()
  await openWithOneNode(page, a.baseURL)
  const { drawer } = await drawerWithOneNode(page)
  // 只有一张画布：没有范围切换
  await expect(drawer.locator('[data-timeline-scope]')).toHaveCount(0)
  await page.getByRole('button', { name: '新建画布', exact: true }).first().click()
  const scope = await only(drawer.locator('[data-timeline-scope]'), 15_000)
  // 新画布还没有自己的节点：第一张画布的那条（重载后有内容的）「打开项目」不混进来
  await expect(drawer.locator('[data-timeline-node]')).toHaveCount(0)
  const shots = process.env.TAVOTTO_SHOTS
  if (shots) await page.screenshot({ path: `${shots}/timeline-scope-new-canvas.png` })
  await scope.click()
  await (await only(page.locator('[data-timeline-scope-option="all"]'))).click()
  const node = await only(drawer.locator('[data-timeline-node]'))
  // 看全部时，每个节点说自己来自哪张画布
  await expect(node).toContainText('Figure 1')
  if (shots) await page.screenshot({ path: `${shots}/timeline-scope-all.png` })
})

test('单图编辑：先开图 A 存个节点、再开图 B 存个节点——时间线默认只见当前这张图，切「全部」才见两者', async ({ app, page }) => {
  test.setTimeout(120_000)
  const a = await app()
  await page.goto(a.baseURL)
  const cardA = page.locator('[data-card="Fig1_kinetics.pdf"]')
  const cardB = page.locator('[data-card="Fig2_yield.pdf"]')
  await expect(cardA).toBeVisible({ timeout: 30_000 })
  // 慢机器（Windows 打包版）上，打开图之后右栏会晚一点才切回属性页：先等图在图内编辑态里就位，
  // 再点时间线页签，否则抽屉在 DOM 里被换掉（点击一直 detached 重试）
  const settled = async (name: string) => {
    // 画布标签上出现这张图的名字（新画布以图名命名）= 打开已经落地；再等图内编辑的 SVG
    await expect(page.getByText(name, { exact: true }).first()).toBeVisible({ timeout: 60_000 })
    await expect(page.locator('[data-element-svg] svg').first()).toBeVisible({ timeout: 120_000 })
  }
  await cardA.dblclick()
  await settled('Fig1_kinetics')
  await (await only(page.locator('[data-inspector-tab="timeline"]'), 30_000)).click()
  await expect(page.locator('[data-inspector-tab="timeline"]')).toHaveAttribute('aria-selected', 'true')
  const drawer = await only(page.locator('[data-timeline-panel]'))
  const saveNamed = async (name: string) => {
    // 右栏会在打开图的收尾里自己切回属性页（选中新面板）：每次存之前都确认时间线页签亮着，没亮就点回来，再重取抽屉
    const tab = page.locator('[data-inspector-tab="timeline"]')
    await expect(async () => {
      if ((await tab.getAttribute('aria-selected')) !== 'true') await tab.click()
      await expect(page.locator('[data-timeline-panel] [data-timeline-name-open]')).toBeVisible({ timeout: 2_000 })
    }).toPass({ timeout: 30_000 })
    await (await only(drawer.locator('[data-timeline-name-open]'))).click()
    const input = await only(drawer.locator('[data-timeline-name-input]'))
    await input.fill(name)
    await input.press('Enter')
  }
  await saveNamed('甲图版')
  await expect(drawer.locator('[data-timeline-node][data-timeline-named]')).toHaveCount(1, { timeout: 15_000 })
  // 左栏现在是图内元素：回到素材库再开 B（切回素材库的左轨钮）
  await page.getByRole('button', { name: '素材', exact: true }).first().click()
  await cardB.dblclick()
  await settled('Fig2_yield')
  await (await only(page.locator('[data-inspector-tab="timeline"]'))).click() // 打开图会把右栏切回属性
  await expect(page.locator('[data-inspector-tab="timeline"]')).toHaveAttribute('aria-selected', 'true')
  await saveNamed('乙图版')
  const named = drawer.locator('[data-timeline-node][data-timeline-named]')
  const scope = await only(drawer.locator('[data-timeline-scope]'), 15_000)
  await expect(named).toHaveCount(1, { timeout: 15_000 })
  await expect(named.locator('[data-timeline-name]')).toHaveText('乙图版')
  const shots = process.env.TAVOTTO_SHOTS
  if (shots) await page.screenshot({ path: `${shots}/timeline-per-figure-current.png` })
  await scope.click()
  await (await only(page.locator('[data-timeline-scope-option="all"]'))).click()
  await expect(named).toHaveCount(2)
  if (shots) await page.screenshot({ path: `${shots}/timeline-per-figure-all.png` })
})
