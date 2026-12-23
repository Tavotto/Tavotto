import { mkdtempSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, openElementsTab, test, waitForDocumentReady } from './fixtures'
import { openOrigin, saveOriginCopy } from './origin'

for (const example of [
  {
    title: 'edit a diagonal reference in a three-page Origin project and reopen its copy',
    file: 'Tripartite.opju', graph: 'Graph2', gid: 'axes_0.lines_5', initial: 0.5,
  },
  {
    title: 'edit a column outline on the right ordinate and reopen both linked stacks',
    file: '2Ys_StackedCol.opju', graph: '', gid: 'axes_1.barseries_1', linked: 'axes_0.barseries_0', initial: 1,
  },
  {
    title: 'edit a repeated boundary across three Origin groups and reopen its copy',
    file: 'multiBridge.opju', graph: '', gid: 'axes_0.lines_1', initial: 1,
  },
]) {
  test(example.title, async ({ page, app }, info) => {
    const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-guides-'))
    const instance = await app({ figures: project })
    try {
      await page.goto(instance.baseURL)
      await waitForDocumentReady(page)
      const gid = example.gid
      async function open(file: string) {
        const scene = await openOrigin(page, file, example.graph)
        const widthOf = (id: string) => scene.manifest.elements
          .find((el: { gid: string }) => el.gid === id)
          ?.editable.find((p: { prop: string }) => p.prop === 'linewidth')?.value
        const value = widthOf(gid)
        if (example.linked) expect(widthOf(example.linked), example.linked).toBe(value)
        return value
      }
      const source = path.resolve(import.meta.dirname, '../../tests/fixtures/origin/originlab', example.file)
      expect(await open(source)).toBe(example.initial)
      await openElementsTab(page)
      await page.locator(`[data-el="${gid}"]`).click()
      const width = page.locator(`[data-gid="${gid}"][data-prop="linewidth"] input`)
      const edited = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
          p.gid === gid && p.prop === 'linewidth' && p.value > example.initial))
      await width.fill('3')
      await width.press('Enter')
      const changed = await edited
      expect(changed.status()).toBe(200)
      // The inspector displays points at the current panel size.
      const nativeWidth = changed.request().postDataJSON().patches.find(
        (p: { gid: string; prop: string }) => p.gid === gid && p.prop === 'linewidth').value
      expect(nativeWidth).toBeGreaterThan(example.initial)
      await expect(page.locator('[data-canvas-stage] [data-display="exact"]')).toBeVisible()
      await page.screenshot({ path: info.outputPath(example.file + '-guide.png') })
      const response = await saveOriginCopy(page)
      const receipt = await response.json()
      expect(response.status(), JSON.stringify(receipt)).toBe(201)
      expect(await open(path.join(receipt.export_dir, receipt.file))).toBe(nativeWidth)
    } finally {
      await instance.stop()
      rmSync(project, { recursive: true, force: true })
    }
  })
}
