import type { Page } from '@playwright/test'
import { expect, ONBOARDING_FLOW_VERSION, showAllProjects, test } from './fixtures'
import { horizontalOffenders } from './overflow'

/**
 * 主页（没有打开项目时的整屏）：新手版 / 老手版在真浏览器里的版式与三条导入路径。
 *
 * jsdom 量不到的在这里量：窄窗口（~900px）与宽窗口都不横向溢出；拖放是真的
 * `DragEvent` + `DataTransfer`（浏览器不给本机路径 → 退回目录浏览器，并说清是哪个文件）；
 * 老手版的示例按钮只打开示例项目、不重开教程（onboarding 仍是 completed）。
 */

/** 本机 onboarding 那一格：走完了教程 → 老手版（格式见 store/onboardingStore） */
const COMPLETED = JSON.stringify({
  schemaVersion: 1,
  flowVersion: ONBOARDING_FLOW_VERSION,
  status: 'completed',
  currentStep: null,
  completedSteps: [],
  skippedSteps: [],
  hintSeen: {},
  startedAt: 1,
  completedAt: 2,
  tutorialProjectId: null,
  tutorialDocumentId: null,
  pausedBy: null,
})

async function asReturningUser(page: Page) {
  await page.addInitScript((blob) => window.localStorage.setItem('tavotto.onboarding', blob), COMPLETED)
}

/**
 * 「从数据到图」默认开（1.0）：首页先按本机缓存（缺省当关）画一版旧的，后台问到能力后再换成带「只有数据，还没有图」入口卡的版（`tafFlagStore`）。
 * 量版式之前必须等这次换版落定——开着：等入口卡出现；显式关着：等那次能力请求回来，且没有入口卡冒出来（不用 sleep，只等可观测的条件）。
 * `caps` 要在触发首页挂载的动作之前用 `watchCapabilities` 登记，免得响应已经过去才开始等。
 */
const watchCapabilities = (page: Page) =>
  page.waitForResponse((r) => r.url().includes('/api/ai/capabilities'), { timeout: 20_000 }).catch(() => null)

async function homeSettled(page: Page, dataFigure: boolean, caps: Promise<unknown>) {
  if (dataFigure) {
    await expect(page.locator('[data-home-entry="data"]')).toBeVisible()
    await expect(page.locator('[data-home-narrative]')).toHaveCount(0)
    return
  }
  await caps
  await expect(page.locator('[data-home-entry]')).toHaveCount(0)
}

/** 两种首页：缺省（数据出图开着，产品默认）与显式关掉（`ai.data_figure.enabled=false`）；每条首页用例两种都看护 */
const HOME_MODES = [
  { dataFigure: true, tag: '数据出图开（缺省）' },
  { dataFigure: false, tag: '数据出图关' },
] as const

for (const { dataFigure, tag: modeTag, width } of HOME_MODES.flatMap((m) => [900, 1440].map((width) => ({ ...m, width })))) {
  test(`新手版 ${width}px（${modeTag}）：拖放区与两个主动作都在、没有三步说明卡，不横向溢出`, async ({ app, page }) => {
    await page.setViewportSize({ width, height: 800 })
    const a = await app({ noProject: true, dataFigure: dataFigure ? undefined : false })
    const caps = watchCapabilities(page)
    await page.goto(a.baseURL)
    await homeSettled(page, dataFigure, caps)
    const main = page.locator('main[data-home-variant="newcomer"]')
    await expect(main).toBeVisible()
    await expect(main.locator('ol > li')).toHaveCount(0)
    await expect(main.locator('[data-home-dropzone]')).toBeVisible()
    await expect(page.getByRole('button', { name: '用示例学一遍（带引导）' })).toBeVisible()
    await expect(page.getByRole('button', { name: '导入我的脚本' })).toBeVisible()
    expect(await horizontalOffenders(page, 'main')).toEqual([])
  })

  test(`老手版 ${width}px（${modeTag}）：拖放区 + 示例按钮，不横向溢出`, async ({ app, page }) => {
    await asReturningUser(page)
    await page.setViewportSize({ width, height: 800 })
    const a = await app({ noProject: true, dataFigure: dataFigure ? undefined : false })
    const caps = watchCapabilities(page)
    await page.goto(a.baseURL)
    await homeSettled(page, dataFigure, caps)
    await expect(page.locator('main[data-home-variant="returning"]')).toBeVisible()
    await expect(page.locator('[data-home-dropzone]')).toBeVisible()
    await expect(page.locator('[data-home-sample]')).toBeVisible()
    expect(await horizontalOffenders(page, 'main')).toEqual([])
  })
}

test('老手版「使用示例脚本试试看」：打开示例项目，不弹引导，onboarding 仍是 completed', async ({ app, page }) => {
  test.setTimeout(120_000)
  await asReturningUser(page)
  await page.setViewportSize({ width: 1400, height: 900 })
  const a = await app({ noProject: true })
  await page.goto(a.baseURL)
  await page.locator('[data-home-sample]').click()
  await expect(page.getByRole('button', { name: '导出', exact: true })).toBeVisible({ timeout: 60_000 })
  await expect(page.locator('[data-card="Fig1_kinetics.pdf"]')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('[data-onboarding-coachmark]')).toHaveCount(0)
  expect(
    await page.evaluate(() => JSON.parse(localStorage.getItem('tavotto.onboarding') ?? '{}').status),
  ).toBe('completed')
})

test('拖放一个 .py（浏览器不给路径）：说清是哪个文件，退回「选择脚本所在的文件夹」', async ({ app, page }) => {
  await asReturningUser(page)
  const a = await app({ noProject: true })
  await page.goto(a.baseURL)
  const zone = page.locator('[data-home-dropzone]')
  await expect(zone).toBeVisible()
  const dt = await page.evaluateHandle(() => {
    const d = new DataTransfer()
    d.items.add(new File(['import matplotlib\n'], 'figure.py', { type: 'text/x-python' }))
    return d
  })
  await zone.dispatchEvent('dragenter', { dataTransfer: dt })
  await expect(zone).toHaveAttribute('data-dragging', 'true')
  await expect(zone).toContainText('松开即可导入')
  await zone.dispatchEvent('drop', { dataTransfer: dt })
  await expect(page.getByText('「figure.py」')).toBeVisible()
  await expect(page.locator('[data-dialog]')).toContainText('选择脚本所在的文件夹')
  await expect(zone).not.toHaveAttribute('data-dragging', 'true')
})

test('拖放的不是 .py：报错，不开任何窗口', async ({ app, page }) => {
  await asReturningUser(page)
  const a = await app({ noProject: true })
  await page.goto(a.baseURL)
  const dt = await page.evaluateHandle(() => {
    const d = new DataTransfer()
    d.items.add(new File(['%PDF'], 'fig.pdf', { type: 'application/pdf' }))
    return d
  })
  await page.locator('main').dispatchEvent('drop', { dataTransfer: dt })
  await expect(page.getByRole('alert')).toContainText('fig.pdf')
  await expect(page.locator('[data-dialog]')).toHaveCount(0)
})

test('「全部项目」与返回主页', async ({ app, page }) => {
  const a = await app({ noProject: true })
  await page.goto(a.baseURL)
  await showAllProjects(page)
  await expect(page.getByRole('button', { name: '新建项目' })).toBeVisible()
  await expect(page.locator('[data-onboarding-anchor="tutorial-entry"]')).toHaveCount(1)
  await page.locator('[data-home-back]').click()
  await expect(page.locator('main[data-home-variant="newcomer"]')).toBeVisible()
})

/**
 * 首页最近项目卡的克制浮起（`<Card lift>`，宪法第二十五节登记豁免）：真浏览器里量——
 * hover / 键盘聚焦 = translateY 恰为 -2px（整数像素）+ scale 1.015 + 阴影升档，按下回落到 0，
 * 兄弟卡与自己的布局盒一动不动（transform 不影响布局，这里量出来而不是信），
 * reduced-motion 下不位移只换阴影，切换项目中（置灰）不浮起。
 */
test('最近项目卡 lift：hover/聚焦 -2px + scale 1.015 + 阴影升档、按下回落、兄弟零位移、reduced-motion 只换阴影、置灰不浮起', async ({
  app,
  page,
  browserName,
}) => {
  const now = Date.now()
  const recent = ['kinetics', 'poster', 'thesis-ch3'].map((n, i) => ({
    path: `/Users/me/Documents/${n}`,
    name: n,
    last_opened: now - 3600_000 * (i + 1),
    exists: true,
    current: false,
  }))
  await page.route('**/api/projects/recent', (r) => r.fulfill({ json: { recent, pinned: [] } }))
  let hold = false
  await page.route('**/api/projects/open', async (r) => {
    if (!hold) await r.continue() // hold 之后永不应答：switching 一直亮着
  })
  await page.setViewportSize({ width: 1200, height: 800 })
  const a = await app({ noProject: true })
  await page.goto(a.baseURL)
  const cards = page.locator('[data-home-recent] [data-card]')
  await expect(cards).toHaveCount(3)
  await page.mouse.move(2, 2)

  const state = (i: number) =>
    cards.nth(i).evaluate((el) => {
      const cs = getComputedStyle(el)
      return { translate: cs.translate, scale: cs.scale, shadow: cs.boxShadow }
    })
  /** 每张卡自己所在 li 的布局盒（transform 不影响）与卡本身的 boundingBox（含 transform） */
  const layout = () =>
    page.evaluate(() =>
      [...document.querySelectorAll<HTMLElement>('[data-home-recent]')].map((li) => {
        const r = li.getBoundingClientRect()
        const c = li.querySelector<HTMLElement>('[data-card]')!.getBoundingClientRect()
        return { li: [r.x, r.y, r.width, r.height], card: [c.x, c.y, c.width, c.height] }
      }),
    )
  const rest = await layout()
  const restState = await state(1)
  expect(restState.translate).toBe('0px') // 恒等变换（不是 none：none ↔ 非 none 的切换会让每次 hover 重排一次）
  expect(restState.scale).toBe('1')

  // ---- hover：恰好 -2px + scale 1.015，阴影升档，其余卡与自己的 li 不动
  await cards.nth(1).locator('button').first().hover()
  await expect.poll(async () => (await state(1)).translate).toBe('0px -2px')
  await expect.poll(async () => Number((await state(1)).scale)).toBeCloseTo(1.015, 3)
  const hov = await state(1)
  expect(hov.shadow, '阴影应当升一档').not.toBe(restState.shadow)
  const lifted = await layout()
  rest.forEach((r, i) => {
    expect(lifted[i].li, `li ${i} 的布局盒`).toEqual(r.li)
    // 缩放绕中心：上移 2px 之外，上下各多出 (scale-1)×高/2；横向各多出 (scale-1)×宽/2
    if (i === 1) {
      const [x, y, w, h] = r.card
      const k = 0.015
      expect(lifted[i].card[0]).toBeCloseTo(x - (w * k) / 2, 0)
      expect(lifted[i].card[1]).toBeCloseTo(y - 2 - (h * k) / 2, 0)
      expect(lifted[i].card[2]).toBeCloseTo(w * (1 + k), 0)
    }
    else expect(lifted[i].card, `兄弟卡 ${i}`).toEqual(r.card)
  })
  // 放大溢出量小于卡间距：浮起的卡不盖住邻卡（横向相邻，右 / 左缘之间仍留空）
  const [h0, h1, h2] = lifted.map((l) => l.card)
  expect(h1[0], '与左邻卡的间隙').toBeGreaterThan(h0[0] + h0[2])
  expect(h2[0], '与右邻卡的间隙').toBeGreaterThan(h1[0] + h1[2])

  // ---- hover 不引发重排（chromium CDP）：translate 若在 none ↔ 非 none 间切换，Blink 每次 hover 重排一次（实测 +1 / hover）；
  // 静止态写恒等位移后只剩合成 / 绘制。10 次 hover 的 LayoutCount 增量必须 ≤2（排除偶发的字体 / 图像回流）
  if (browserName === 'chromium') {
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Performance.enable')
    const layouts = async () =>
      (await cdp.send('Performance.getMetrics')).metrics.find((m) => m.name === 'LayoutCount')!.value
    // 用 mouse.move 而不是 locator.hover()：后者会在动画进行中读几何（actionability 检查），自己就强制重排、污染计数
    const centers = await Promise.all(
      [0, 1, 2].map(async (i) => {
        const b = (await cards.nth(i).locator('button').first().boundingBox())!
        return { x: b.x + b.width / 2, y: b.y + b.height / 2 }
      }),
    )
    await page.mouse.move(2, 2)
    await page.waitForTimeout(400)
    const before = await layouts()
    for (let i = 0; i < 10; i++) {
      const c = centers[i % 3]
      await page.mouse.move(c.x, c.y)
      await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    }
    expect((await layouts()) - before, '10 次 hover 的重排次数').toBeLessThanOrEqual(2)
    await page.mouse.move(2, 2)
    await expect.poll(async () => (await state(1)).translate).toBe('0px')
  }

  // ---- 按下回落到 0
  await page.mouse.down()
  await expect.poll(async () => (await state(1)).translate).toMatch(/^(0px|0px 0px)$/)
  await expect.poll(async () => Number((await state(1)).scale)).toBeCloseTo(1, 3)
  await page.mouse.move(2, 2)
  await page.mouse.up()
  await expect.poll(async () => (await state(1)).translate).toBe('0px')

  // ---- 键盘聚焦同样浮起（WebKit：程序化聚焦不算 :focus-visible、Tab 又不停在按钮上，这一步只在 chromium 量）
  if (browserName !== 'webkit') {
    // 键盘模态：先按一下键盘，再聚焦——WebKit 的 Tab 默认不停在按钮上（需 Option+Tab），这里不赌 Tab 的落点
    await page.keyboard.press('Shift')
    await cards.nth(2).locator('button').first().focus()
    await expect(cards.nth(2).locator('button').first()).toBeFocused()
    await expect.poll(async () => (await state(2)).translate).toBe('0px -2px')
    await cards.nth(2).locator('button').first().blur()
  }

  // ---- reduced-motion：不位移，阴影照样升档
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await cards.nth(0).locator('button').first().hover()
  await expect.poll(async () => (await state(0)).shadow).not.toBe(restState.shadow)
  expect((await state(0)).translate).toBe('0px')
  expect((await state(0)).scale, 'reduced-motion 不缩放').toBe('1')
  await page.emulateMedia({ reducedMotion: 'no-preference' })

  // ---- 切换中（置灰）：hover 不浮起
  hold = true
  await cards.nth(0).locator('button').first().click()
  await expect(cards.nth(0)).toHaveAttribute('data-disabled', 'true')
  await cards.nth(1).locator('button').first().hover({ force: true })
  await page.waitForTimeout(400)
  expect((await state(1)).translate, '置灰的卡没有位移样式').toBe('none')
  expect((await state(1)).shadow).toBe(restState.shadow)
})

/**
 * 首页自适应布局（用户 2026-10-21：「拉伸的时候，里面的元素很不好看」）：窗口变高 / 宽 / 矮 / 窄都要好看。
 * 判据全是真布局量出来的：无横向溢出；放得下时内容块在顶行以下的可用高度里垂直居中（上下留白差不超过窗高 5%）；
 * 段与段之间不重叠；Logo 与下一句之间不挤（≥16px）；「返回当前项目」按钮盒右缘与内容列（拖放区）右缘对齐。
 */
const ADAPTIVE_SIZES: Array<[number, number]> = [
  [1000, 560],
  [1000, 730],
  [1280, 800],
  [1440, 900],
  [1920, 1200],
  [800, 600],
  [800, 420],
  [600, 700],
]

for (const { dataFigure, tag: modeTag, count } of HOME_MODES.flatMap((m) => [1, 3, 6].map((count) => ({ ...m, count })))) {
  test(`首页自适应（${modeTag}）：${count} 个最近项目，各视口无溢出、垂直居中、间距不挤、返回链接与内容列右缘对齐`, async ({ app, page }) => {
    test.setTimeout(240_000)
    await asReturningUser(page)
    const recent = Array.from({ length: count }, (_, i) => ({
      path:
        i === 0
          ? '/Users/qingqin/Library/CloudStorage/坚果云-24110190013@m.fudan.edu.cn/' + '实验数据汇总绘图脚本最终版'.repeat(4)
          : `/Users/me/Documents/p${i}`,
      name: i === 0 ? '图表项目' : `p${i}`,
      last_opened: Date.now() - 3600_000 * (i + 1),
      exists: true,
      current: false,
    }))
    await page.route('**/api/projects/recent**', (r) => r.fulfill({ json: { recent, pinned: [] } }))
    await page.setViewportSize({ width: 1200, height: 800 })
    const a = await app({ dataFigure: dataFigure ? undefined : false }) // 有打开的项目：首页右上角才有「返回当前项目」
    const caps = watchCapabilities(page)
    await page.goto(a.baseURL)
    await page.locator('[data-home-button]').click()
    await expect(page.locator('main[data-home-variant="returning"]')).toBeVisible()
    await homeSettled(page, dataFigure, caps) // 先画旧版、能力回来才换版：换版落定后再量
    await expect(page.locator('[data-home-back-current]')).toBeVisible()
    await expect(page.locator('[data-home-recent]')).toHaveCount(Math.min(count, 5))

    for (const [width, height] of ADAPTIVE_SIZES) {
      await page.setViewportSize({ width, height })
      const geometry = () =>
        page.evaluate((dataFigure) => {
          const content = document.querySelector<HTMLElement>('[data-home-content]')!
          const main = document.querySelector<HTMLElement>('main')!
          const bar = content.previousElementSibling!.getBoundingClientRect()
          const kids = [...content.children].map((c) => c.getBoundingClientRect())
          const top = Math.min(...kids.map((k) => k.top))
          const bottom = Math.max(...kids.map((k) => k.bottom))
          const h1 = document.querySelector('main h1')!.getBoundingClientRect()
          // Logo 的下一段：关着 = 叙事句；开着 = 没有叙事句，Logo 底下紧接着就是两张入口卡（取左卡）
          const next = document.querySelector(dataFigure ? '[data-home-entry="data"]' : '[data-home-narrative]')!.getBoundingClientRect()
          const back = document.querySelector<HTMLElement>('[data-home-back-current]')!
          const zone = document.querySelector('[data-home-dropzone]')!.closest('[data-card]')!.getBoundingClientRect()
          return {
            fits: main.scrollHeight <= main.clientHeight + 1,
            topGap: top - bar.bottom,
            bottomGap: window.innerHeight - bottom,
            logoGap: next.top - h1.bottom,
            overlaps: kids.some((k, i) => i > 0 && k.top < kids[i - 1].bottom - 0.5),
            backRight: back.getBoundingClientRect().right,
            zoneRight: zone.right,
            narrowWindow: window.innerWidth,
          }
        }, dataFigure)
      // 轮询到布局稳定（两次取值一致）再断言
      let prev = ''
      await expect
        .poll(async () => {
          const cur = JSON.stringify(await geometry())
          const same = cur === prev
          prev = cur
          return same
        })
        .toBe(true)
      const g = await geometry()
      const tag = `${width}x${height}`
      expect(await horizontalOffenders(page, 'main'), tag).toEqual([])
      expect(g.overlaps, `${tag} 段与段不重叠`).toBe(false)
      expect(g.logoGap, `${tag} Logo 与下一句的间距`).toBeGreaterThanOrEqual(16)
      // 按钮盒右缘 = 内容列（拖放区卡）右缘，容差 3px；不再用 -mr 把按钮顶出列外（那会让上层容器横向溢出）
      expect(Math.abs(g.backRight - g.zoneRight), `${tag} 返回链接右缘对内容列右缘`).toBeLessThanOrEqual(3)
      if (g.fits) {
        // 顶行以下的可用高度里居中：上下留白（扣掉底部 24px 内边距）之差不超过窗高 5%
        expect(Math.abs(g.topGap - (g.bottomGap - 24)), `${tag} 上下留白`).toBeLessThanOrEqual(height * 0.05)
      }
    }
  })
}

// 数据出图开着时拖放区是右边那张入口卡（原来整幅的拖放区一分为二），点阵层照样挂在它上面；两种首页都要看护
for (const { dataFigure, tag: modeTag } of HOME_MODES)
test(
  `拖着文件时拖放区铺上点阵、光标附近更密（画布在内容之下、不推开布局）；松手波纹后画布卸掉（${modeTag}）`,
  { tag: ['@feature:assets.script-is-figure'] },
  async ({ app, page }) => {
    await asReturningUser(page)
    const a = await app({ noProject: true, dataFigure: dataFigure ? undefined : false })
    const caps = watchCapabilities(page)
    await page.goto(a.baseURL)
    await homeSettled(page, dataFigure, caps)
    const zone = page.locator('[data-home-dropzone]')
    await expect(zone).toBeVisible()
    await expect(page.locator('[data-home-dot-field]')).toHaveCount(0) // 静止时不挂
    const before = (await zone.boundingBox())!
    const at = { x: before.x + 120, y: before.y + before.height / 2 }

    // 真浏览器里的文件拖拽：带 File 的 DataTransfer，发在光标下的元素上；浏览器拖动中会持续发 dragover，这里每 50ms 一次
    const fire = (type: string, x: number, y: number) =>
      page.evaluate(
        ({ type, x, y }) => {
          const w = window as unknown as { __dt?: DataTransfer }
          if (!w.__dt) {
            w.__dt = new DataTransfer()
            w.__dt.items.add(new File(['%PDF'], 'fig.pdf', { type: 'application/pdf' }))
          }
          const target = document.elementFromPoint(x, y) ?? document.body
          target.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, dataTransfer: w.__dt }))
        },
        { type, x, y },
      )
    await fire('dragenter', at.x, at.y)
    for (let i = 0; i < 16; i++) {
      await fire('dragover', at.x, at.y)
      await page.waitForTimeout(50)
    }
    const field = page.locator('[data-home-dot-field]')
    await expect(field).toHaveCount(1)
    // 光标附近的着色像素明显多于远处（同一张画布、同样大小的两块）
    const ink = await field.evaluate((cv, { nx, fx, y }) => {
      const c = cv as HTMLCanvasElement
      const ctx = c.getContext('2d')!
      const dpr = c.width / c.clientWidth
      const count = (cx: number) => {
        const d = ctx.getImageData(Math.round((cx - 30) * dpr), Math.round((y - 30) * dpr), Math.round(60 * dpr), Math.round(60 * dpr)).data
        let n = 0
        for (let k = 3; k < d.length; k += 4) if (d[k] > 0) n++
        return n
      }
      return { near: count(nx), far: count(fx) }
    }, { nx: 120, fx: before.width - 80, y: before.height / 2 })
    expect(ink.far).toBeGreaterThan(0) // 稀点铺满整张卡
    expect(ink.near).toBeGreaterThan(ink.far * 2) // 光标附近更密
    expect(await zone.boundingBox()).toEqual(before) // 不推开布局
    // 画布不接事件、叠在内容上用混合模式（浅色 multiply：点落在深字上不显色）；按钮只在挂着时临时成为定位容器
    expect(await field.evaluate((c) => [getComputedStyle(c).pointerEvents, getComputedStyle(c).mixBlendMode])).toEqual(['none', 'multiply'])
    expect(await zone.evaluate((z) => (z as HTMLElement).style.position)).toBe('relative')

    // 松手：波纹播完画布卸掉（这里拖的是 PDF，主页照旧报错，不开窗口）
    await fire('drop', at.x, at.y)
    await expect(page.getByRole('alert')).toContainText('fig.pdf')
    await expect(field).toHaveCount(0, { timeout: 3_000 })
    expect(await zone.evaluate((z) => (z as HTMLElement).getAttribute('style'))).toBeFalsy() // 卸掉后行内样式还原
  },
)
