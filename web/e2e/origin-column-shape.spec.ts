import { mkdtempSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, openElementsTab, test, waitForDocumentReady } from './fixtures'
import { openOrigin, saveOriginCopy } from './origin'

test('change the shared shape from the second XYZ series and reopen the Origin copy', async ({ page, app }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-column-shape-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    await openOrigin(page, path.resolve(import.meta.dirname, '../../tests/fixtures/origin/originlab/2ZsXYZBars.opju'))
    await openElementsTab(page)
    const series = 'axes_0.barseries_1'
    await page.locator(`[data-el="${series}"]`).click()
    const shape = page.locator(`[data-gid="${series}"][data-prop="bar_shape"] [data-select-trigger]`)
    if (!await shape.isVisible()) await page.locator('[data-fold="more"] > button').click()
    await shape.click()
    const changed = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
      r.request().postDataJSON()?.patches?.some((p: { prop: string; value: string }) => p.prop === 'bar_shape' && p.value === 'partial_pyramid'))
    await page.getByRole('option', { name: /截棱锥|Truncated pyramid/ }).click()
    expect((await changed).status()).toBe(200)
    const response = await saveOriginCopy(page)
    expect(response.status()).toBe(201)
    const receipt = await response.json()
    const cold = await openOrigin(page, path.join(project, 'tavottofile', 'export', receipt.file))
    const groups = cold.manifest.elements.filter((el: { role: string }) => el.role === 'bar_series')
    expect(groups.map((el: { editable: { prop: string; value: string }[] }) =>
      el.editable.find(f => f.prop === 'bar_shape')?.value)).toEqual(['partial_pyramid', 'partial_pyramid'])
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})
