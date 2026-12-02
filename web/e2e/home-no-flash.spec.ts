import type { Page } from '@playwright/test'
import { expect, ONBOARDING_FLOW_VERSION, test } from './fixtures'
import { watchCapabilities } from './home-settle'

/**
 * 首页不为「从数据到图」开关换版（1.0）：能力请求（第一次要探测本机编码助手，慢的机器要数秒）回来之前，首页就按之后会定下来的样子画。
 * 这里**直接量跳动**：能力请求被拖慢 2500 ms（故障注入，不是 sleep），goto 之后立刻量 Logo 与第一张最近项目卡的布局盒，
 * 等请求回来、版式落定后再量一次，两次必须一模一样。
 * 三种人：全新（没有任何缓存）、升级用户（旧键 `tavotto.taf-enabled` 里是上一版留下的 '0'，不代表他关过）、显式关了开关的人（新键是 '0'，后端也回关）。
 */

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

const CAPS_DELAY = 2500

async function prepare(page: Page, local: Record<string, string>, returning: boolean) {
  await page.addInitScript(
    ([blob, extra]) => {
      if (blob) window.localStorage.setItem('tavotto.onboarding', blob as string)
      for (const [k, v] of Object.entries(extra as Record<string, string>)) window.localStorage.setItem(k, v)
    },
    [returning ? COMPLETED : '', local] as const,
  )
  await page.route('**/api/ai/capabilities**', async (r) => {
    await new Promise((done) => setTimeout(done, CAPS_DELAY))
    await r.continue()
  })
  const now = Date.now()
  const recent = ['kinetics', 'poster', 'thesis-ch3'].map((n, i) => ({
    path: `/Users/me/Documents/${n}`,
    name: n,
    last_opened: now - 3600_000 * (i + 1),
    exists: true,
    current: false,
  }))
  await page.route('**/api/projects/recent', (r) => r.fulfill({ json: { recent, pinned: [] } }))
  await page.setViewportSize({ width: 1200, height: 800 })
}

/** 品牌标、第一张最近项目卡、数据入口卡（没画出来 = null）的布局盒 */
const boxes = (page: Page) =>
  page.evaluate(() => {
    const rect = (sel: string) => {
      const el = document.querySelector(sel)
      if (!el) return null
      const r = el.getBoundingClientRect()
      return [r.x, r.y, r.width, r.height].map((n) => Math.round(n * 100) / 100)
    }
    return {
      logo: rect('[data-home-wordmark]'),
      recent: rect('[data-home-recent]'),
      dataEntry: rect('[data-home-entry="data"]'),
    }
  })

const CASES = [
  { tag: '老用户、全新缓存（没有任何记录）', returning: true, local: {} as Record<string, string>, dataFigure: undefined },
  { tag: '老用户、升级（旧键里是上一版留下的 0）', returning: true, local: { 'tavotto.taf-enabled': '0' }, dataFigure: undefined },
  { tag: '新手、全新缓存', returning: false, local: {} as Record<string, string>, dataFigure: undefined },
  { tag: '显式关了开关（新键 0、后端回关）', returning: true, local: { 'tavotto.data-figure-enabled': '0' }, dataFigure: false },
]

for (const c of CASES)
  test(`首页换版跳动：${c.tag}——能力请求回来前后品牌标 / 最近项目卡 / 入口卡的位置完全一样`, async ({ app, page }) => {
    await prepare(page, c.local, c.returning)
    const a = await app({ noProject: true, ...(c.dataFigure === undefined ? {} : { dataFigure: c.dataFigure }) })
    const caps = watchCapabilities(page)
    await page.goto(a.baseURL)
    await expect(page.locator('[data-home-recent]').first()).toBeVisible()
    const early = await boxes(page) // 能力请求还被拖着：此刻不是「落定后」
    const on = c.dataFigure !== false
    await caps
    // 回来之后 store 写本机缓存与换版在同一拍：缓存里的值 = 结论，是一个可观测的「已落定」
    // （新键优先；1.0 之前的旧键只在对照改动前的代码时用得上——它写的是旧键）
    await expect
      .poll(() =>
        page.evaluate(
          () => window.localStorage.getItem('tavotto.data-figure-enabled') ?? window.localStorage.getItem('tavotto.taf-enabled'),
        ),
      )
      .toBe(on ? '1' : '0')
    if (on) await expect(page.locator('[data-home-entry="data"]')).toBeVisible()
    else await expect(page.locator('[data-home-entry]')).toHaveCount(0)
    const settled = await boxes(page)
    expect.soft(early.logo, '品牌标的布局盒').toEqual(settled.logo)
    expect.soft(early.recent, '第一张最近项目卡的布局盒').toEqual(settled.recent)
    expect.soft(early.dataEntry, '数据入口卡的布局盒').toEqual(settled.dataEntry)
    expect(early.logo).not.toBeNull()
  })
