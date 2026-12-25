import { createHash } from 'node:crypto'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, openElementsTab, test, waitForDocumentReady } from './fixtures'
import { openOrigin as open, openOriginMenu, saveOriginCopy as save } from './origin'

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
    await openOriginMenu(page)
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

    await openOriginMenu(page)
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

test('move an iris plot across the page edge and save without a confirmation', async ({ page, app }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-viewport-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    await open(page, path.resolve(import.meta.dirname, '../../tests/fixtures/origin/iris.opju'))
    await openElementsTab(page)
    await page.locator('[data-el="axes_0"]').click()
    const input = page.locator('[data-gid="axes_0"][data-prop="position"] input[aria-label~="X"]')
    if (!await input.isVisible()) await page.locator('[data-fold="background"] > button').click()
    const moved = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
      r.request().postDataJSON()?.patches?.some((p: { prop: string; value: number[] }) => p.prop === 'position' && p.value[0] < 0))
    await input.fill('-0.017')
    await input.press('Enter')
    const render = await moved
    expect(render.status()).toBe(200)
    const target = render.request().postDataJSON().patches.find((p: { prop: string }) => p.prop === 'position').value
    // The page grid cannot hold the exact number. Nothing visible changes, so nothing is asked.
    const response = await save(page)
    expect(response.status()).toBe(201)
    const receipt = await response.json()
    const cold = await open(page, path.join(project, 'tavottofile', 'export', receipt.file))
    const axes = cold.manifest.elements.find((el: { gid: string }) => el.gid === 'axes_0')
    const reopened = axes.editable.find((f: { prop: string }) => f.prop === 'position').value
    expect(reopened).toHaveLength(4)
    reopened.forEach((edge: number, i: number) => expect(Math.abs(edge - target[i])).toBeLessThan(5e-4))
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

test('narrow a colour scale, preview the nearest native size and reopen it', async ({ page, app }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-scale-size-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    await open(page, path.resolve(import.meta.dirname, '../../tests/fixtures/origin/flights.opju'))
    await openElementsTab(page)
    await page.locator('[data-el="axes_1.colorbar"]').click()
    const input = page.locator('[data-gid="axes_1"][data-prop="position"] input').nth(2)
    if (!await input.isVisible()) await page.locator('[data-fold="background"] > button').click()
    const narrowed = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
      r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number[] }) =>
        p.gid === 'axes_1' && p.prop === 'position' && p.value[2] === 0.028))
    await input.fill('0.028')
    await input.press('Enter')
    expect((await narrowed).status()).toBe(200)
    const review = await save(page)
    expect(review.status()).toBe(409)
    const data = await review.json()
    expect(data.code).toBe('origin_copy_viewport')
    expect(data.params.patches).toHaveLength(1)
    const target = data.params.patches[0].value
    const preview = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
      r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number[] }) =>
        p.gid === 'axes_1' && p.prop === 'position' && p.value[2] === target[2]))
    await page.getByRole('button', { name: /预览 Origin 效果|Preview in Origin/ }).click()
    expect((await preview).status()).toBe(200)
    const response = await save(page)
    expect(response.status()).toBe(201)
    const receipt = await response.json()
    const cold = await open(page, path.join(project, 'tavottofile', 'export', receipt.file))
    const axes = cold.manifest.elements.find((el: { gid: string }) => el.gid === 'axes_1')
    expect(axes.editable.find((f: { prop: string }) => f.prop === 'position').value).toEqual(target)
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

test('edit an axes-only Origin page and reopen its native copy', async ({ page, app }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-axes-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    const source = path.resolve(import.meta.dirname, '../../tests/fixtures/origin/originlab/PStackedBarMap.opju')
    const original = await open(page, source, 'Graph2')
    expect(original.svg).toContain('>X Axis Title</text>')
    expect(original.svg).toContain('>% (1)</text>')
    await openElementsTab(page)
    await page.locator('[data-el="axes_0"]').press('ArrowRight')
    async function editText(gid: string, value: string) {
      await page.locator(`[data-el="${gid}"]`).click()
      const field = page.locator('[data-prop="text"] [data-rich-text="field"]')
      const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
          p.gid === gid && p.prop === 'text' && p.value === value))
      await field.fill(value)
      await field.press('Enter')
      expect((await rendered).status()).toBe(200)
    }
    async function reopenCopy() {
      const saved = await save(page)
      expect(saved.status()).toBe(201)
      return open(page, path.join(project, 'tavottofile', 'export', (await saved.json()).file), 'Graph2')
    }
    await editText('axes_0.xlabel', 'Exposure (h)')
    await page.locator('[data-el="axes_0.legend"]').press('ArrowRight')
    const entry = 'axes_0.legend.texts_0'
    await editText(entry, '')
    const cold = await reopenCopy()
    expect(cold.svg).toContain('>Exposure (h)</text>')
    expect(cold.svg).not.toContain('>% (1)</text>')
    await openElementsTab(page)
    await page.locator('[data-el="axes_0"]').press('ArrowRight')
    await page.locator('[data-el="axes_0.legend"]').press('ArrowRight')
    await editText(entry, 'Named again')
    expect((await reopenCopy()).svg).toContain('>Named again</text>')
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

for (const { figure, source, plots, absent, remaining } of [
  { figure: 'iris', source: 'iris.opju', plots: ['axes_0.lines_0', 'axes_0.fill_0', 'axes_0.lines_5'], absent: ['Setosa', 'Linear fit'], remaining: 'Versicolor' },
  { figure: 'scale', source: 'flights.opju', plots: ['axes_1.yticks'], absent: ['104.0', '622.0'], remaining: 'Passengers' },
  { figure: 'column', source: 'originlab/BarStyle.opju', plots: ['axes_0.barseries_0'], absent: ['Male'], remaining: 'Female' },
]) {
  test('hide ' + figure + ' plots and show them again from a reopened Origin copy', async ({ page, app }, info) => {
    const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-visibility-'))
    const instance = await app({ figures: project })
    const receiver = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-reopened-'))
    const original = path.resolve(import.meta.dirname, '../../tests/fixtures/origin', source)
    const originalSha = digest(original)
    let fresh: typeof instance | undefined
    try {
      await page.goto(instance.baseURL)
      await waitForDocumentReady(page)
      const initial = await open(page, original)
      const change = async (gid: string, visible: boolean) => {
        const row = page.locator(`[data-el="${gid}"]`)
        await row.click({ button: 'right' })
        // Show can remove an imported Hide override when the base row is
        // already visible. Assert the resulting object, not the patch shape.
        const rendered = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render'
          && r.request().postDataJSON()?.id?.startsWith(path.basename(original, '.opju')))
        await page.getByRole('menuitem', { name: visible ? /恢复显示|Show again/ : /隐藏|Hide/ }).click()
        const response = await rendered
        expect(response.status()).toBe(200)
        const view = await response.json()
        const item = view.manifest.elements.find((e: { gid: string }) => e.gid === gid)
        expect(item.editable.find((f: { prop: string }) => f.prop === 'visible').value).toBe(visible)
        return view
      }
      const copy = async (root: string) => {
        const response = await save(page)
        expect(response.status()).toBe(201)
        const { file } = await response.json()
        return path.join(root, 'tavottofile', 'export', file)
      }
      await openElementsTab(page)
      for (const gid of plots.slice(0, -1)) await change(gid, false)
      let hidden = await change(plots[plots.length - 1]!, false)
      if (figure === 'column') {
        const gid = 'axes_0.barseries_1'
        await page.locator(`[data-el="${gid}"]`).click()
        const width = page.locator(`[data-gid="${gid}"][data-prop="bar_width"] input`)
        if (!await width.isVisible()) await page.locator('[data-fold="more"] > button').click()
        await expect(width).toHaveValue('0.8')
        const changed = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
          r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
            p.gid === gid && p.prop === 'bar_width' && p.value === 0.315))
        await width.fill('0.63')
        await width.press('Enter')
        hidden = await (await changed).json()
        await expect(width).toHaveValue('0.63')
      }
      for (const label of absent) {
        expect(initial.svg).toContain('>' + label + '</text>')
        expect(hidden.svg).not.toContain('>' + label + '</text>')
      }
      expect(hidden.svg).toContain('>' + remaining + '</text>')
      const file = await copy(project)
      expect(digest(file)).not.toBe(originalSha)
      // The original can remain selected after a second import. Only the
      // native copy exists in this new project, without any prior overrides.
      fresh = await app({ figures: receiver })
      await page.goto(fresh.baseURL)
      await waitForDocumentReady(page)
      const imported = await open(page, file)
      expect(imported.svg).toBe(hidden.svg)
      await openElementsTab(page)
      await page.screenshot({ path: info.outputPath(figure + '-hidden.png') })
      for (const gid of plots.slice(0, -1)) await change(gid, true)
      const restored = await change(plots[plots.length - 1]!, true)
      if (figure === 'column') {
        for (const gid of ['axes_0.barseries_0', 'axes_0.barseries_1']) {
          const series = restored.manifest.elements.find((e: { gid: string }) => e.gid === gid)
          expect(series.editable.find((f: { prop: string }) => f.prop === 'bar_width').value).toBeCloseTo(0.315, 6)
        }
        expect(restored.svg).toContain('>Male</text>')
      } else {
        expect(restored.svg).toBe(initial.svg)
      }
      const savedAgain = await copy(receiver)
      // The column project also refreshes its embedded page preview.
      if (figure === 'iris') expect(digest(savedAgain)).toBe(originalSha)
      expect(digest(original)).toBe(originalSha)
      await page.screenshot({ path: info.outputPath(figure + '-shown.png') })
    } finally {
      await fresh?.stop()
      await instance.stop()
      rmSync(receiver, { recursive: true, force: true })
      rmSync(project, { recursive: true, force: true })
    }
  })
}

test('edit an iris legend frame and preview the loss of its hidden pen before saving', async ({ page, app }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-frame-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    const source = path.resolve(import.meta.dirname, '../../tests/fixtures/origin/iris.opju')
    await open(page, source)
    const gid = 'axes_0.legend'
    const render = (prop: string, value: number | boolean) => page.waitForResponse(r =>
      new URL(r.url()).pathname === '/api/engine/render' &&
      r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
        p.gid === gid && p.prop === prop && p.value === value))
    async function toggle(on: boolean) {
      await openElementsTab(page)
      await page.locator('[data-el="axes_0.legend"]').click()
      const changed = render('frameon', on)
      await page.locator('[data-gid="axes_0.legend"][data-prop="frameon"] [role="switch"]').click()
      expect((await changed).status()).toBe(200)
    }
    async function reopen() {
      const response = await save(page)
      expect(response.status()).toBe(201)
      const cold = await open(page, path.join(project, 'tavottofile', 'export', (await response.json()).file))
      const legend = cold.manifest.elements.find((el: { gid: string }) => el.gid === gid)
      return (prop: string) => legend.editable.find((f: { prop: string }) => f.prop === prop).value
    }
    await toggle(true)
    const width = page.locator('[data-gid="axes_0.legend"][data-prop="frame_linewidth"] input')
    // The inspector shows printed points. Entering the upper limit also
    // reaches that limit in the imported page's unscaled units.
    const changed = render('frame_linewidth', 4)
    await width.fill('4')
    await width.press('Enter')
    expect((await changed).status()).toBe(200)
    const framed = await reopen()
    expect(framed('frame_linewidth')).toBe(4)
    await toggle(false)
    const review = await save(page)
    expect(review.status()).toBe(409)
    expect((await review.json()).code).toBe('origin_copy_legend_frame')
    const preview = render('frame_linewidth', 1)
    await page.getByRole('button', { name: /预览 Origin 效果|Preview in Origin/ }).click()
    expect((await preview).status()).toBe(200)
    const cleared = await reopen()
    expect(cleared('frameon')).toBe(false)
    expect(cleared('frame_linewidth')).toBe(1)
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

test('move the iris fit behind the points and reopen the ordered graph', {
  tag: '@feature:assets.origin-opju',
}, async ({ page, app }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-stack-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    const source = path.resolve(import.meta.dirname, '../../tests/fixtures/origin/iris.opju')
    const original = digest(source)
    await open(page, source)
    await openElementsTab(page)
    const fit = 'axes_0.lines_5'
    const second = 'axes_0.lines_1'
    async function moveBack(gid: string, from: number) {
      await page.locator(`[data-el="${gid}"]`).click()
      const advanced = page.locator('[data-source-advanced]')
      const expand = advanced.locator('[data-summary-row] > button')
      if (await expand.getAttribute('aria-expanded') === 'false') await expand.click()
      const order = advanced.locator(`[data-gid="${gid}"][data-prop="zorder"] input`)
      await expect(order).toHaveValue(String(from))
      const change = page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
        r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: number }) =>
          p.gid === gid && p.prop === 'zorder' && p.value === 1))
      await order.fill('1')
      await order.press('Enter')
      const hot = await change
      expect(hot.status()).toBe(200)
      return hot.json()
    }
    const first = await moveBack(fit, 5)
    const next = await moveBack(second, 3)
    const hot = await moveBack(fit, 2)
    const saved = await save(page)
    expect(saved.status()).toBe(201)
    const cold = await open(page, path.join(project, 'tavottofile', 'export', (await saved.json()).file))
    const ranks = (view: typeof cold) => [fit, second, 'axes_0.lines_0', 'axes_0.fill_0'].map(gid =>
      view.manifest.elements.find((e: { gid: string }) => e.gid === gid)
        .editable.find((field: { prop: string }) => field.prop === 'zorder').value)
    expect(ranks(first)).toEqual([1, 3, 2, 5])
    expect(ranks(next)).toEqual([2, 1, 3, 5])
    expect(ranks(hot)).toEqual([1, 2, 3, 5])
    expect(ranks(cold)).toEqual(ranks(hot))
    expect(digest(source)).toBe(original)
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

test('preview solid text on white before saving a translucent axis label to an Origin copy', async ({ page, app }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-text-'))
  const instance = await app({ figures: project })
  try {
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    const source = path.resolve(import.meta.dirname, '../../tests/fixtures/origin/iris.opju')
    const original = digest(source)
    await open(page, source)
    await openElementsTab(page)
    const gid = 'axes_0.xlabel'
    await page.locator('[data-el="axes_0.xlabel"]').click()
    const field = page.locator('[data-gid="axes_0.xlabel"][data-prop="alpha"] input')
    if (!await field.isVisible()) await page.locator('[data-fold="more"] > button').click()
    const render = (alpha: number) => page.waitForResponse(r => new URL(r.url()).pathname === '/api/engine/render' &&
      r.request().postDataJSON()?.patches?.some((p: { gid: string; prop: string; value: unknown }) =>
        p.gid === gid && p.prop === 'alpha' && p.value === alpha))
    const updated = render(.6)
    await field.fill('60')
    await field.press('Enter')
    expect((await updated).status()).toBe(200)
    const review = await save(page)
    expect(review.status()).toBe(409)
    expect((await review.json()).code).toBe('origin_copy_text_opacity')
    const accepted = render(1)
    await page.getByRole('button', { name: /预览 Origin 效果|Preview in Origin/ }).click()
    expect((await accepted).status()).toBe(200)
    const saved = await save(page)
    expect(saved.status()).toBe(201)
    const cold = await open(page, path.join(project, 'tavottofile', 'export', (await saved.json()).file))
    const label = cold.manifest.elements.find((el: { gid: string }) => el.gid === gid)
    const value = (prop: string) => label.editable.find((f: { prop: string }) => f.prop === prop).value
    expect(value('text')).toBe('Sepal length (cm)')
    expect(value('color')).toBe('#666666')
    expect(value('alpha')).toBe(1)
    expect(digest(source)).toBe(original)
  } finally {
    await instance.stop()
    rmSync(project, { recursive: true, force: true })
  }
})
