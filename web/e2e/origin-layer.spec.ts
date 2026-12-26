import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, openElementsTab, test, waitForDocumentReady } from './fixtures'
import { chooseOriginFile, openOrigin, openOriginMenu, saveOriginCopy } from './origin'

test('choose a scatter layer, resize its points and reopen its native copy', {
  tag: '@feature:assets.origin-opju',
}, async ({ page, app }, info) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-layer-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    async function open(file: string, capture = false) {
      const inspected = page.waitForResponse(r => new URL(r.url()).pathname === '/api/assets/import')
      const waitForPanel = await chooseOriginFile(page, file)
      const response = await inspected
      expect(response.status()).toBe(422)
      const picker = page.getByRole('dialog')
      await expect(picker).toContainText('Graph1')
      if (capture) await picker.screenshot({ path: info.outputPath('layer-choice.png') })
      await picker.getByRole('button', { name: /第 1 层|Layer 1/ }).click()
      return (await waitForPanel()).json()
    }
    const gid = 'axes_0.lines_0'
    // A different worksheet formula leaves just the independent scatter layer editable.
    const source = readFileSync(path.resolve(import.meta.dirname, '../../tests/fixtures/origin/originlab/CornerHist.opju'))
    const formula = source.indexOf('A-B')
    expect(formula).toBeGreaterThan(0)
    expect(source.lastIndexOf('A-B')).toBe(formula)
    source.write('A+B', formula)
    const isolated = info.outputPath('Isolated.opju')
    writeFileSync(isolated, source)
    await open(isolated, true)
    await openElementsTab(page)
    await page.locator(`[data-el="${gid}"]`).click()
    const size = page.locator(`[data-gid="${gid}"][data-prop="markersize"] input`)
    const resized = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
      r.request().postDataJSON()?.patches?.some((p: {gid: string; prop: string}) => p.gid === gid && p.prop === 'markersize'))
    await size.fill('12')
    await size.press('Enter')
    const hot = await (await resized).json()
    await openOriginMenu(page)
    const native = page.waitForResponse(r => new URL(r.url()).pathname.startsWith('/api/assets/origin-preview/'))
    await page.locator('[data-compare-origin-page]').click()
    const dialog = page.locator('[data-dialog="origin-page-reference"]')
    const reference = await native
    expect(reference.status()).toBe(200)
    expect(new URL(reference.url()).searchParams.get('page')).toBe('Graph1')
    await expect(dialog.locator('[data-origin-reference-image="edited"]')).toHaveAttribute('alt', /当前编辑的第 1 层|Current edited layer 1/)
    const pageImage = dialog.locator('[data-origin-reference-image="native"]')
    await expect.poll(() => pageImage.evaluate(e => (e as HTMLImageElement).naturalWidth)).toBeGreaterThan(0)
    const editedImage = dialog.locator('[data-origin-reference-image="edited"]')
    expect(Math.abs((await pageImage.boundingBox())!.width - (await editedImage.boundingBox())!.width)).toBeLessThan(1)
    await dialog.screenshot({ path: info.outputPath('layer-page-reference.png') })
    await page.keyboard.press('Escape')
    const response = await saveOriginCopy(page)
    const receipt = await response.json()
    expect(response.status(), JSON.stringify(receipt)).toBe(201)
    expect(receipt.preview).toBe('retained')
    const cold = await open(path.join(receipt.export_dir, receipt.file))
    const sizes = (scene: typeof hot) => scene.manifest.elements.filter((el: {gid: string}) =>
      /^axes_0\.lines_[01]$/.test(el.gid)).map((el: {editable: {prop: string; value: number}[]}) =>
        el.editable.find(field => field.prop === 'markersize')?.value)
    expect(sizes(hot)).toHaveLength(2)
    expect(sizes(hot)[0]).toBeGreaterThan(6.57)
    expect(sizes(cold)).toEqual(sizes(hot))
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

test('a page that cannot open whole says why, and how many layers are not shown', {
  tag: '@feature:assets.origin-opju',
}, async ({ page, app }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-missing-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    const source = path.resolve(import.meta.dirname, '../../tests/fixtures/origin/originlab/CornerHist.opju')
    const waitForPanel = await chooseOriginFile(page, source)
    const picker = page.getByRole('dialog')
    await expect(picker).toContainText('Graph1 共 2 层，其中 1 层暂时无法打开。请选择图层。')
    await expect(picker).toContainText('直方图使用了自动分箱。在 Origin 中指定箱宽并保存后，可再次尝试。')
    await expect(picker).not.toContainText('打开整页')
    await picker.getByRole('button', { name: '第 1 层' }).click()
    await waitForPanel()
    await expect(page.locator('[data-status-key="canvasDrop.originHiddenLayers"]'))
      .toHaveText('CornerHist.opju 另有 1 层未显示，请在 Origin 中查看。')
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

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
