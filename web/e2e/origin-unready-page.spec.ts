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
      const panels = page.locator('[data-canvas-stage] [data-object-id]')
      await expect(panels).toHaveCount(1)
      const first = await panels.getAttribute('data-object-id')
      await page.route('**/api/engine/render**', route =>
        String(route.request().postDataJSON()?.id).includes('Graph2') ? route.fulfill({ status: 500, body: '{}' }) : route.continue())
      await chooseOriginFile(page, source, 'Graph2')
      await page.getByRole('dialog').getByRole('button', { name: 'Graph2', exact: true }).click()
      await expect(panels).toHaveCount(2)
      await expect(page.getByRole('dialog')).toHaveCount(0)
      // 先选回第一页：按图页名认它，恰好一个
      await page.locator(`[data-canvas-stage] [data-object-id="${first}"]`).click()
      const response = await saveOriginCopy(page, { screenshot: test.info().outputPath('menu.png') })
      expect(response.status()).toBe(201)
      expect(response.request().postDataJSON().pages.map((p: { origin_source: { page: string } }) => p.origin_source.page)).toEqual(['Graph4'])
      const toast = page.locator('[data-toast-layout][data-state="open"]', { hasText: /Graph2 (未能更新|could not be updated)/ })
      await expect(toast).toBeVisible()
      if (process.env.SHOTS) {
        await page.mouse.move(5, 5)
        await page.waitForTimeout(1500)
        const hint = page.locator('[data-toast-layout]', { hasText: /连接源脚本后|source script/ })
        if (await hint.count()) await hint.getByRole('button').last().click()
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

// 单页工程的预览还没有时，点保存先画一次：画成就存出；重画也没画成时说无法渲染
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
    await expect(page.locator('[data-toast-layout][data-state="open"]', { hasText: '无法渲染，请重试后再保存' })).toBeVisible()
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

// 绘图环境对不上时不叫用户重试，沿用那一句
test('saving with a mismatched drawing environment says so', async ({ browser, app }) => {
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
      return broken ? route.fulfill({ status: 409, json: { code: 'chart_engine_mismatch' } }) : route.continue()
    })
    await chooseOriginFile(page, path.resolve(import.meta.dirname, '../../tests/fixtures/origin/iris.opju'))
    await expect(page.locator('[data-canvas-stage] [data-object-id]')).toHaveCount(1, { timeout: 60_000 })
    await expect.poll(() => renders, { timeout: 60_000 }).toBeGreaterThan(0)
    let saves = 0
    page.on('request', request => { if (new URL(request.url()).pathname === '/api/assets/origin-copy') saves++ })

    const before = renders
    await openOriginMenu(page)
    await page.locator('[data-save-origin-copy]').click()
    await expect(page.locator('[data-toast-layout][data-state="open"]', { hasText: '当前绘图环境与计算图表要求不一致' })).toBeVisible()
    expect(renders).toBeGreaterThan(before)
    expect(saves).toBe(0)

  } finally {
    await context.close()
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

// 画布那边的那次渲染确实还没回来时，保留原句
test('saving while the page is still being drawn says so', async ({ browser, app }) => {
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
      if (renders === 1) return new Promise<void>(() => {})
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

  } finally {
    await context.close()
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

// 存回时服务端留下没写的图页，和画布这边画不出的用同一句
test('a page the server leaves out is named', async ({ browser, app }) => {
  test.setTimeout(120_000)
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-unready-'))
  const instance = await app({ figures: project })
  const context = await browser.newContext({ locale: 'zh-CN', viewport: { width: 1360, height: 840 } })
  const page = await context.newPage()
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    await openOrigin(page, path.resolve(import.meta.dirname, '../../tests/fixtures/origin/iris.opju'))
    await page.route(/\/api\/assets\/origin-copy/, async route => {
      const response = await route.fetch()
      await route.fulfill({ response, json: { ...await response.json(), pages_not_updated: ['Graph2'] } })
    })
    expect((await saveOriginCopy(page)).status()).toBe(201)
    await expect(page.locator('[data-toast-layout][data-state="open"]', { hasText: 'Graph2 未能更新，在工程文件中保持原样。' })).toBeVisible()
  } finally {
    await context.close()
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})
