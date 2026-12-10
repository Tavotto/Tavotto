/**
 * 导出对话框整张卡片高度固定（用户实测）：点预览缩略图、切「原图预览 / 版面预览」、展开「高级」，
 * 卡片的外框（宽高）一像素都不动；各种窗口尺寸下按钮留在可视区内、不出现正文与右栏的双滚动条。
 * 同时设置 →「关于与更新」的「致谢」折叠（默认收起，展开后显示原内容）。
 * 截图目录由 SHOTS_DIR 给（不给就不截）。
 */
import type { Locator, Page } from '@playwright/test'
import path from 'node:path'
import { addSecondFigure, expect, test } from './fixtures'

const CARD = '[data-card="Fig1_kinetics.pdf"]'
const SHOTS = process.env.SHOTS_DIR

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, name) })
}

async function openExport(page: Page, baseURL: string, size: { width: number; height: number }) {
  await page.setViewportSize(size)
  await page.goto(baseURL)
  await page.locator(CARD).dblclick({ timeout: 30_000 })
  await expect(page.locator('[data-element-svg] > svg')).toBeVisible({ timeout: 120_000 })
  await addSecondFigure(page)
  await expect(page.locator('[data-canvas-stage] [data-object-id]')).toHaveCount(2)
  await page.keyboard.press('ControlOrMeta+e')
  const dialog = page.locator('[data-dialog="export"]')
  await expect(dialog).toBeVisible()
  await expect(dialog.locator('[data-export-preview-tabs]')).toBeVisible({ timeout: 30_000 })
  return dialog
}

async function box(dialog: Locator) {
  const b = (await dialog.boundingBox())!
  return { x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.width), h: Math.round(b.height) }
}

const CASES = [
  { width: 1440, height: 900, scheme: 'light' },
  { width: 1440, height: 900, scheme: 'dark' },
  { width: 1180, height: 720, scheme: 'light' },
  { width: 1000, height: 600, scheme: 'light' },
  { width: 1000, height: 600, scheme: 'dark' },
] as const

for (const size of CASES) {
  test(`导出对话框高度固定 ${size.width}x${size.height} ${size.scheme}`, async ({ app, page }) => {
    test.setTimeout(180_000)
    const a = await app()
    await page.emulateMedia({ colorScheme: size.scheme })
    const dialog = await openExport(page, a.baseURL, size)
    const tag = `${size.width}x${size.height}-${size.scheme}`
    const seen: Array<{ step: string; b: Awaited<ReturnType<typeof box>> }> = []
    const mark = async (step: string) => {
      await page.waitForTimeout(250)
      seen.push({ step, b: await box(dialog) })
      await shot(page, `export-${tag}-${String(seen.length).padStart(2, '0')}-${step}.png`)
    }
    await mark('initial')
    const tabs = dialog.locator('[data-export-preview-tab]')
    const n = await tabs.count()
    for (let i = 0; i < n; i++) {
      await tabs.nth(i).click()
      await mark(`tab${i}`)
    }
    const mode = dialog.locator('[data-export-preview-toolbar] [role="radio"], [data-export-preview-toolbar] button').filter({ hasText: /版面|Layout/i }).first()
    await mode.click()
    await mark('layout-mode')
    await dialog.locator('[data-export-preview-toolbar] [role="radio"], [data-export-preview-toolbar] button').filter({ hasText: /原图|Figure|Original/i }).first().click()
    await mark('figure-mode')
    // 「高级」在有未处理项 / 严格核验时默认就是展开的：先收起得到确定的起点，再展开
    const advBox = dialog.locator('[data-export-advanced]')
    const adv = advBox.locator('summary')
    const col = dialog.locator('[data-export-settings]')
    const isOpen = () => advBox.evaluate((el) => (el as HTMLDetailsElement).open)
    // 「检查」整张卡片（含下边缘圆角）完整可见，且离右栏底边留出间距
    const inColumnView = async () => {
      const group = dialog.locator('[data-export-group="checks"]')
      const c = (await col.boundingBox())!
      const r = (await group.boundingBox())!
      return r.y + r.height <= c.y + c.height - 8
    }
    await adv.scrollIntoViewIfNeeded()
    if (await isOpen()) await adv.click()
    expect(await isOpen()).toBe(false)
    await mark('advanced-closed')
    await adv.click()
    expect(await isOpen()).toBe(true)
    await expect.poll(inColumnView, { message: '展开后高级内容在右栏可视区内' }).toBe(true)
    // 上沿有被遮住的内容：右栏画渐隐（共享件 scrollFade 的 mask），滚到头的那一侧不画
    const scrolledTop = await col.evaluate((e) => e.scrollTop)
    if (scrolledTop > 1) {
      expect(await col.evaluate((e) => getComputedStyle(e).maskImage || getComputedStyle(e).webkitMaskImage)).not.toBe('none')
    }
    await mark('advanced-open')
    await adv.click()
    expect(await isOpen()).toBe(false)
    await mark('advanced-closed-again')

    for (const s of seen) expect(s.b, s.step).toEqual(seen[0].b)
    // 卡片落在视口内、页脚按钮没被挤出去
    const vp = page.viewportSize()!
    expect(seen[0].b.h).toBeLessThanOrEqual(Math.ceil(vp.height * 0.86) + 1)
    const footer = await dialog.locator('[data-dialog-footer]').boundingBox()
    expect(footer!.y + footer!.height).toBeLessThanOrEqual(vp.height)
    // 不出现双滚动条：正文区自己不滚（md 起由右栏滚）
    const overflow = await page.evaluate(() => {
      const body = document.querySelector<HTMLElement>('[data-dialog="export"] [data-dialog-body]')!
      const right = document.querySelector<HTMLElement>('[data-export-settings]')!
      return {
        body: body.scrollHeight - body.clientHeight,
        right: right.scrollHeight - right.clientHeight,
      }
    })
    expect(overflow.body, '正文区不滚').toBeLessThanOrEqual(1)
  })
}

for (const scheme of ['light', 'dark'] as const) {
  test(`关于页「致谢」折叠 ${scheme}`, async ({ app, page }) => {
    test.setTimeout(120_000)
    const a = await app()
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.emulateMedia({ colorScheme: scheme })
    await page.goto(a.baseURL)
    await page.locator('[data-rail="settings"]').click()
    const shell = page.locator('[data-settings-shell]')
    await expect(shell).toBeVisible()
    await shell.locator('[data-section="about"]').click()
    const fold = shell.locator('[data-about-credits]')
    await fold.scrollIntoViewIfNeeded()
    await expect(fold).toBeVisible()
    await expect(shell.locator('[data-about-palette-credits]')).toBeHidden()
    await shot(page, `about-${scheme}-collapsed.png`)
    await fold.locator('button').click()
    await expect(shell.locator('[data-about-palette-credits]')).toBeVisible()
    // 展开后最后一行离滚动区底边留够间距（与页边距相当）
    await expect
      .poll(async () => {
        const c = (await shell.locator('[data-settings-content]').boundingBox())!
        const t = (await shell.locator('[data-about-palette-credits]').boundingBox())!
        return c.y + c.height - (t.y + t.height)
      })
      .toBeGreaterThanOrEqual(20)
    await shot(page, `about-${scheme}-expanded.png`)
  })
}
