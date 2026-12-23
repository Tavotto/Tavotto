import AxeBuilder from '@axe-core/playwright'
import { expect, ONBOARDING_FLOW_VERSION, test } from './fixtures'
import type { Page, Request, Route } from '@playwright/test'

/**
 * 故事线新手引导（ADR 0229，替换三步原生教程的 `tutorial.spec.ts`）——只有真浏览器 + 真后端才能回答的那几件：
 *
 *   * 全新用户停在主页时引导自己出现；「跳过，直接进入工作台」之后主页露出来，刷新不再出现；
 *   * 升级的老用户（v4 三步教程已完成）被迁回新手态，同样自动出现一次；
 *   * 数据路从头走到收尾（舞台副本掐断 → 离线快照退路）：收尾主按钮做真实的第一步（浏览器里是目录浏览器），
 *     期间没有打开用户项目 / 示例项目的请求，最近列表不变；
 *   * 接引擎的精修：舞台开出示例副本，改纵轴标题后真重画，左栏换成「已补全单位」；浏览器里开着会话认证时舞台同样接得上；
 *   * 真实布局：1024×680 + 减少动态效果下每一站的主按钮不用滚动就看得见，左栏不横向溢出，切站时站名线路与内容区不上下跳；
 *   * axe：第一站与助手站无 critical / serious。
 */

test.use({ firstRunWelcome: true })

const host = (page: Page) => page.locator('[data-story-host]')
const step = (page: Page) => page.locator('[data-story-step]')
const next = (page: Page) => page.locator('[data-story-next]')
const onboarding = (page: Page) => page.evaluate(() => JSON.parse(localStorage.getItem('tavotto.onboarding') ?? '{}'))
const stepId = (page: Page) => step(page).getAttribute('data-story-step')

/** 引导期间不许出现的请求：打开用户的项目、示例项目（旧教程资源）、运行用户的脚本。舞台自己的副本走 `/api/onboarding-stage/*` 与带副本 pj 的引擎请求，不在主语里 */
const FORBIDDEN = /\/api\/(?:projects\/open|tutorial|run\b|native|prepare)/
function watchRequests(page: Page) {
  const seen: string[] = []
  const on = (r: Request) => {
    const u = new URL(r.url())
    if (u.pathname.startsWith('/api/')) seen.push(`${r.method()} ${u.pathname}`)
  }
  page.on('request', on)
  return { forbidden: () => seen.filter((s) => FORBIDDEN.test(s)), all: () => [...seen], stop: () => page.off('request', on) }
}

/** 掐断舞台副本：引导整程走离线快照（与副本开不出来、逃生口打开时同一条退路） */
const offlineStage = (page: Page) => page.route('**/api/onboarding-stage/open', (r) => r.abort())

/** 在当前站按主按钮，等它换到下一站 */
async function advance(page: Page) {
  const before = await stepId(page)
  await expect(next(page)).toBeEnabled({ timeout: 20_000 })
  await next(page).click()
  await expect.poll(() => stepId(page), { timeout: 20_000 }).not.toBe(before)
}

/** 数据路走到收尾（离线快照）：数据 → 出图 → 精修（跳过这一步）→ 助手（稍后）→ 导出（导出、继续） */
async function walkDataToFinish(page: Page, onStep?: (id: string | null) => Promise<void>) {
  await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
  await page.locator('[data-story-option="data"]').click()
  for (let guard = 0; guard < 12; guard++) {
    const id = await stepId(page)
    await onStep?.(id)
    if (id === 'finish') return
    if (id === 'refine') {
      await page.locator('[data-story-skip-step]').click()
      await expect.poll(() => stepId(page)).toBe('assistant')
      continue
    }
    if (id === 'export') {
      await next(page).click() // 「导出」
      // 按下「导出」有一小段按下态（主按钮还是「导出」）；等它换成「继续」并可按，再走
      await expect(next(page)).toContainText('继续', { timeout: 20_000 })
      await advance(page) // 「继续」
      continue
    }
    await advance(page)
  }
  throw new Error('没有走到收尾')
}

test('第一次打开：主页上自动出现新手引导；「跳过，直接进入工作台」后主页露出来，刷新不再出现', async ({ app, page }) => {
  const a = await app({ noProject: true })
  await page.goto(a.baseURL)
  await expect(host(page)).toBeVisible({ timeout: 30_000 })
  await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
  // 只显示不记「做过选择」
  expect((await onboarding(page)).welcomeSeenAt ?? null).toBeNull()
  await page.locator('[data-story-leave]').click()
  await expect(host(page)).toHaveCount(0)
  await expect(page.locator('[data-home-variant]')).toBeVisible()
  expect(typeof (await onboarding(page)).welcomeSeenAt).toBe('number')
  await page.reload()
  await expect(page.locator('[data-home-variant]')).toBeVisible()
  await page.waitForTimeout(1500)
  await expect(host(page)).toHaveCount(0)
})

test('升级的老用户（v4 三步教程已完成）：迁回新手态，自动出现一次新引导', async ({ app, page }) => {
  const a = await app({ noProject: true })
  await page.addInitScript(() => {
    if (sessionStorage.getItem('seeded')) return
    sessionStorage.setItem('seeded', '1')
    localStorage.setItem(
      'tavotto.onboarding',
      JSON.stringify({ schemaVersion: 1, flowVersion: 4, status: 'completed', completedSteps: ['done'], welcomeSeenAt: 5, completedAt: 9 }),
    )
  })
  await page.goto(a.baseURL)
  // 迁移只在内存里做（读到旧 blob 当场迁回新手态，下一次写入才落盘）：判据是引导真的自己出现了，且停在第一站
  await expect(host(page)).toBeVisible({ timeout: 30_000 })
  await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
  // 做了选择之后写回的是当前流程版本，不再迁移
  await page.locator('[data-story-leave]').click()
  await expect(host(page)).toHaveCount(0)
  expect((await onboarding(page)).flowVersion).toBe(ONBOARDING_FLOW_VERSION)
})

test('数据路走到收尾（离线快照）：收尾「选择数据文件夹」打开目录浏览器；期间不开用户项目、不碰示例项目，最近列表不变', async ({ app, page }) => {
  test.setTimeout(180_000)
  const a = await app({ noProject: true })
  await offlineStage(page)
  await page.goto(a.baseURL)
  const recentBefore = await page.evaluate(async () => (await (await fetch('/api/projects')).json()) as unknown)
  const req = watchRequests(page)
  await walkDataToFinish(page)
  // 引导期间（到收尾页为止）的请求：不开用户项目、不碰示例项目、不跑脚本。收尾之后回到主页，主页自己的请求不在主语里
  req.stop()
  expect(req.forbidden()).toEqual([])
  // 收尾：主按钮是「选择数据文件夹」；点下去引导收起，主页的目录浏览器接着出现（浏览器模式；桌面壳是系统选择器）
  await next(page).click()
  await expect(host(page)).toHaveCount(0)
  await expect(page.locator('[data-dialog="dir-browser"]')).toBeVisible({ timeout: 15_000 })
  const ob = await onboarding(page)
  expect(ob.status).toBe('completed')
  const recentAfter = await page.evaluate(async () => (await (await fetch('/api/projects')).json()) as unknown)
  expect(recentAfter).toEqual(recentBefore)
})

test.describe('从「全部项目」视图打开引导（#2564 Codex P2）', () => {
  // 老用户（不自动出现）从「全部项目」视图里的入口进引导
  test.use({ firstRunWelcome: false })

  test('走完收尾：引导收起、切回主页，目录浏览器当场出现（不排到之后）', async ({ app, page }) => {
    test.setTimeout(180_000)
    const a = await app({ noProject: true })
    await offlineStage(page)
    await page.goto(a.baseURL)
    await page.locator('[data-home-all]').click()
    await expect(page.locator('[data-home-back]')).toBeVisible()
    // 「全部项目」视图里只有它自己的那一个教程入口（主页此刻没挂着）
    await page.locator('[data-onboarding-anchor="tutorial-entry"]').click()
    await expect(host(page)).toBeVisible({ timeout: 30_000 })
    await walkDataToFinish(page)
    await next(page).click()
    await expect(host(page)).toHaveCount(0)
    await expect(page.locator('[data-dialog="dir-browser"]')).toBeVisible({ timeout: 15_000 })
    await expect(page.locator('[data-home-variant]')).toBeVisible()
  })
})

test('接引擎的精修：舞台开出示例副本，改纵轴标题后真重画，左栏换成「已补全单位」', async ({ app, page }) => {
  test.setTimeout(240_000)
  const a = await app({ noProject: true })
  await page.goto(a.baseURL)
  await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
  await page.locator('[data-story-option="data"]').click()
  await advance(page) // → 出图
  const opened = page.waitForResponse((r) => r.url().includes('/api/onboarding-stage/open') && r.status() === 200, { timeout: 60_000 })
  await advance(page) // → 精修
  await opened
  const stage = page.frameLocator('iframe[src*="stage=1"]')
  const ylabel = stage.locator('[data-canvas-stage] g[id="axes_0.ylabel"]')
  await expect(ylabel).toBeVisible({ timeout: 120_000 })
  await ylabel.click({ force: true })
  const field = stage.locator('[data-inspector-panel] [data-prop="text"] [contenteditable="true"]').first()
  await expect(field).toBeVisible({ timeout: 30_000 })
  await field.click()
  await page.keyboard.press('ControlOrMeta+a')
  await page.keyboard.insertText('Conversion (–)')
  const rendered = page.waitForResponse((r) => r.url().includes('/api/engine/render') && r.request().method() === 'POST', { timeout: 60_000 })
  await field.evaluate((el) => (el as HTMLElement).blur())
  await rendered
  await expect(page.locator('[data-story-step] h1')).toContainText('已补全单位', { timeout: 30_000 })
  await expect(next(page)).toBeEnabled()
})

test('浏览器里打开的完整应用（开着会话认证）：舞台 iframe、会话 cookie 与副本端点都正常，精修接上引擎', async ({ app, page }) => {
  test.setTimeout(240_000)
  const a = await app({ noProject: true, auth: true })
  const stageStatuses: number[] = []
  page.on('response', (r) => {
    if (r.url().includes('/api/onboarding-stage/')) stageStatuses.push(r.status())
  })
  await page.goto(a.loginURL!)
  await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
  await page.locator('[data-story-option="data"]').click()
  await advance(page) // → 出图
  await advance(page) // → 精修
  // 舞台 iframe 与外层同源，带着同一份会话 cookie：副本开得出来，画布上真画出了那张图
  const stage = page.frameLocator('iframe[src*="stage=1"]')
  await expect(stage.locator('[data-canvas-stage] g[id="axes_0.ylabel"]')).toBeVisible({ timeout: 120_000 })
  expect(stageStatuses.length).toBeGreaterThan(0)
  expect(stageStatuses.every((s) => s === 200), JSON.stringify(stageStatuses)).toBe(true)
})

test('精修站接引擎那一拍：渲染慢时画布上一直是图（快照那张钉住，直到副本的图画出来），不露「双击即可编辑」的占位', async ({ app, page }) => {
  test.setTimeout(240_000)
  // 舞台页里每 25 ms 看一次：占位框可见、或者画布上既没有画好的图也没有钉住的那一帧，都记下来（`__armed` 之后才算）
  await page.addInitScript(() => {
    if (!location.search.includes('stage=1')) return
    const w = window as unknown as { __gaps: string[]; __armed: boolean }
    w.__gaps = []
    w.__armed = false
    setInterval(() => {
      if (!w.__armed) return
      const visible = [...document.querySelectorAll('[data-runtime-placeholder]')].some((e) => getComputedStyle(e).visibility !== 'hidden')
      if (visible) w.__gaps.push('placeholder')
      const hold = !!document.querySelector('[data-stage-figure-hold]')
      const shown = [...document.querySelectorAll<HTMLElement>('[data-object-id] [data-display]')].some(
        (d) => !!d.querySelector('[data-element-svg], img') && !d.querySelector('[data-runtime-placeholder]') && (d.firstElementChild as HTMLElement | null)?.style.opacity !== '0',
      )
      if (!shown && !hold) w.__gaps.push('blank')
    }, 25)
  })
  const a = await app({ noProject: true })
  // Windows 上冷启动的样子：副本开得慢一点、引擎出图慢 1.5 s
  const slow = (ms: number) => (r: Route) => setTimeout(() => void r.continue().catch(() => undefined), ms)
  await page.route('**/api/onboarding-stage/open', slow(1500))
  await page.route(/\/api\/(engine|runtime)\//, slow(1500))
  await page.goto(a.baseURL)
  await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
  await page.locator('[data-story-option="data"]').click()
  await advance(page) // → 出图
  const opened = page.waitForResponse((r) => r.url().includes('/api/onboarding-stage/open') && r.status() === 200, { timeout: 60_000 })
  await advance(page) // → 精修
  const stageFrame = () => page.frames().find((f) => f.url().includes('stage=1'))!
  const stage = page.frameLocator('iframe[src*="stage=1"]')
  // 快照那张图上屏之后开始看（副本还在开：上面压慢了 1.5 s）
  await expect(stage.locator('[data-object-id] [data-element-svg]').first()).toBeVisible({ timeout: 30_000 })
  await stageFrame().evaluate(() => ((window as unknown as { __armed: boolean }).__armed = true))
  await opened
  // 副本的图画出来：纵轴标题是真引擎画的那一份（可点）
  await expect(stage.locator('[data-canvas-stage] g[id="axes_0.ylabel"]')).toBeVisible({ timeout: 120_000 })
  await expect(stage.locator('[data-stage-figure-hold]')).toHaveCount(0, { timeout: 10_000 })
  const gaps = await stageFrame().evaluate(() => (window as unknown as { __gaps: string[] }).__gaps)
  expect([...new Set(gaps)], `出现过 ${gaps.length} 次`).toEqual([])
})

type HeldRender = {
  release: () => void
  read: number
  delivered: number
}

for (const fault of ['首图无回应', '副本回收', '成功晚到'] as const) {
  test(`精修站接引擎后又退回离线：${fault}，迟到的渲染不替换快照、不出现白框（#2667）`, async ({ app, page }) => {
    test.setTimeout(180_000)
    // 舞台页记下外层最后一条命令要不要接引擎（`live`）：退回离线 = 外层发来 live 为空的命令
    await page.addInitScript(() => {
      if (!location.search.includes('stage=1')) return
      const w = window as unknown as { __live: unknown }
      w.__live = undefined
      window.addEventListener('message', (e) => {
        const d = e.data as { type?: unknown; live?: unknown } | null
        if (d?.type === 'tavotto-stage') w.__live = d.live ?? null
      })
    })
    const a = await app({ noProject: true })
    if (fault === '成功晚到') {
      await page.addInitScript(() => {
        if (!location.search.includes('stage=1')) return
        const w = window as Window & { __held?: HeldRender }
        let release!: () => void
        const held = new Promise<void>((resolve) => { release = resolve })
        const audit = w.__held = { release, read: 0, delivered: 0 }
        const send = window.fetch.bind(window)
        window.fetch = async (input, init) => {
          const response = await send(input, init)
          if (response.status !== 200 || new URL(response.url).pathname !== '/api/engine/render') return response
          // 先真正读完这次请求的 SVG 和 manifest。此后即使收到取消，成功的 JSON 仍会交回应用。
          const json = response.json.bind(response)
          response.json = async () => {
            const result = await json()
            if (!result?.svg || !result?.manifest) throw new Error('没有可显示的渲染结果')
            audit.read++
            await held
            audit.delivered++
            return result
          }
          return response
        }
      })
    }
    // 副本打开、首图可用与迟到的回包是三件事。
    let release!: () => void
    const held = new Promise<void>((resolve) => { release = resolve })
    let renderSeen!: (r: Request) => void
    const seen = new Promise<Request>((resolve) => { renderSeen = resolve })
    await page.route('**/api/engine/render**', async (route) => {
      renderSeen(route.request())
      if (fault !== '成功晚到') await held
      await route.continue().catch(() => undefined)
    })
    await page.goto(a.baseURL)
    await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
    await page.locator('[data-story-option="data"]').click()
    await advance(page) // → 出图
    await advance(page) // → 精修
    const request = await seen
    const stageFrame = request.frame()
    expect(stageFrame.url()).toContain('stage=1')
    const stage = page.frameLocator('iframe[src*="stage=1"]')
    const snapshot = stage.locator('[data-canvas-stage] g[id="axes_0.ylabel"]')
    // 不假设首图旁边一定还会读一张缩略图。用同一副本的请求通过真实舞台隔离层触发回收。
    try {
      if (fault === '副本回收') {
        const pj = new URL(request.url()).searchParams.get('pj')
        if (!pj) throw new Error('没有拿到示例副本')
        const path = `/api/panels?pj=${encodeURIComponent(pj)}`
        await page.route(url => url.pathname + url.search === path, route => route.fulfill({
          status: 409, json: { code: 'no_project' },
        }), { times: 1 })
        expect(await stageFrame.evaluate(async url => (await fetch(url)).status, path)).toBe(409)
      }
      await expect.poll(() => stageFrame.evaluate(() => (window as unknown as { __live: unknown }).__live), { timeout: 30_000 }).toBeNull()
      await expect(snapshot).toBeVisible({ timeout: 30_000 })
      // 从放行前开始逐帧核对，不能让两次抽样之间闪过的占位符漏掉。
      await stageFrame.evaluate(() => {
        const audit = { count: 0, gap: '', running: true }
        Object.assign(window, { __snapshotAudit: audit })
        function sample() {
          if (!audit.running) return
          const q = (s: string) => document.querySelectorAll(s).length
          const svg = q('[data-canvas-stage] [data-element-svg]')
          const placeholder = q('[data-runtime-placeholder]')
          const ylabel = q('[data-canvas-stage] g[id="axes_0.ylabel"]')
          audit.count++
          if (!audit.gap && (svg !== 1 || placeholder || ylabel !== 1)) {
            audit.gap = JSON.stringify({ frame: audit.count, svg, placeholder, ylabel })
          }
          requestAnimationFrame(sample)
        }
        sample()
      })
    } finally {
      release()
    }
    // 本次渲染确已结束（回包或在舞台作废时被取消），不能被另一份渲染的结束事件提前唤醒。
    const response = await request.response()
    if (response) await response.finished()
    else expect(request.failure()).not.toBeNull()
    if (fault === '成功晚到') {
      expect(response?.status()).toBe(200)
      const read = await stageFrame.evaluate(() => {
        const audit = (window as Window & { __held?: HeldRender }).__held
        if (!audit) throw new Error('没有记录到首图响应')
        const counts = [audit.read, audit.delivered]
        audit.release()
        return counts
      })
      expect(read).toEqual([1, 0])
      await expect.poll(() => stageFrame.evaluate(() => (window as Window & { __held?: HeldRender }).__held?.delivered)).toBe(1)
    }
    // 晚到的那次回包落地之后再看一段：快照那张图一直在，占位框没有出现
    for (let i = 0; i < 12; i++) {
      await page.waitForTimeout(250)
      const scene = await stageFrame.evaluate(() => {
        const q = (s: string) => document.querySelectorAll(s).length
        return { svg: q('[data-canvas-stage] [data-element-svg]'), placeholder: q('[data-runtime-placeholder]'), ylabel: q('[data-canvas-stage] g[id="axes_0.ylabel"]') }
      })
      expect(scene, `回包落地后 ${(i + 1) * 250} ms`).toEqual({ svg: 1, placeholder: 0, ylabel: 1 })
    }
    const audit = await stageFrame.evaluate(() => {
      const result = (window as unknown as { __snapshotAudit: { running: boolean; count: number; gap: string } }).__snapshotAudit
      result.running = false
      return result
    })
    expect(audit.count).toBeGreaterThan(1)
    expect(audit.gap).toBe('')
  })
}

for (const motion of ['no-preference', 'reduce'] as const) {
  test.describe(`精修站露出之后取景不再变（${motion === 'reduce' ? '减少动态效果' : '普通动态'}）`, () => {
    test.use({ contextOptions: { reducedMotion: motion } })

    test('露出之后缩放与图宽都不再变（偏差 > 5% 的帧数为 0），缩放在 100%–200%（引擎压慢、chromium 上 CPU 降速 4 倍）', async ({ app, page, browserName }, testInfo) => {
      test.setTimeout(240_000)
      await page.setViewportSize({ width: 1024, height: 688 })
      // 舞台页每 20 ms 记一次缩放胶囊与画布上图的宽；外层记精修站舞台窗口露出（不再是透明）的时刻。两边同一台机器的 Date.now()。
      // 减少动态效果下以前换站根本不遮舞台（Lab 打包版 Windows：系统关了动画，进站 177% → 142% 全程可见）
      await page.addInitScript(() => {
        const w = window as unknown as { __z: [number, number, number, boolean][]; __detail: string[]; __vis: number | null }
        if (location.search.includes('stage=1')) {
          w.__z = []
          w.__detail = []
          let last = ''
          setInterval(() => {
            const z = (document.querySelector('[data-zoom-menu]')?.textContent ?? '').match(/(\d+)%/)?.[1]
            const objs = [...document.querySelectorAll<HTMLElement>('[data-canvas-stage] [data-object-id]')]
            const hold = document.querySelector<HTMLElement>('[data-stage-figure-hold]')
            // 用户看到的那张图：钉住那一帧在时是它（盖在原图的位置与外框上），否则是画布上最大的那个对象
            const fig = hold ? hold.getBoundingClientRect().width : (objs.map((e) => e.getBoundingClientRect().width).sort((a, b) => b - a)[0] ?? 0)
            if (z) w.__z.push([Date.now(), Number(z), Math.round(fig), !!hold])
            // 失败时的逐帧明细：世界层变换、每个对象（id、外框、显示状态）、钉住那一帧的外框
            const line = [
              `z=${z ?? '-'}`,
              `world=${document.querySelector<HTMLElement>('[data-world-transform]')?.style.transform ?? '-'}`,
              `objs=${objs.map((e) => { const r = e.getBoundingClientRect(); return `${e.getAttribute('data-object-id')}:${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.width)}x${Math.round(r.height)}:${e.querySelector('[data-display]')?.getAttribute('data-display') ?? '-'}` }).join(' ')}`,
              `hold=${hold ? (() => { const r = hold.getBoundingClientRect(); return `${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.width)}x${Math.round(r.height)}` })() : '-'}`,
            ].join(' ')
            if (line !== last) { w.__detail.push(`${Date.now()} ${line}`); last = line }
          }, 20)
          return
        }
        w.__vis = null
        setInterval(() => {
          const win = document.querySelector<HTMLElement>('[data-story-window]')
          const step = document.querySelector('[data-story-step]')?.getAttribute('data-story-step')
          // 真实可见 = 舞台已报 ready（样式表里 data-ready=0 时整扇窗是透明的）且没被换组压成内联 opacity:0
          if (w.__vis == null && step === 'refine' && win && win.dataset.ready === '1' && win.style.opacity !== '0') w.__vis = Date.now()
        }, 10)
      })
      const a = await app({ noProject: true })
      const slow = (ms: number) => (r: Route) => setTimeout(() => void r.continue().catch(() => undefined), ms)
      await page.route('**/api/onboarding-stage/open', slow(1500))
      // 引擎压慢 3 s：换源时钉住的那一帧要停好几秒
      await page.route(/\/api\/(engine|runtime)\//, slow(3000))
      await page.goto(a.baseURL)
      await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
      await page.locator('[data-story-option="data"]').click()
      await advance(page) // → 出图
      // 慢机器：进精修站那一段 CPU 降速（只有 chromium 有 CDP 降速；4 倍时舞台赶得上外层 1.6 s 的兜底露出，12 倍才复现 CI 共享机上「184% → 142%」）。出图站不停留（副本还没备好就进精修）。
      // 减少动态效果这一档降到 4 倍（2026-12-08 用户定，#2667 方案甲）：12 倍下外层 6 s 的接引擎退路会先到点，这条用例看的是取景，
      // 却会撞上「退回离线 + 在途渲染晚到」那条路（windows-exe-smoke 偶发白框，Lab 打包版 12 倍约 1/11、4 倍及以下 0/21）。
      // 那条路本身由上面「接引擎后又退回离线」的用例确定性地看护
      const cdp = browserName === 'chromium' ? await page.context().newCDPSession(page) : null
      await cdp?.send('Emulation.setCPUThrottlingRate', { rate: motion === 'reduce' ? 4 : 12 })
      await advance(page) // → 精修
      // 露出之后约 2 s 内每 150 ms 截一张整页（只在失败时附上，分清「真的看得见的变化」与「量到了别的东西」）
      const shots: { at: number; png: Buffer }[] = []
      for (let i = 0; i < 400 && shots.length < 14; i++) {
        const vis0 = await page.evaluate(() => (window as unknown as { __vis: number | null }).__vis)
        if (vis0 != null) shots.push({ at: Date.now() - vis0, png: await page.screenshot() })
        else await page.waitForTimeout(20)
        if (shots.length) await page.waitForTimeout(150)
      }
      const stage = page.frameLocator('iframe[src*="stage=1"]')
      await expect(stage.locator('[data-canvas-stage] g[id="axes_0.ylabel"]')).toBeVisible({ timeout: 120_000 })
      await expect(stage.locator('[data-stage-figure-hold]')).toHaveCount(0, { timeout: 10_000 })
      await page.waitForTimeout(1000)
      await cdp?.send('Emulation.setCPUThrottlingRate', { rate: 1 })
      const vis = await page.evaluate(() => (window as unknown as { __vis: number | null }).__vis)
      expect(vis, '精修站的舞台窗口露出了').not.toBeNull()
      const frame = page.frames().find((f) => f.url().includes('stage=1'))!
      const all = await frame.evaluate(() => (window as unknown as { __z: [number, number, number, boolean][] }).__z)
      const after = all.filter(([t]) => t >= vis!)
      expect(after.length).toBeGreaterThan(10)
      const zs = after.map(([, z]) => z)
      const ws = after.map(([, , w]) => w).filter((w) => w > 0)
      // 外层记下的这次露出：舞台报了落定（settled）还是兜底到点（cap）、换组起点到露出的毫秒数、舞台第一次报到（相对换组起点）——诊断用，见 StageFrame 的 data-reveal-*
      const reveal = await page.evaluate(() => {
        const w = document.querySelector<HTMLElement>('[data-story-window]')
        return { by: w?.dataset.revealBy ?? '-', ms: w?.dataset.revealMs ?? '-', stageFirstMs: w?.dataset.stageFirstMs ?? '-' }
      })
      const trail = `露出之后：缩放 ${[...new Set(zs)].join(' → ')}；图宽 ${[...new Set(ws)].join(' → ')}；露出原因 ${reveal.by}，换组起点到露出 ${reveal.ms} ms，舞台首次报到 ${reveal.stageFirstMs} ms`
      // 露出原因只能是两种：舞台报了落定（settled）或外层兜底到点（cap）。读到别的值或缺失 = 诊断属性坏了，看护失效，判失败
      expect(['settled', 'cap'], `露出原因读不到或不认识：${trail}`).toContain(reveal.by)
      // 露出之后不再变：缩放、图宽与最终值偏差超过 5% 的帧数为 0
      const lastZ = zs.at(-1)!
      const lastW = ws.at(-1)!
      const drift = zs.filter((z) => Math.abs(z - lastZ) > lastZ * 0.05).length + ws.filter((w) => Math.abs(w - lastW) > lastW * 0.05).length
      if (drift) {
        const detail = await frame.evaluate(() => (window as unknown as { __detail: string[] }).__detail)
        await testInfo.attach('露出前后的逐帧明细.txt', {
          body: detail.map((l) => { const t = Number(l.split(' ')[0]); return `${t - vis!}ms ${l.slice(l.indexOf(' ') + 1)}` }).join('\n'),
          contentType: 'text/plain',
        })
        for (const s of shots) await testInfo.attach(`露出后 ${s.at}ms.png`, { body: s.png, contentType: 'image/png' })
        console.log(`[精修站露出之后取景] ${trail}\n` + detail.slice(-80).map((l) => { const t = Number(l.split(' ')[0]); return `  ${t - vis!}ms ${l.slice(l.indexOf(' ') + 1)}` }).join('\n'))
      }
      // 取舍（用户 2026-12-08 选「乙」，#2614）：外层换组的兜底露出（`SWAP_MAX_MS` = 4 s）保留。很慢的机器（共享 CI、降速）上舞台来不及落定、
      // 兜底先到点时，露出之后取景再缩一次是已接受的结果——露出原因是 cap 时只记不判（annotation + `[reveal-cap]` 行，可 grep 统计频率）；
      // 露出原因是 settled 时仍严格：露出之后缩放与图宽都不再变
      if (reveal.by === 'cap') {
        const description = `起点到露出 ${reveal.ms} ms；舞台首次报到 ${reveal.stageFirstMs} ms；缩放 ${[...new Set(zs)].join(' → ')}；图宽 ${[...new Set(ws)].join(' → ')}${drift ? '（露出后又变了）' : ''}`
        testInfo.annotations.push({ type: 'reveal-cap', description })
        console.log(`[reveal-cap] ${description}`)
        return
      }
      // 发散的兜底（只对 settled 判；cap 露出时舞台可能还在更早的 303% 档）：任何时刻缩放都在 100%–200%（1024×688 下精修站是 14x%）
      expect([...new Set(zs.filter((z) => z < 100 || z > 200))], trail).toEqual([])
      expect(zs.filter((z) => Math.abs(z - lastZ) > lastZ * 0.05).length, trail).toBe(0)
      expect(ws.filter((w) => Math.abs(w - lastW) > lastW * 0.05).length, trail).toBe(0)
    })
  })
}

test.describe('真实布局：1024×680 + 减少动态效果', () => {
  test.use({ viewport: { width: 1024, height: 680 }, contextOptions: { reducedMotion: 'reduce' } })

  test('每一站的主按钮不用滚动就看得见，左栏不横向溢出；切站时站名线路与内容区不上下跳', async ({ app, page }) => {
    test.setTimeout(180_000)
    const a = await app({ noProject: true })
    await offlineStage(page)
    await page.goto(a.baseURL)
    const tops: { id: string | null; route: number; content: number }[] = []
    await walkDataToFinish(page, async (id) => {
      await page.waitForTimeout(300)
      const m = await page.evaluate(() => {
        const r = (s: string) => document.querySelector(s)?.getBoundingClientRect() ?? null
        const left = document.querySelector<HTMLElement>('[data-story-left]')!
        const btn = r('[data-story-next]')
        return {
          route: Math.round(r('[data-story-route]')?.top ?? -1),
          content: Math.round(r('[data-story-step]')?.top ?? -1),
          btnInView: !!btn && btn.top >= 0 && btn.bottom <= window.innerHeight && btn.right <= left.getBoundingClientRect().right + 1,
          overflowX: left.scrollWidth - left.clientWidth,
        }
      })
      expect(m.btnInView, `${id}：主按钮不用滚动就看得见`).toBe(true)
      expect(m.overflowX, `${id}：左栏不横向溢出`).toBeLessThanOrEqual(1)
      tops.push({ id, route: m.route, content: m.content })
    })
    // 同一窗口、同一语言下各站的站名线路排法一致（ADR 0229 修订：按最宽的样子定）
    expect(new Set(tops.map((t) => t.route)).size, JSON.stringify(tops)).toBe(1)
    expect(new Set(tops.filter((t) => t.id !== 'finish').map((t) => t.content)).size, JSON.stringify(tops)).toBe(1)
  })
})

test('axe：第一站与助手站无 critical / serious', async ({ app, page }) => {
  test.setTimeout(180_000)
  const a = await app({ noProject: true })
  await offlineStage(page)
  await page.goto(a.baseURL)
  await expect(step(page)).toHaveAttribute('data-story-step', 'start', { timeout: 30_000 })
  const scan = async (label: string) => {
    // 进场动画（逐项淡入）放完再扫：半透明的那几帧会被算成对比度不够
    await expect(step(page)).toHaveAttribute('data-entered', /.*/, { timeout: 10_000 })
    const r = await new AxeBuilder({ page }).include('[data-story-host]').exclude('iframe').analyze()
    const bad = r.violations.filter((v) => v.impact === 'critical' || v.impact === 'serious')
    expect(bad.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`), label).toEqual([])
  }
  await scan('第一站')
  await walkDataToFinish(page, async (id) => {
    if (id === 'assistant') await scan('助手站')
  })
})
