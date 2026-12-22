import { addSecondFigure, expect, test } from './fixtures'
import type { Page } from '@playwright/test'

/**
 * 画布底部的浮动工具条（2026-09-30 重设计 A1）：选择 / 文字 / 标注 ▾ / 序号 | 适应。
 *
 * 只放 jsdom 量不到的：工具条**画出来的盒子**在任何窗口宽度下都完整在画布面板里（不出画布、
 * 不出视口），并且不压住选中浮动栏——那条栏是 `fixed` 的、按窗口坐标落位，落位时给底部留了
 * `BOTTOM_SAFE`（canvas/context-bar/position.ts）。定位认稳定 `data-*`：
 * `data-canvas-toolbar` / `data-work-panel` / `data-context-bar` / `data-tool` /
 * `data-fit-canvas` / `data-zoom-menu`。
 */

interface Box {
  left: number
  top: number
  right: number
  bottom: number
}

const box = (page: Page, sel: string) =>
  page.evaluate((s) => {
    const el = document.querySelector(s)
    if (!el) return null
    const r = el.getBoundingClientRect()
    return { left: r.left, top: r.top, right: r.right, bottom: r.bottom } as Box
  }, sel)

const intersects = (a: Box, b: Box) =>
  Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 &&
  Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5

async function toLayout(page: Page, baseURL: string) {
  await page.goto(baseURL)
  const card = page.locator('[data-card="Fig1_kinetics.pdf"]')
  await expect(card).toHaveCount(1, { timeout: 30_000 })
  await card.dblclick()
  // 单图编辑（画布上只有一张图）：不画页面纸；工具条在（标注可画），缩放菜单仍够得着（没有标签行，悬在画布右上角）
  await expect(page.locator('[data-page-sheet]')).toHaveCount(0)
  await expect(page.locator('[data-canvas-toolbar]')).toHaveCount(1)
  await expect(page.locator('[data-zoom-menu]')).toHaveCount(1)
  // 第二张图进来才是多图排版
  await addSecondFigure(page)
}

for (const width of [600, 780, 920, 1024]) {
  test(`浮动工具条 ${width} 宽：完整在画布面板里、不压选中浮动栏`, async ({ app, page }) => {
    await page.setViewportSize({ width, height: 700 })
    const a = await app()
    await toLayout(page, a.baseURL)

    // 加图后的选区路由可能晚于页面纸打开右栏，甚至赶在试点与真点击之间。
    // 只在这一次点击的可操作性检查中，收起确实打开的抽屉，仍要命中图本身。
    const close = page.locator('[data-inspector-panel][data-state="open"] [data-inspector-close]')
    await page.addLocatorHandler(close, async (button) => { await button.click() })
    try {
      await page.locator('[data-object-id]').last().click({ timeout: 30_000 })
    } finally {
      await page.removeLocatorHandler(close)
    }
    await expect(page.locator('[data-context-bar]')).toHaveCount(1)

    const bar = await box(page, '[data-canvas-toolbar]')
    const panel = await box(page, '[data-work-panel]')
    expect(bar, '工具条没画出来').not.toBeNull()
    expect(panel).not.toBeNull()
    // 不出画布面板、不出视口
    expect(bar!.left, JSON.stringify({ bar, panel })).toBeGreaterThanOrEqual(panel!.left - 0.5)
    expect(bar!.right, JSON.stringify({ bar, panel })).toBeLessThanOrEqual(panel!.right + 0.5)
    expect(bar!.bottom, JSON.stringify({ bar, panel })).toBeLessThanOrEqual(panel!.bottom + 0.5)
    expect(bar!.left).toBeGreaterThanOrEqual(-0.5)
    expect(bar!.right).toBeLessThanOrEqual(width + 0.5)
    // 不压选中浮动栏
    const ctx = await box(page, '[data-context-bar]')
    expect(ctx).not.toBeNull()
    expect(intersects(bar!, ctx!), JSON.stringify({ bar, ctx })).toBe(false)

    // 基础六颗按钮（选择 / 文字 / 标注 ▾ / 钢笔 | 序号 / 适应）一定在；高级版入口开着时（1.0 起
    // `license.PRODUCTION_LIVE = True`）还会多出「一键排版」两颗（data-quick-layout）。
    // 不写死总数：每一颗都要在、都够得着（盒子在工具条里）
    // 授权状态晚到：「一键排版」出现后工具条可能再收成图标一次，等它落定再量
    const measure = () =>
      page.evaluate(() => {
        const bar = document.querySelector('[data-canvas-toolbar]')!.getBoundingClientRect()
        return [...document.querySelectorAll('[data-canvas-toolbar] button')].map((b) => {
          const r = b.getBoundingClientRect()
          return r.width > 0 && r.left >= bar.left - 0.5 && r.right <= bar.right + 0.5
        })
      })
    await expect.poll(async () => (await measure()).every(Boolean), { timeout: 10_000 }).toBe(true)
    const inside = await measure()
    const quick = await page.locator('[data-canvas-toolbar] [data-quick-layout] button').count()
    expect(inside.length, JSON.stringify({ inside, quick })).toBe(6 + quick)
  })
}

test('工具条上的文字工具与适应钮真的生效（钩子随元素搬了家）', async ({ app, page }) => {
  await page.setViewportSize({ width: 1024, height: 700 })
  const a = await app()
  await toLayout(page, a.baseURL)
  const text = page.locator('[data-canvas-toolbar] [data-tool="text"]')
  await expect(text).toHaveCount(1)
  await text.click()
  await expect(text).toHaveAttribute('data-active', 'true')
  await page.locator('[data-canvas-toolbar] [data-tool="select"]').click()
  await expect(text).not.toHaveAttribute('data-active', 'true')
  // 缩放菜单在画布标签行里；适应钮在工具条里
  await expect(page.locator('[data-zoom-menu]')).toHaveCount(1)
  await page.locator('[data-canvas-toolbar] [data-fit-canvas]').click()
})

test('高度受限时 ⌘1 适应画布：页面底边在工具条顶边之上（不压在工具条下面）', async ({ app, page }) => {
  // 宽而矮的窗口：舞台比页面更「扁」，缩放由高度决定，下边距就是底部那一点留白
  await page.setViewportSize({ width: 1200, height: 520 })
  const a = await app()
  await toLayout(page, a.baseURL)
  const close = page.locator('[data-inspector-close]')
  if (await close.count()) await close.first().click()
  await page.locator('[data-canvas-stage]').click({ position: { x: 5, y: 5 } })
  await page.keyboard.press('ControlOrMeta+1')
  // 适应带补间：等页面盒子停稳再量
  await expect
    .poll(async () => {
      const b1 = await box(page, '[data-page-sheet]')
      await page.waitForTimeout(250)
      const b2 = await box(page, '[data-page-sheet]')
      return b1 && b2 ? Math.abs(b1.bottom - b2.bottom) < 0.5 : false
    })
    .toBe(true)
  const sheet = await box(page, '[data-page-sheet]')
  const bar = await box(page, '[data-canvas-toolbar]')
  expect(sheet).not.toBeNull()
  expect(bar).not.toBeNull()
  expect(sheet!.bottom, JSON.stringify({ sheet, bar })).toBeLessThanOrEqual(bar!.top - 8 + 0.5)
})
