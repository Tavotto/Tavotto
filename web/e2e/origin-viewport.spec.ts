import { createHash } from 'node:crypto'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, openElementsTab, test, waitForDocumentReady } from './fixtures'
import { openOrigin as open } from './origin'

const digest = (file: string) => createHash('sha256').update(readFileSync(file)).digest('hex')

test('compare the current iris fit with the author PNG and inspect an unsupported saved density page', async ({ page, app }, info) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-reference-'))
  const instance = await app({ figures: project })
  const fixtures = path.resolve(import.meta.dirname, '../../tests/fixtures/origin')
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    await open(page, path.join(fixtures, 'iris.opju'))
    await openElementsTab(page)
    const gid = 'axes_0.lines_5'
    await page.locator(`[data-el="${gid}"]`).click()
    const width = page.locator(`[data-gid="${gid}"][data-prop="linewidth"] input`)
    const changed = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
      r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
        p.gid === gid && p.prop === 'linewidth' && p.value > 3))
    await width.fill('7')
    await width.press('Enter')
    const edited = await (await changed).json()
    await page.locator('[data-document-menu]').click()
    const snapshot = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/preview_png' &&
      r.request().postDataJSON()?.with_manifest && r.request().postDataJSON()?.w === 800)
    await page.locator('[data-compare-origin-page]').click()
    const dialog = page.locator('[data-dialog="origin-page-reference"]')
    const result = await (await snapshot).json()
    expect(result.chart_revision).toBe(edited.chart_revision)
    await expect(dialog.locator('[data-origin-reference-image="edited"]')).toHaveAttribute('src', 'data:image/png;base64,' + result.png)
    await expect(dialog.getByText(/无法读取这张图页的缩略图|thumbnail for this graph page could not be loaded/)).toBeVisible()
    const picker = dialog.locator('[data-origin-reference-file]')
    const iris = path.join(fixtures, 'iris.png')
    await picker.setInputFiles(iris)
    const original = dialog.locator('[data-origin-reference-image="native"]')
    await expect.poll(() => original.evaluate(e => (e as HTMLImageElement).naturalWidth)).toBe(1800)
    await dialog.screenshot({ path: info.outputPath('iris-reference.png') })
    const jpeg = await page.screenshot({ type: 'jpeg', clip: { x: 0, y: 0, width: 2, height: 2 } })
    await picker.setInputFiles({ name: 'other.png', mimeType: 'image/png', buffer: jpeg })
    await expect(original).toHaveCount(0)
    await expect(dialog.getByText(/请选择有效的 PNG 原图|Choose a valid PNG file/i)).toBeVisible()
    await picker.setInputFiles({ name: 'iris.png', mimeType: 'application/octet-stream', buffer: readFileSync(iris) })
    await expect.poll(() => original.evaluate(e => (e as HTMLImageElement).naturalWidth)).toBe(1800)
    await expect(original).toHaveAttribute('src', /^data:image\/png;base64,/)
    const local = await original.evaluate(async e => {
      const image = await (await fetch((e as HTMLImageElement).src)).blob()
      const hash = await crypto.subtle.digest('SHA-256', await image.arrayBuffer())
      return { type: image.type, hash: Array.from(new Uint8Array(hash)) }
    })
    expect(local.type).toBe('image/png')
    expect(Buffer.from(local.hash).toString('hex')).toBe(digest(iris))
    await page.keyboard.press('Escape')

    await page.locator('[data-document-menu]').click()
    const chooser = page.waitForEvent('filechooser')
    await page.getByRole('menuitem', { name: /打开 Origin 图|Open Origin graph/ }).click()
    const unsupported = readFileSync(path.join(fixtures, 'originlab/TerDensity.opju'))
    const layout = unsupported.indexOf(Buffer.from('080d04048a02404008', 'hex'))
    expect(layout).toBeGreaterThan(0)
    unsupported[layout + 8] = 9
    await (await chooser).setFiles({ name: 'unknown-layout.opju', mimeType: 'application/octet-stream', buffer: unsupported })
    await page.locator('[data-toast-action]').filter({ hasText: /图页缩略图|page thumbnail/i }).click()
    await expect(dialog.locator('[data-origin-reference-image="edited"]')).toHaveCount(0)
    await expect.poll(() => original.evaluate(e => (e as HTMLImageElement).naturalWidth)).toBe(200)
    const bytes = await original.evaluate(async img =>
      Array.from(new Uint8Array(await (await fetch((img as HTMLImageElement).src)).arrayBuffer())))
    expect(createHash('sha256').update(Buffer.from(bytes)).digest('hex')).toMatch(/^54b40cd0dc9df7b9/)
    await dialog.screenshot({ path: info.outputPath('density-reference.png') })
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})
