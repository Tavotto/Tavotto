import { expect, test, waitForDocumentReady } from './fixtures'

/**
 * 推荐配色（ADR 0210，随 1.0 打开；`docs/features/registry.json` 的 `style.recommended-palette`）：
 * 样式面板画布档里有「配色」一节；选一套方案后画布上同名的组换成方案的颜色，一次撤销全部回去。
 *
 * **真 PanelView、真引擎**：夹具是 examples 里的 Fig1_kinetics（两条带 label 的线）。
 * 判据只认用户看得见的结果：「配色」一节出现且不设任何开发键、选 Okabe–Ito 后图里第一条线的描边变成
 * 它的第一个颜色（#E69F00）、一次 ⌘Z 之后描边回到原来的颜色。
 */
const LINE = 'axes_0.lines_0'

/** 图内编辑宿主里那条线的描边（线本身或它的第一个后代 path 的 computed stroke，转成小写 #rrggbb） */
function lineStroke(page: import('@playwright/test').Page): Promise<string | null> {
  return page.evaluate((gid) => {
    const hosts = document.querySelectorAll('[data-element-svg]')
    if (hosts.length !== 1) return null
    const n = hosts[0].querySelector(`[id="${gid}"]`)
    if (!n) return null
    const el = (n.querySelector('path') ?? n) as SVGElement
    const c = getComputedStyle(el).stroke
    const m = /rgb\((\d+),\s*(\d+),\s*(\d+)\)/.exec(c)
    if (!m) return c
    return '#' + [m[1], m[2], m[3]].map((v) => Number(v).toString(16).padStart(2, '0')).join('')
  }, LINE)
}

test(
  '推荐配色：画布档里有「配色」一节，选一套方案后图里的线换成方案的颜色，一次撤销回去',
  { tag: '@feature:style.recommended-palette' },
  async ({ app, page }) => {
    const a = await app()
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto(a.baseURL)
    await page.locator('[data-card="Fig1_kinetics.pdf"]').dblclick({ timeout: 30_000 })
    await waitForDocumentReady(page)
    await expect(page.locator('[data-element-svg] > svg')).toBeVisible({ timeout: 120_000 })

    // 不设 tavotto.dev.paletteUi：入口默认就开着
    expect(await page.evaluate(() => localStorage.getItem('tavotto.dev.paletteUi'))).toBeNull()
    await page.locator('[data-rail="style"]').click()
    await page.locator('[data-style-scope-switch] [data-value="canvas"]').click()
    const section = page.locator('[data-palette-section]')
    await expect(section).toBeVisible({ timeout: 30_000 })
    await expect(section).toContainText('配色')
    await expect(section.locator('[data-palette-group]')).toHaveCount(2, { timeout: 30_000 })

    await expect.poll(() => lineStroke(page), { timeout: 60_000 }).toMatch(/^#/)
    const before = await lineStroke(page)
    expect(before?.toLowerCase()).not.toBe('#e69f00')

    const picker = section.locator('[data-palette-scheme] [data-select-trigger]')
    await expect(picker).toHaveCount(1)
    await picker.click()
    await page.locator('[data-select-option="okabe-ito"]').click()
    await expect.poll(() => lineStroke(page), { timeout: 90_000, message: '线的描边没有换成方案的第一个颜色' }).toBe('#e69f00')

    await page.locator('[data-canvas-stage]').click({ position: { x: 5, y: 5 } })
    await page.keyboard.press('ControlOrMeta+z')
    await expect.poll(() => lineStroke(page), { timeout: 90_000, message: '一次撤销没有把颜色换回去' }).toBe(before)
  },
)
