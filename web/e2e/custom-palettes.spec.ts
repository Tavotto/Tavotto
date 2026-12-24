import { copyFileSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { expect, liveElementBox, test, waitForDocumentReady } from './fixtures'

/**
 * 数值配色与自建配色（ADR 0210 修订 2026-12-24；`docs/features/registry.json` 的 `style.custom-palettes`）。
 *
 * 真引擎：热图选目录里的 vik，图像像素真的换了；粘贴三种颜色新建一套，保存后当场用上；一次撤销回到 vik。
 * 判据只认画出来的图像本身（SVG 里位图的字节），不认界面上的名字。
 */
function writeHeatmap(): string {
  const dir = path.join(mkdtempSync(path.join(os.tmpdir(), 'tavotto-cmap-')), 'figures')
  mkdirSync(dir, { recursive: true })
  writeFileSync(path.join(dir, 'fig_heat.py'), `import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from pathlib import Path


def main():
    x = np.linspace(-3, 3, 60)
    X, Y = np.meshgrid(x, x)
    z = np.exp(-((X - 1) ** 2) - Y**2) - np.exp(-((X + 1) ** 2) - Y**2)
    fig, ax = plt.subplots(figsize=(3.6, 3))
    im = ax.imshow(z, extent=(-3, 3, -3, 3), origin="lower", cmap="viridis")
    fig.colorbar(im, ax=ax, label="Amplitude")
    fig.savefig(Path(__file__).with_name("Fig_heat.pdf"))
    plt.close(fig)


if __name__ == "__main__":
    main()
`)
  writeFileSync(path.join(dir, 'tavotto_registry.json'), JSON.stringify({ version: 1, scripts: { 'fig_heat.py': { entry: 'main', cost: 'light', stems: ['Fig_heat'] } } }))
  // 占位图只负责让素材卡片出现；画布上的图来自引擎当场跑脚本
  copyFileSync(path.join(import.meta.dirname, '..', '..', 'examples', 'figures', 'Fig1_kinetics.pdf'), path.join(dir, 'Fig_heat.pdf'))
  return dir
}

const IMAGE = 'axes_0.images_0'

/** 热图那张位图的内容（图没画好 = null） */
const raster = (page: Page) =>
  page.evaluate((gid) => {
    const n = document.querySelectorAll(`[data-element-svg] [id="${gid}"]`)
    if (n.length !== 1) return null
    const images = n[0].matches('image') ? [n[0]] : [...n[0].querySelectorAll('image')]
    return images.length ? images.map((i) => i.getAttribute('href') ?? i.getAttribute('xlink:href')).join('|') : null
  }, IMAGE)

const SHOTS = process.env.TAVOTTO_SHOTS
const shot = async (page: Page, name: string) => {
  if (!SHOTS) return
  await page.waitForTimeout(600) // 开合动画放完再拍
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`) })
}

test('热图选用目录里的数值配色、粘贴颜色新建一套并用上，一次撤销回到前一套', { tag: '@feature:style.custom-palettes' }, async ({ app, page }) => {
  const a = await app({ figures: writeHeatmap() })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(a.baseURL)
  await page.locator('[data-card="Fig_heat.pdf"]').dblclick({ timeout: 30_000 })
  await waitForDocumentReady(page)
  await expect(page.locator('[data-element-svg] > svg')).toBeVisible({ timeout: 120_000 })
  await expect.poll(() => raster(page), { timeout: 60_000 }).not.toBeNull()
  const original = await raster(page)

  // 画布的命中层盖在 SVG 上：按坐标点，不点节点
  const box = await liveElementBox(page, IMAGE)
  if (!box) throw new Error('热图没有画在画布上')
  await page.mouse.click(box.x + box.width / 3, box.y + box.height / 3)
  const trigger = page.getByRole('button', { name: '色图', exact: true })
  await expect(trigger).toHaveCount(1, { timeout: 30_000 })
  await trigger.click()
  const list = page.getByRole('radiogroup', { name: '色图' })
  // 当前那一张在后面的分组里：打开时已经滚到看得见
  await expect(list.getByRole('radio', { name: 'viridis', exact: true })).toBeInViewport()
  await shot(page, 'cmap-list')
  await list.getByRole('radio', { name: 'vik', exact: true }).click()
  await expect.poll(() => raster(page), { timeout: 60_000, message: '热图没有换成 vik' }).not.toBe(original)
  const vik = await raster(page)
  await expect(trigger).toContainText('vik')
  await shot(page, 'cmap-vik')

  await trigger.click()
  await page.locator('[data-palette-action="new"]').click()
  const dialog = page.getByRole('dialog')
  // 起点就是图上现在的颜色，不是空表
  await expect(dialog.locator('[data-palette-dot-edit]')).toHaveCount(5)
  await dialog.locator('[data-palette-name-input]').fill('实验室配色')
  await shot(page, 'new-seeded')
  await dialog.locator('[data-palette-add]').hover()
  await shot(page, 'new-add-hover')
  await dialog.locator('[data-palette-add]').click()
  await expect(dialog.locator('[data-palette-dot-edit]')).toHaveCount(6)
  await shot(page, 'new-added')
  await dialog.locator('[data-palette-colors]').fill('c("#112233", "#F4F1EA", "#CC4455")')
  await dialog.locator('[data-palette-colors]').press('Enter')
  await expect(dialog.locator('[data-palette-dot-edit]')).toHaveCount(3)
  await shot(page, 'new-colormap')
  await dialog.locator('[data-palette-save]').click()
  await expect(dialog).toHaveCount(0)
  await expect.poll(() => raster(page), { timeout: 60_000, message: '热图没有换成自建的那一套' }).not.toBe(vik)
  expect(await raster(page)).not.toBe(original)
  await expect(trigger).toContainText('实验室配色')
  await trigger.click()
  await expect(list.getByRole('radio', { name: '实验室配色' })).toHaveAttribute('aria-checked', 'true')
  await shot(page, 'cmap-mine')
  await page.locator('[data-palette-action="browse"]').click()
  await expect(dialog.getByRole('button', { name: '实验室配色' })).toHaveAttribute('aria-pressed', 'true')
  await shot(page, 'library-colormap')
  await page.keyboard.press('Escape')

  await page.locator('[data-canvas-stage]').click({ position: { x: 5, y: 5 } })
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(() => raster(page), { timeout: 60_000, message: '撤销没有回到 vik' }).toBe(vik)
})

test('折线图新建一套分类配色并选用，线换成它的第一个颜色', { tag: '@feature:style.custom-palettes' }, async ({ app, page }) => {
  const a = await app()
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(a.baseURL)
  await page.locator('[data-card="Fig1_kinetics.pdf"]').dblclick({ timeout: 30_000 })
  await waitForDocumentReady(page)
  await expect(page.locator('[data-element-svg] > svg')).toBeVisible({ timeout: 120_000 })
  await page.locator('[data-rail="style"]').click()
  await page.locator('[data-style-scope-switch] [data-value="canvas"]').click()
  const section = page.locator('[data-palette-section]')
  await expect(section.locator('[data-palette-group]')).toHaveCount(2, { timeout: 30_000 })
  await section.locator('[data-palette-scheme] [data-select-trigger]').click()
  await shot(page, 'scheme-list')
  await page.locator('[data-palette-action="new"]').click()
  const dialog = page.getByRole('dialog')
  await dialog.locator('[data-palette-colors]').fill('#112233, #CC4455, #88AA22')
  await dialog.locator('[data-palette-colors]').press('Enter')
  await dialog.locator('[data-palette-add]').hover()
  await shot(page, 'new-scheme')
  await dialog.locator('[data-palette-save]').click()
  await expect(section.locator('[data-palette-current]')).toContainText('我的配色')
  await expect
    .poll(() => page.evaluate(() => {
      const hosts = document.querySelectorAll('[data-element-svg]')
      const line = hosts.length === 1 ? hosts[0].querySelector('[id="axes_0.lines_0"]') : null
      return line && getComputedStyle(line.querySelector('path') ?? line).stroke
    }), { timeout: 90_000 })
    .toBe('rgb(17, 34, 51)')
  await shot(page, 'scheme-mine')
  await section.locator('[data-palette-scheme] [data-select-trigger]').click()
  await page.locator('[data-palette-action="browse"]').click()
  await expect(dialog.locator('[data-palette-card="我的配色"] [aria-pressed="true"]')).toHaveCount(1)
  await shot(page, 'library-scheme')
})
