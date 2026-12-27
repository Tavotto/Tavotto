import { mkdtempSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import type { Locator } from '@playwright/test'
import { COMPLETED_ONBOARDING, expect, test, waitForDocumentReady } from './fixtures'
import { openOrigin, saveOriginCopy } from './origin'

// 带「详情」的提示：收起和展开是同一张卡。只有浏览器量得到版面，所以走一次真实保存，
// 清单只在回包里填（这里验的是排版，不是哪几项写不进）。
const iris = path.resolve(import.meta.dirname, '../../tests/fixtures/origin/iris.opju')
const parts = ['svg', '[data-toast-details]', '[data-toast-action]', '[aria-label]']

/** 卡片宽度、圆角，以及各件相对卡片左上角的位置与相对首行中线的偏差 */
const layout = (card: Locator) => card.evaluate((el, selectors) => {
  const box = el.getBoundingClientRect()
  const text = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
  let node = text.nextNode()
  while (node && !node.textContent?.trim()) node = text.nextNode()
  const range = document.createRange()
  range.selectNodeContents(node!)
  const line = range.getClientRects()[0]
  const found = selectors.map(s => el.querySelector(s)!.getBoundingClientRect())
  return {
    // 进场与叠放带缩放：不是 1 就还没停稳
    scale: box.width / (el as HTMLElement).offsetWidth,
    width: box.width,
    radius: getComputedStyle(el).borderTopLeftRadius,
    places: [line, ...found].map(r => [r.x - box.x, r.y - box.y]),
    offCentre: found.map(r => r.y + r.height / 2 - (line.y + line.height / 2)),
  }
}, parts)

/** 连量两次一样且没有缩放，才算停稳 */
async function settled(card: Locator) {
  let found!: Awaited<ReturnType<typeof layout>>
  await expect(async () => {
    found = await layout(card)
    expect(found.scale).toBeCloseTo(1, 2)
    await card.page().waitForTimeout(400)
    expect(await layout(card)).toEqual(found)
  }).toPass({ timeout: 20_000 })
  return found
}

test('a notice with details keeps its layout when opened', async ({ browser, app }) => {
  test.setTimeout(240_000)
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-toast-'))
  const instance = await app({ figures: project })
  const context = await browser.newContext({ locale: 'zh-CN', viewport: { width: 1360, height: 840 } })
  const page = await context.newPage()
  try {
    // 操作提示会叠在前面、把这张卡缩小后压在后面：关掉它再量
    await page.addInitScript((blob) => localStorage.setItem('tavotto.onboarding', blob), COMPLETED_ONBOARDING)
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    await openOrigin(page, iris)
    await page.route('**/api/assets/origin-copy**', async route => {
      const response = await route.fetch()
      const not_saved = ['xlabel', 'ylabel', 'xticks', 'yticks', 'legend'].map(name => (
        { page: null, gid: `axes_0.${name}`, prop: 'fontsize', kind: 'style', wanted: 9, actual: null, reason: 'unsupported' }
      ))
      await route.fulfill({ response, json: { ...await response.json(), not_saved } })
    })
    await saveOriginCopy(page)
    const card = page.locator('[data-toast-layout][data-state="open"]').filter({ has: page.locator('[data-toast-details]') })
    await expect(card).toBeVisible()
    const closed = await settled(card)
    await card.locator('[data-toast-details]').click()
    await expect(card.locator('[data-toast-list] li')).toHaveCount(5)
    const opened = await settled(card)

    expect(opened.width).toBeCloseTo(closed.width, 1)
    expect(opened.radius).toBe(closed.radius)
    opened.places.forEach((place, i) => {
      expect(place[0]).toBeCloseTo(closed.places[i][0], 1)
      expect(place[1]).toBeCloseTo(closed.places[i][1], 1)
    })
    for (const off of [...closed.offCentre, ...opened.offCentre]) expect(Math.abs(off)).toBeLessThanOrEqual(0.55)
  } finally {
    await context.close()
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})
