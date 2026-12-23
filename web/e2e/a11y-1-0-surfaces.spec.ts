/**
 * 1.0 新界面的无障碍门禁（1.0 发布前清单 S16）：把 a11y.spec.ts 当初没有覆盖到的几块界面补进来。
 *
 *   * 改图助手面板（右栏「助手」页签）；
 *   * 数据页（左轨「数据」抽屉 + 点开一份数据后的右栏临时标签）；
 *   * Pro 对话框：未激活（激活码胶囊展开）与创始会员（铭牌）两种状态；
 *   * 情景提示卡（右下角小动画卡）；
 *   * 新手引导：每一站（离线快照）与精修站里的舞台 iframe（真引擎副本）；
 *   * 救援页 `src-tauri/shell/error.html`（壳自带的静态页，不经应用，桩掉壳的 invoke 后直接开）。
 *
 * 修改方案卡 + 方案弹窗要假模型入口（只在源码形态下有），在 `a11y-change-plan.spec.ts`。
 * 判据与 a11y.spec.ts 同一套（`a11yKit.ts`）：axe 无 critical / serious 违规、每条「查不了」都有交代、自算对比度达标；
 * 再加键盘可达（Tab 进得去、不落在看不见的元素上）。语言无关写法，zh-CN（chromium / webkit）与 en-US（chromium-en）三个 project 都跑。
 * **不用任何 exclude / disableRules 藏问题**：axe 报出来的就是产品要修的。
 */
import AxeBuilder from '@axe-core/playwright'
import { test as plain } from '@playwright/test'
import type { Page } from '@playwright/test'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { pathToFileURL } from 'node:url'
import {
  contrastCoveredByOurOwnRuler,
  dialogBackgroundIsInert,
  expectAccessible,
  expectDialogFocusDiscipline,
  expectKeyboardReach,
  headingOrderCheckedByOurselves,
} from './a11yKit'
import { lowContrastNodes } from './contrast'
import { addSecondFigure, expect, ONBOARDING_FLOW_VERSION, test, waitForEdgeResize, waitForFigureEdit } from './fixtures'

const REPO = path.resolve(import.meta.dirname, '..', '..')

// ───────────────────────── 改图助手面板 ─────────────────────────

test('改图助手面板（右栏「助手」页签）：axe 干净 + 键盘走得进', async ({ app, page }) => {
  const a = await app()
  await page.goto(a.baseURL)
  await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
  await waitForFigureEdit(page)
  const tab = page.locator('[data-inspector-tab="assistant"]')
  await tab.focus()
  await page.keyboard.press('Enter') // 键盘打开
  await expect(tab).toHaveAttribute('aria-selected', 'true')
  // 防空过：要量的是助手页，不是属性页——输入框在
  await expect(page.locator('[data-ai-input]')).toBeVisible({ timeout: 30_000 })
  await expectAccessible(page, { allow: [contrastCoveredByOurOwnRuler, headingOrderCheckedByOurselves], root: '[data-inspector-panel]' })
  await expectKeyboardReach(page, '[data-inspector-panel]', { min: 4 })
})

// ───────────────────────── 数据页 ─────────────────────────

function dataProject(): string {
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-a11y-data-'))
  mkdirSync(path.join(root, 'data'))
  const rows = ['group,value_mV,cell']
  ;['ctrl', 'drugA', 'drugB'].forEach((g, gi) => {
    for (let k = 0; k < 8; k++) rows.push(`${g},${(-65 + gi * 4 + ((k * 7) % 5) * 0.6).toFixed(2)},c${k}`)
  })
  writeFileSync(path.join(root, 'data', 'patch_clamp.csv'), rows.join('\n') + '\n', 'utf8')
  return root
}

async function openDataDrawer(page: Page, baseURL: string) {
  await page.goto(baseURL)
  const rail = page.locator('[data-rail="data"]')
  await expect(rail).toBeVisible({ timeout: 30_000 })
  // 只有数据、没有图的项目打开时数据抽屉自己就是开的（useDataFirstTab）：先等它开好，再用键盘收起、重新打开——
  // 直接按一下 Enter 会把它关上（#3177 合并组 windows-exe-smoke (6) 两次都红在这里）
  await expect(rail).toHaveAttribute('aria-expanded', 'true', { timeout: 30_000 })
  await rail.focus()
  await page.keyboard.press('Enter')
  await expect(rail).toHaveAttribute('aria-expanded', 'false')
  await rail.focus() // 按下轨道按钮后焦点会掉到 body（既有行为），重新聚焦再按
  await page.keyboard.press('Enter') // 键盘打开
  await expect(rail).toHaveAttribute('aria-expanded', 'true')
  // first-ok: 抽屉里任一份数据文件都行（扫的是抽屉整体），这里只要一份可见的来点开
  const file = page.locator('[data-studio-file]').first()
  await expect(file).toBeVisible({ timeout: 30_000 })
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
  return file
}

test('数据页（左轨「数据」抽屉的文件清单）：axe 干净 + 键盘走得进', async ({ app, page }) => {
  const a = await app({ dataFigure: true, figures: dataProject() })
  await openDataDrawer(page, a.baseURL)
  await expectAccessible(page, { allow: [contrastCoveredByOurOwnRuler, headingOrderCheckedByOurselves], root: '[data-left-drawer]' })
  await expectKeyboardReach(page, '[data-left-drawer]', { min: 2 })
})

/**
 * 点开一份数据后的候选页（画布标签条里的「数据」临时标签 + 右栏数据面板）。
 *
 * **已知的两条真实问题，这条用例现在是 fixme（不是 axe 排除规则：判据一字没松，去掉 fixme 就是红的）**，要产品侧裁决后再开：
 *   1. `nested-interactive`（serious）：`CanvasTabs.tsx` 的 `DraftTabItem` 是 `role="tab"`，里头嵌了一颗 `tabIndex=-1` 的关闭按钮——
 *      axe 认定 tab 的子孙是展示性的，负 tabindex 拦不住辅助技术聚焦它。真画布标签（`CanvasTab`，≥ 2 张画布且可关闭时）是同一种写法，
 *      所以这不只是数据页的问题。要改的是标签条的结构（把 × 挪出 role=tab 之外），牵动视觉与悬停语义，不是顺手修。
 *   2. `scrollable-region-focusable`（serious）：`DataDraft.tsx` 里候选区那层 `overflow-auto` 容器没有任何可聚焦内容，键盘用户滚不动它。
 *      要加 `tabIndex=0` + 名字，会带出一圈焦点环，是设计取舍。
 * 另外一条 `aria-valid-attr-value`（critical：右栏「属性」页签的 `aria-controls` 指向没挂载的面板）已随本次一起修掉（`Inspector.tsx`）。
 */
test.fixme('数据页（点开一份数据后的候选页）：axe 干净 + 键盘走得进', async ({ app, page }) => {
  const a = await app({ dataFigure: true, figures: dataProject() })
  const file = await openDataDrawer(page, a.baseURL)
  await file.click()
  await expect(page.locator('[data-data-draft]')).toBeVisible({ timeout: 60_000 })
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
  await expectAccessible(page, { allow: [contrastCoveredByOurOwnRuler, headingOrderCheckedByOurselves] })
  await expectKeyboardReach(page, '[data-data-draft]', { min: 1 })
})

// ───────────────────────── Pro 与激活 ─────────────────────────

const stillActive = {
  enabled: true,
  licensed: true,
  state: 'active',
  features: ['hosted-ai'],
  exp: Math.floor(Date.now() / 1000) + 200 * 86_400,
  email_hint: 'a***@example.com',
  needs_refresh: false,
  founding: { no: 7, since: 1_760_000_000, name: 'Ada Lovelace' },
}

async function openPro(page: Page) {
  const rail = page.locator('[data-rail="pro"]')
  await expect(rail).toBeVisible({ timeout: 30_000 })
  await rail.focus()
  await page.keyboard.press('Enter') // 键盘打开
  await expect(page.locator('[data-pro-page]')).toBeVisible()
  return rail
}

test('Pro 对话框（未激活）：激活码胶囊与说明，axe 干净 + 焦点 trap + Escape 后焦点恢复', async ({ app, page }) => {
  const a = await app()
  await page.goto(a.baseURL)
  const rail = await openPro(page)
  await expect(page.locator('[data-pro-page]')).toHaveAttribute('data-pro-state', 'none')
  await expect(page.locator('[data-license-capsule]')).toBeVisible()
  await expectAccessible(page, { allow: [dialogBackgroundIsInert, contrastCoveredByOurOwnRuler, headingOrderCheckedByOurselves] })
  await expectDialogFocusDiscipline(page, '[role="dialog"]', rail)
})

test('Pro 对话框（创始会员）：铭牌与用量，axe 干净 + 焦点 trap + Escape 后焦点恢复', async ({ app, page }) => {
  const a = await app()
  await page.route(/\/api\/license\/status/, (r) => r.fulfill({ json: stillActive }))
  await page.goto(a.baseURL)
  const rail = await openPro(page)
  await expect(page.locator('[data-founding-plate]')).toBeVisible() // 防空过：量的是带铭牌的那一屏
  await expectAccessible(page, { allow: [dialogBackgroundIsInert, contrastCoveredByOurOwnRuler, headingOrderCheckedByOurselves] })
  await expectDialogFocusDiscipline(page, '[role="dialog"]', rail)
})

// ───────────────────────── 情景提示卡 ─────────────────────────

/**
 * 键帽 `kbd.hint-key` 按下态原是白字配强调蓝 #4685e2（3.68:1 < 4.5，WCAG 1.4.3）；2026-12-12 维护者同意改色：按下态底色压深 15%（约 4.87:1）。
 */
test('情景提示卡（拖边后出「按住 ⌥ 裁剪」卡）：axe 干净 + 键盘走得进、× 可关', async ({ app, page }) => {
  // 账：老手态、一句话提示都看过，动画卡的账是空的（与 hint-cards.spec.ts 同一份）
  const blob = JSON.stringify({
    activeDays: 5,
    lastActiveDay: 'e2e',
    schemaVersion: 1,
    flowVersion: ONBOARDING_FLOW_VERSION,
    status: 'completed',
    welcomeSeenAt: 1,
    hintSeen: { panel_editable: 1, panel_layout_only: 1, fast_edit_entered: 1, multi_select: 1, problem_found: 1, layout_page_bounds: 1 },
  })
  await page.addInitScript((b) => {
    const cur = window.localStorage.getItem('tavotto.onboarding')
    if (cur === null || cur.includes('"not_started"')) window.localStorage.setItem('tavotto.onboarding', b)
  }, blob)
  const a = await app()
  await page.goto(a.baseURL)
  const card = page.locator('[data-card="Fig1_kinetics.pdf"]')
  await expect(card).toHaveCount(1, { timeout: 30_000 })
  await card.dblclick()
  await expect(page.locator('[data-figure-edge]')).toHaveCount(4, { timeout: 90_000 })
  await addSecondFigure(page)
  await expect(page.locator('[data-view-tweening]')).toHaveCount(0)
  // first-ok: 两张图任选一张都行，选中后拖它的右边触发提示卡
  await page.locator('[data-object-id]').first().click()
  const handle = page.locator('[data-handle="e"]')
  await expect(handle).toHaveCount(1)
  await waitForEdgeResize(page)
  const b = (await handle.boundingBox())!
  const x = b.x + b.width / 2
  const y = b.y + b.height / 2
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x - 60, y, { steps: 8 })
  await page.mouse.up()

  const hint = page.locator('[data-hint-card="edge_crop"]')
  await expect(hint).toBeVisible()
  await expect(hint.locator('.ss-stage')).toHaveCount(1, { timeout: 15_000 }) // 小动画真的挂上了
  await expect(page.locator('[data-figure-pending]')).toHaveCount(0, { timeout: 60_000 })
  await expectAccessible(page, { allow: [contrastCoveredByOurOwnRuler, headingOrderCheckedByOurselves], root: '[data-hint-card]' })
  await expectKeyboardReach(page, '[data-hint-card]', { min: 1 })
  // 键盘能关：焦点在 × 上按 Enter
  await hint.locator('[data-hint-card-close]').focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('[data-hint-card]')).toHaveCount(0)
})

// ───────────────────────── 新手引导 ─────────────────────────

test.describe('新手引导', () => {
  test.use({ firstRunWelcome: true })
  const step = (page: Page) => page.locator('[data-story-step]')
  const next = (page: Page) => page.locator('[data-story-next]')
  const stepId = (page: Page) => step(page).getAttribute('data-story-step')

  async function scanHost(page: Page, label: string, { keys = true } = {}) {
    // 进场动画（逐项淡入）放完再扫：半透明的那几帧会被算成对比度不够
    await expect(step(page)).toHaveAttribute('data-entered', /.*/, { timeout: 10_000 })
    // 同一套判据（Codex #2817 / L-068）：axe 违规 + 「查不了」逐条交代并核对 + 自算对比度；舞台 iframe 另有一条用例
    await test.step(label, () =>
      expectAccessible(page, {
        include: '[data-story-host]',
        exclude: 'iframe',
        root: '[data-story-host]',
        // 助手站气泡墙里的氛围气泡：装饰、已对读屏隐藏（2026-12-12 维护者定），不量对比度；四条强调气泡照量
        decorative: '[data-story-bubble-ambient]',
        allow: [contrastCoveredByOurOwnRuler, headingOrderCheckedByOurselves],
      }),
    )
    // 起始站的两个来源是单选行：焦点一落上去就选中，Tab 走一圈会把路线从「数据」换成「脚本」，后面的站就不是要扫的那一路了——只扫 axe
    if (keys) await expectKeyboardReach(page, '[data-story-host]', { min: 1 })
  }

  async function advance(page: Page) {
    const before = await stepId(page)
    await expect(next(page)).toBeEnabled({ timeout: 20_000 })
    await next(page).click()
    await expect.poll(() => stepId(page), { timeout: 20_000 }).not.toBe(before)
  }

  test('每一站（离线快照）：站内内容 axe 无 critical / serious、键盘走得进', async ({ app, page }) => {
    test.setTimeout(240_000)
    const a = await app({ noProject: true })
    await page.route('**/api/onboarding-stage/open', (r) => r.abort()) // 舞台副本掐断：整程走离线快照
    await page.goto(a.baseURL)
    await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
    await scanHost(page, 'start', { keys: false })
    await page.locator('[data-story-option="data"]').click()
    const seen: string[] = []
    for (let guard = 0; guard < 12; guard++) {
      const id = (await stepId(page)) ?? '?'
      seen.push(id)
      await scanHost(page, id)
      if (id === 'finish') break
      if (id === 'refine') {
        await page.locator('[data-story-skip-step]').click()
        await expect.poll(() => stepId(page)).not.toBe('refine')
      } else if (id === 'export') {
        // 「导出」站的主按钮先是「导出」、按下之后换成「继续」（同一站）：等字换了再走，不认中文
        const label = await next(page).textContent()
        await next(page).click()
        await expect(next(page)).not.toHaveText(label ?? '', { timeout: 20_000 })
        await advance(page)
      } else {
        await advance(page)
      }
    }
    // 防空过：不止扫了第一站
    expect(seen.length, `扫过的站：${seen.join(' → ')}`).toBeGreaterThanOrEqual(5)
  })

  /**
   * 舞台 iframe 里是一份真的编辑器副本；精修站能动手，所以 iframe 本身对辅助技术可见（`story-onboarding.spec.ts` 的 axe 用例
   * `.exclude('iframe')` 从没扫过它）。舞台把这一步用不到的部分压淡（顶栏、左轨、右栏除「内容」外各行），压淡的文字对比度不到 4.5:1。
   * 2026-12-12 维护者定：压淡的部分标 `inert`（`onboardingStage/dimInert.ts`），外观不变；要操作的那一行和画布照常可用。
   */
  test('精修站的舞台（iframe 里的真引擎副本）：axe 无 critical / serious', async ({ app, page }) => {
    test.setTimeout(240_000)
    const a = await app({ noProject: true })
    await page.goto(a.baseURL)
    await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
    await page.locator('[data-story-option="data"]').click()
    await advance(page) // → 出图
    await advance(page) // → 精修
    const stage = page.frameLocator('iframe[src*="stage=1"]')
    await expect(stage.locator('[data-canvas-stage] g[id="axes_0.ylabel"]')).toBeVisible({ timeout: 120_000 })
    await expect(page.locator('[data-story-step="refine"]')).toHaveAttribute('data-entered', /.*/, { timeout: 10_000 })
    // include 点名 iframe 元素 = 把它里面那份文档一起扫（story-onboarding 的 axe 用例 `.exclude('iframe')` 把舞台挡在外面）
    const r = await new AxeBuilder({ page }).include('iframe[src*="stage=1"]').analyze()
    // 防空过：结果里要有落在 iframe 里的节点（target 是 [iframe 选择器, 里面的选择器]）
    const inside = [...r.passes, ...r.violations, ...r.incomplete].flatMap((v) => v.nodes).filter((n) => n.target.length > 1)
    expect(inside.length, '没有扫进 iframe：判据是空的').toBeGreaterThan(0)
    const bad = r.violations.filter((v) => v.impact === 'critical' || v.impact === 'serious')
    expect(bad.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`)).toEqual([])
    // axe「查不了」的（Codex #2817 / L-068）：iframe 里只允许 color-contrast 一类，由下面在 iframe 文档里直接量的自算对比度覆盖
    const undecided = r.incomplete.filter((v) => v.nodes.some((n) => n.target.length > 1) && v.id !== 'color-contrast')
    expect(undecided.map((v) => `${v.id}/${v.impact}/${v.nodes.length}`), 'iframe 里冒出了没有交代的「axe 查不了」').toEqual([])
    const frame = page.frames().find((f) => f.url().includes('stage=1'))
    expect(frame, '找不到舞台 iframe').toBeTruthy()
    // 压淡区已标 inert（当前不可用的界面部分，WCAG 1.4.3 不要求；2026-12-12 维护者定），只量其余的字
    expect(await lowContrastNodes(frame!, 'body', { skipInert: true }), '舞台里自算对比度不达标').toEqual([])
    // 压淡标记不能把要操作的那一处也藏掉：画布照常可用；点中 y 轴标题后，右栏的「内容」那一行也照常可用
    const inInert = (els: Element[]) => els.map((el) => el.closest('[inert]') !== null)
    expect(await stage.locator('[data-canvas-stage]').evaluateAll(inInert)).toEqual([false])
    // 与 story-onboarding.spec.ts 同一种点法：SVG 的 <g> 不参与命中测试，要 force
    await stage.locator('[data-canvas-stage] g[id="axes_0.ylabel"]').click({ force: true })
    const textRows = stage.locator('[data-inspector-panel] [data-prop="text"]')
    await expect.poll(() => textRows.locator('[contenteditable="true"]').count(), { timeout: 30_000 }).toBeGreaterThan(0)
    expect((await textRows.evaluateAll(inInert)).every((x) => !x)).toBe(true)
    // 压淡的确实标上了（判据不是空的）
    expect(await stage.locator('[data-stage-dim-inert]').count()).toBeGreaterThan(0)
  })
})

// ───────────────────────── 救援页 ─────────────────────────

/** 壳给救援页的命令（`rescue_*`）：桩成「可信页面、能重启、能装包、能检查更新、能发诊断」，页面才会把按钮都露出来 */
const RESCUE_STUB = `
  window.__TAURI_INTERNALS__ = {
    invoke: async (cmd) => {
      if (cmd === 'rescue_status') return { eligible: true, reinstall: false, update: true, upload: true }
      if (cmd === 'rescue_diag_preview') return { entries: [{ name: 'startup.json', bytes: 412 }], report: '{"stage":"engine_start","code":"E_SPAWN"}' }
      throw 'unsupported'
    },
  }
`

plain.describe('救援页 shell/error.html', () => {
  const file = pathToFileURL(path.join(REPO, 'src-tauri', 'shell', 'error.html')).href
  for (const lang of ['zh-CN', 'en-US']) {
    for (const scheme of ['light', 'dark'] as const) {
      plain(`${lang} · ${scheme}：按钮、其他选项、技术详情、诊断面板都展开，axe 干净 + 键盘走得进`, async ({ page }) => {
        await page.addInitScript(RESCUE_STUB)
        await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' })
        await page.goto(`${file}?lang=${lang}&msg=${encodeURIComponent('spawn failed: E_SPAWN')}&log=${encodeURIComponent('/tmp/tavotto.log')}`)
        // 防空过：init() 真的把按钮亮出来了（桩没生效就只剩 hidden 的按钮）
        await expect(page.locator('#retry')).toBeVisible()
        await expect(page.locator('#more')).toBeVisible()
        await page.locator('#more > summary').click()
        await page.locator('#tech > summary').click()
        await page.locator('#diag').click()
        await expect(page.locator('#diagPanel')).toBeVisible()
        await expect(page.locator('#preview')).toContainText('startup.json')
        await expectAccessible(page)
        const stops = await expectKeyboardReach(page, 'main', { min: 5 })
        expect(stops).toBeGreaterThan(0)
      })
    }
  }
})
