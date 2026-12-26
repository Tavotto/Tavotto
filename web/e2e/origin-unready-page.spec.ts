import { mkdtempSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, test, waitForDocumentReady } from './fixtures'
import { chooseOriginFile, openOrigin, openOriginMenu, saveOriginCopy } from './origin'

const source = path.resolve(import.meta.dirname, '../../tests/fixtures/origin/originlab/HeatmapGroup_Preview.opju')

// 一个图页画不出来时不整批拒绝：其余页照存，这一页不送、在完成提示里点名
for (const locale of ['zh-CN', 'en-US']) {
  test(`a page that cannot be drawn is left out and named (${locale})`, async ({ browser, app }) => {
    test.setTimeout(240_000)
    const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-unready-'))
    const instance = await app({ figures: project })
    const context = await browser.newContext({ locale, viewport: { width: 1360, height: 840 }, deviceScaleFactor: 2 })
    const page = await context.newPage()
    try {
      await page.goto(instance.baseURL)
      await waitForDocumentReady(page)
      await openOrigin(page, source, 'Graph4')
      await page.route('**/api/engine/render**', route =>
        String(route.request().postDataJSON()?.id).includes('Graph2') ? route.fulfill({ status: 500, body: '{}' }) : route.continue())
      await chooseOriginFile(page, source, 'Graph2')
      await page.getByRole('dialog').getByRole('button', { name: 'Graph2', exact: true }).click()
      const panels = page.locator('[data-canvas-stage] [data-object-id]')
      await expect(panels).toHaveCount(2)
      await expect(page.getByRole('dialog')).toHaveCount(0)
      await panels.first().click()
      const response = await saveOriginCopy(page, { screenshot: test.info().outputPath('menu.png') })
      expect(response.status()).toBe(201)
      expect(response.request().postDataJSON().pages.map((p: { origin_source: { page: string } }) => p.origin_source.page)).toEqual(['Graph4'])
      const toast = page.locator('[data-toast-layout][data-state="open"]', { hasText: /Graph2 (未能更新|could not be updated)/ })
      await expect(toast).toBeVisible()
      if (process.env.SHOTS) {
        await page.mouse.move(5, 5)
        await page.waitForTimeout(1500)
        const hint = page.locator('[data-toast-layout]', { hasText: /连接源脚本后|source script/ })
        if (await hint.count()) await hint.first().getByRole('button').last().click()
        await page.mouse.move(5, 5)
        await page.waitForTimeout(800)
        const box = (await toast.boundingBox())!
        await page.screenshot({ path: path.join(process.env.SHOTS, `card-page-not-updated-${locale}-light.png`), clip: { x: box.x - 8, y: box.y - 8, width: box.width + 16, height: box.height + 16 } })
      }
    } finally {
      await context.close()
      await instance.stop()
      rmSync(project, { recursive: true, force: true })
    }
  })
}

// 单页工程的预览还没有时，点保存先画一次：画成就存出，画不成才报原来的提示
test('saving a page without a preview draws it first', async ({ browser, app }) => {
  test.setTimeout(120_000)
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-unready-'))
  const instance = await app({ figures: project })
  const context = await browser.newContext({ locale: 'zh-CN', viewport: { width: 1360, height: 840 } })
  const page = await context.newPage()
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    let broken = true
    let renders = 0
    await page.route('**/api/engine/render**', route => {
      renders++
      return broken ? route.fulfill({ status: 500, body: '{}' }) : route.continue()
    })
    await chooseOriginFile(page, path.resolve(import.meta.dirname, '../../tests/fixtures/origin/iris.opju'))
    await expect(page.locator('[data-canvas-stage] [data-object-id]')).toHaveCount(1, { timeout: 60_000 })
    await expect.poll(() => renders, { timeout: 60_000 }).toBeGreaterThan(0)
    let saves = 0
    page.on('request', request => { if (new URL(request.url()).pathname === '/api/assets/origin-copy') saves++ })

    const before = renders
    await openOriginMenu(page)
    await page.locator('[data-save-origin-copy]').click()
    await expect(page.locator('[data-toast-layout][data-state="open"]', { hasText: '还在绘制' })).toBeVisible()
    expect(renders).toBeGreaterThan(before)
    expect(saves).toBe(0)

    // 上一次的菜单收干净了再开下一次
    await expect(page.getByRole('menu')).toHaveCount(0)
    broken = false
    const response = await saveOriginCopy(page)
    expect(response.status()).toBe(201)
  } finally {
    await context.close()
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})
