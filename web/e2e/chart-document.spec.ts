import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { expect, startApp, test, waitForDocumentReady } from './fixtures'

test.use({ actionTimeout: 20_000 })

const SOURCE = '<svg xmlns="http://www.w3.org/2000/svg" width="100pt" height="100pt" viewBox="0 0 100 100">' +
  '<rect width="100" height="100" fill="white"/>' +
  '<path id="old_axis" d="M10 10L10 90L90 90" fill="none" stroke="black"/>' +
  '<path id="curve" d="M10 90L90 10" fill="none" stroke="#888888"/>' +
  '<text id="keep" x="3" y="7" font-size="5">Source keep</text></svg>'

async function flushProjectLayout(page: Page) {
  await page.keyboard.press('ControlOrMeta+s')
  const name = page.locator('[data-timeline-quick-name-input]')
  await expect(name).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(name).toHaveCount(0)
}

test('packages only the active canvas and reopens it in a fresh project', {
  tag: '@feature:canvas.package-current',
}, async ({ app, page }) => {
  test.setTimeout(240_000)
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-canvas-package-'))
  const layoutName = 'SharingLayout'
  const c1 = 'private'
  const c2 = 'shared'
  let sender: Awaited<ReturnType<typeof startApp>> | undefined
  try {
    writeFileSync(path.join(project, 'chart.svg'), SOURCE)
    writeFileSync(path.join(project, 'private.svg'), SOURCE.replace('Source keep', 'Private note'))
    writeFileSync(path.join(project, 'inset.pdf'), readFileSync(path.join(
      import.meta.dirname, '..', '..', 'examples', 'figures', 'Fig1_kinetics.pdf',
    )))
    sender = await startApp({ figures: project })
    const canvas = (id: string, name: string, fileId: string) => ({
      id, name, schema: 2, page: { w: 120, h: 100 }, guides: [], updatedAt: 1,
      objects: [{
        id: id + '-panel', type: 'panel', x: 20, y: 20, w: 50, h: 50,
        fileId, fileKind: 'svg', nativeW: 100 * 25.4 / 72, nativeH: 100 * 25.4 / 72,
        overrides: [],
      }],
    })
    const shared = canvas(c2, 'Shared canvas', 'chart.svg')
    shared.objects.push({
      ...shared.objects[0], id: 'shared-inset', fileId: 'inset.pdf', fileKind: 'pdf',
      x: 80, w: 25, h: 20, nativeW: 100, nativeH: 80,
    })
    const layout = {
      schema: 3, project: { id: 'sharing-test', name: layoutName },
      canvases: [
        canvas(c1, 'Private canvas', 'private.svg'),
        shared,
      ],
      activeCanvasId: c1, createdAt: 1, updatedAt: 1,
    }
    const layoutURL = sender.baseURL + '/api/layouts/' + layoutName
    const seeded = await page.request.post(layoutURL + '?target=project', { data: layout })
    expect(seeded.ok(), await seeded.text()).toBe(true)
    await page.goto(sender.baseURL)
    const documentMenu = page.getByRole('button', { name: /^(文档|排版)：/ })
    await documentMenu.click()
    await page.getByRole('menuitem', { name: /^打开(文档|排版)/ }).click()
    await page.getByRole('dialog').getByRole('button', { name: new RegExp(layoutName) }).click()
    await waitForDocumentReady(page)
    await page.locator('[data-all-canvases]').click()
    await page.locator('[data-all-canvases-item="shared"]').click()
    await expect(page.locator('[data-canvas-tab="shared"]')).toHaveAttribute('aria-selected', 'true')
    const panel = page.locator('[data-canvas-stage] [data-object-id="shared-panel"]')
    await panel.click({ button: 'right' })
    await page.locator('[data-quick-item="bind-chart"]').click()
    // 绑定对话框（#1884）：先贴数据，再选原图里的线与 X / Y 列；绘图区与坐标轴元素收在「更多设置」里
    const binding = page.locator('[data-chart-bind-dialog]')
    await binding.locator('[data-chart-data]').fill('x,y\n0,25\n10,25\n')
    const pick = async (scope: ReturnType<Page['locator']>, label: string, value: string) => {
      await scope.getByRole('combobox', { name: label, exact: true }).click()
      await page.locator(`[data-select-option="${value}"]`).click()
    }
    const series = binding.locator('[data-chart-series="0"]')
    await pick(series, '原图里的线', 'curve')
    await pick(series, 'X 列', 'x')
    await pick(series, 'Y 列', 'y')
    await binding.getByText('更多设置', { exact: true }).click()
    for (const [index, value] of [10, 10, 80, 80].entries()) {
      await binding.locator(`[data-chart-rect="${index}"]`).fill(String(value))
    }
    await binding.locator('[data-chart-axes-nodes]').fill('old_axis')
    await page.locator('[data-chart-bind-action="preview"]').click()
    const confirmBinding = page.locator('[data-chart-bind-action="confirm"]')
    await expect(confirmBinding).toBeEnabled({ timeout: 60_000 })
    await confirmBinding.click()
    // 画布上是内联 SVG 还是位图取决于选中与渲染时机；这里只认「是这一版自己的精确图」
    const exact = panel.locator('[data-display="exact"]')
    await expect(exact).toHaveCount(1, { timeout: 60_000 })
    await flushProjectLayout(page)
    const before = await (await page.request.get(layoutURL)).text()
    type Saved = { canvases: { id: string; objects: { id: string; chart?: unknown; chartSource?: unknown }[] }[] }
    const boundPanel = (doc: Saved) => doc.canvases.find((item) => item.id === c2)?.objects.find((o) => o.id === 'shared-panel')
    const sentPanel = boundPanel(JSON.parse(before) as Saved)
    expect(sentPanel?.chart).toBeTruthy()
    expect(sentPanel?.chartSource).toBeTruthy()

    await documentMenu.click()
    const packaging = page.waitForResponse(response => new URL(response.url()).pathname === '/api/package')
    await page.getByRole('menuitem', { name: '仅打包当前画布', exact: true }).click()
    const packed = await packaging
    expect(packed.ok(), await packed.text()).toBe(true)
    const { name, url, chart_sources } = await packed.json()
    expect(chart_sources).toBe(1)
    expect(name).toMatch(/^Shared_canvas_/)
    await expect(page.locator('[data-canvas-tab="private"]')).toBeVisible()
    expect(await (await page.request.get(layoutURL)).text()).toBe(before)
    const archive = await page.request.get(sender.baseURL + url)
    expect(archive.ok(), await archive.text()).toBe(true)
    const buffer = await archive.body()
    await sender.stop()
    sender = undefined

    const receiver = await app({ noProject: true })
    const destination = path.join(receiver.home, 'received canvas')
    await page.goto(receiver.baseURL)
    const chooser = page.waitForEvent('filechooser')
    await page.locator('[data-install-project-package]').click()
    await (await chooser).setFiles({ name, mimeType: 'application/zip', buffer })
    await page.locator('[data-project-package-destination]').fill(destination, { timeout: 60_000 })
    const installation = page.waitForResponse(response =>
      new URL(response.url()).pathname === '/api/package/install', { timeout: 90_000 })
    await page.locator('[data-project-package-install]').click()
    const installed = await installation
    expect(installed.status(), await installed.text()).toBe(201)
    const received = (await installed.json()).doc
    expect(received.activeCanvasId).toBe(c2)
    expect(received.canvases.map((item: { id: string }) => item.id)).toEqual([c2])
    expect(existsSync(path.join(destination, 'private.svg'))).toBe(false)
    expect(existsSync(path.join(destination, 'inset.pdf'))).toBe(true)
    await page.locator('[data-project-package-open]').click()
    const continueEditing = page.locator('[data-project-package-continue]')
    await continueEditing.click({ timeout: 80_000 })
    await expect(continueEditing).toBeHidden()
    await waitForDocumentReady(page)
    // 绑定随包走：图表模型原样到达新项目，重开后仍是精确图
    expect(boundPanel(received as Saved)?.chart).toEqual(sentPanel?.chart)
    expect(boundPanel(received as Saved)?.chartSource).toBeTruthy()
    await expect(exact).toHaveCount(1, { timeout: 60_000 })
    await expect(page.locator('[data-canvas-tab="private"]')).toHaveCount(0)

    await page.locator('[data-onboarding-anchor="export"]').click()
    const pdf = page.locator('[data-export-format="pdf"] input')
    await expect(pdf).toBeVisible()
    if (!(await pdf.isChecked())) await pdf.check()
    const png = page.locator('[data-export-format="png"] input')
    if (await png.isChecked()) await png.uncheck()
    const exportStarted = page.waitForResponse(response =>
      new URL(response.url()).pathname === '/api/export/start' && response.request().method() === 'POST')
    await page.locator('[data-export-start]').click()
    const job = await exportStarted
    expect(job.ok(), await job.text()).toBe(true)
    expect(job.request().postDataJSON().scope).toBe('canvas')
    const { export_dir } = await job.json()
    await expect(page.locator('[data-export-result]')).toBeVisible({ timeout: 60_000 })
    const files = readdirSync(export_dir).filter(file => file.endsWith('.pdf'))
    expect(files).toHaveLength(1)
    expect(readFileSync(path.join(export_dir, files[0])).subarray(0, 5).toString()).toBe('%PDF-')
  } finally {
    await sender?.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

test('packages selected canvases and installs only their resources', {
  tag: '@feature:canvas.package-selection',
}, async ({ app, page }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-selected-canvases-'))
  const layoutName = 'SelectedSharing'
  let sender: Awaited<ReturnType<typeof startApp>> | undefined
  try {
    const pdf = readFileSync(path.join(import.meta.dirname, '..', '..', 'examples', 'figures', 'Fig1_kinetics.pdf'))
    for (const id of ['private', 'shared', 'detail']) writeFileSync(path.join(project, id + '.pdf'), pdf)
    sender = await startApp({ figures: project })
    const canvases = ['private', 'shared', 'detail'].map(id => ({
      id, name: id, schema: 2, page: { w: 120, h: 100 }, guides: [], updatedAt: 1,
      objects: [{
        id: id + '-panel', type: 'panel', x: 20, y: 20, w: 50, h: 40,
        fileId: id + '.pdf', fileKind: 'pdf', nativeW: 73, nativeH: 58, overrides: [],
      }],
    }))
    const layoutURL = sender.baseURL + '/api/layouts/' + layoutName
    const seeded = await page.request.post(layoutURL + '?target=project', {
      data: {
        schema: 3, project: { id: 'sharing-selection', name: layoutName },
        canvases, activeCanvasId: 'private', createdAt: 1, updatedAt: 1,
      },
    })
    expect(seeded.ok(), await seeded.text()).toBe(true)
    const before = await (await page.request.get(layoutURL)).text()
    await page.goto(sender.baseURL)
    const documentMenu = page.getByRole('button', { name: /^(文档|排版)：/ })
    await documentMenu.click()
    await page.getByRole('menuitem', { name: /^打开(文档|排版)/ }).click()
    await page.getByRole('dialog').getByRole('button', { name: new RegExp(layoutName) }).click()
    await waitForDocumentReady(page)
    await expect(page.locator('[data-canvas-tab="private"]')).toHaveAttribute('aria-selected', 'true')

    await documentMenu.click()
    const fullExport = page.waitForResponse(response => new URL(response.url()).pathname === '/api/package')
    await page.getByRole('menuitem', { name: '导出项目包', exact: true }).click()
    const fullPackage = await fullExport
    expect(fullPackage.ok(), await fullPackage.text()).toBe(true)
    expect(fullPackage.request().postDataJSON().canvas_ids).toEqual(['private', 'shared', 'detail'])
    expect(await fullPackage.json()).toMatchObject({ document_format: 'v4', assets: 3 })

    await expect(documentMenu).toHaveAttribute('aria-expanded', 'false')
    await documentMenu.press('ArrowDown')
    await page.getByRole('menuitem', { name: '打包所选画布', exact: true }).click()
    const selection = page.getByRole('dialog', { name: '打包所选画布' })
    const submit = selection.getByRole('button', { name: '打包所选画布' })
    const privateCanvas = selection.locator('[data-package-canvas="private"]')
    await expect(privateCanvas).toBeChecked()
    await privateCanvas.uncheck()
    await expect(submit).toBeDisabled()
    await selection.locator('[data-package-canvas="detail"]').check()
    await selection.locator('[data-package-canvas="shared"]').check()
    const exporting = page.waitForResponse(response => new URL(response.url()).pathname === '/api/package')
    await submit.click()
    const packed = await exporting
    expect(packed.ok(), await packed.text()).toBe(true)
    expect(packed.request().postDataJSON().canvas_ids).toEqual(['shared', 'detail'])
    const { name, url, assets } = await packed.json()
    expect(assets).toBe(2)
    await expect(selection).toBeHidden()
    await expect(page.locator('[data-canvas-tab="private"]')).toHaveAttribute('aria-selected', 'true')
    expect(await (await page.request.get(layoutURL)).text()).toBe(before)
    const archive = await page.request.get(sender.baseURL + url)
    expect(archive.ok()).toBe(true)
    const buffer = await archive.body()
    await sender.stop()
    sender = undefined

    const receiver = await app({ noProject: true })
    const destination = path.join(receiver.home, 'received canvases')
    await page.goto(receiver.baseURL)
    const chooser = page.waitForEvent('filechooser')
    await page.locator('[data-install-project-package]').click()
    await (await chooser).setFiles({ name, mimeType: 'application/zip', buffer })
    await page.locator('[data-project-package-destination]').fill(destination, { timeout: 60_000 })
    const installation = page.waitForResponse(response =>
      new URL(response.url()).pathname === '/api/package/install', { timeout: 90_000 })
    await page.locator('[data-project-package-install]').click()
    const installed = await installation
    expect(installed.status(), await installed.text()).toBe(201)
    const received = (await installed.json()).doc
    expect(received.activeCanvasId).toBe('shared')
    expect(received.canvases.map((item: { id: string }) => item.id)).toEqual(['shared', 'detail'])
    expect(existsSync(path.join(destination, 'private.pdf'))).toBe(false)
    for (const id of ['shared', 'detail']) expect(readFileSync(path.join(destination, id + '.pdf'))).toEqual(pdf)

    await page.locator('[data-project-package-open]').click()
    await page.locator('[data-project-package-continue]').click({ timeout: 80_000 })
    await waitForDocumentReady(page)
    await expect(page.locator('[data-canvas-stage] [data-object-id="shared-panel"]')).toBeVisible()
    await page.locator('[data-all-canvases]').click()
    await expect(page.locator('[data-all-canvases-item="private"]')).toHaveCount(0)
    await page.locator('[data-all-canvases-item="detail"]').click()
    await expect(page.locator('[data-canvas-stage] [data-object-id="detail-panel"]')).toBeVisible()
  } finally {
    await sender?.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

test('canvas PDF export adds bookmarks to two instances of the same figure', {
  tag: '@feature:export.pdf-panel-bookmarks',
}, async ({ app, page }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-pdf-bookmarks-'))
  const layoutName = 'BookmarkLayout'
  const fileId = 'panel.pdf'
  let instance: Awaited<ReturnType<typeof startApp>> | undefined
  try {
    writeFileSync(path.join(project, fileId), readFileSync(path.join(
      import.meta.dirname, '..', '..', 'examples', 'figures', 'Fig1_kinetics.pdf',
    )))
    instance = await app({ figures: project })
    const panel = {
      type: 'panel', y: 20, w: 50, h: 40, fileId, fileKind: 'pdf', nativeW: 100, nativeH: 80,
      overrides: [],
    }
    const saved = await page.request.post(instance.baseURL + '/api/layouts/' + layoutName + '?target=project', {
      data: {
        schema: 3, project: { id: 'bookmark-test', name: layoutName },
        canvases: [{
          id: 'c1', name: layoutName, schema: 2, page: { w: 140, h: 100 }, guides: [], updatedAt: 1,
          objects: [
            { ...panel, id: 'bookmark-left', name: 'Left panel', x: 15 },
            { ...panel, id: 'bookmark-right', name: 'Right panel', x: 75 },
          ],
        }],
        activeCanvasId: 'c1', createdAt: 1, updatedAt: 1,
      },
    })
    expect(saved.ok(), await saved.text()).toBe(true)
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    await page.keyboard.press('ControlOrMeta+k')
    await page.locator('[data-palette-input]').fill('打开排版')
    await page.locator('[data-cmd-id="load-layout"]').click()
    await page.locator('[data-layout-row="BookmarkLayout"]').click()
    await expect(page.locator('[data-canvas-stage] [data-object-id="bookmark-right"]')).toBeVisible()
    await page.locator('[data-onboarding-anchor="export"]').click()
    const dialog = page.locator('[data-export-group="format"]')
    const pdf = dialog.locator('[data-export-format="pdf"] input')
    await expect(pdf).toBeVisible()
    if (!(await pdf.isChecked())) await pdf.check()
    await expect(dialog.locator('[data-export-pdf-bookmarks]')).toHaveCount(0)
    const started = page.waitForResponse(r =>
      new URL(r.url()).pathname === '/api/export/start' && r.request().method() === 'POST')
    await page.locator('[data-export-start]').click()
    const job = await started
    expect(job.ok(), await job.text()).toBe(true)
    const request = job.request().postDataJSON()
    expect(request.pdf_panel_bookmarks).toBe(true)
    expect(request.canvas.objects.map((o: { bookmark_title: string }) => o.bookmark_title))
      .toEqual(['Left panel', 'Right panel'])
    const { export_dir } = await job.json()
    await expect(page.locator('[data-export-result]')).toBeVisible({ timeout: 60_000 })
    const files = readdirSync(export_dir).filter(name => name.endsWith('.pdf'))
    expect(files).toHaveLength(1)
    const published = readFileSync(path.join(export_dir, files[0])).toString('latin1')
    expect(published.match(/\/FitR\b/g)).toHaveLength(2)
  } finally {
    await instance?.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

test('canvas PDF export adds an annotation layer and a text attachment', {
  tag: ['@feature:export.pdf-annotation-layer', '@feature:export.pdf-text-attachment', '@feature:export.pdf-panel-layers'],
}, async ({ app, page }) => {
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-pdf-annotation-layer-'))
  const name = 'LayeredCanvas'
  const fileId = 'panel.pdf'
  let instance: Awaited<ReturnType<typeof startApp>> | undefined
  try {
    writeFileSync(path.join(project, fileId), readFileSync(path.join(
      import.meta.dirname, '..', '..', 'examples', 'figures', 'Fig1_kinetics.pdf',
    )))
    instance = await app({ figures: project })
    const saved = await page.request.post(instance.baseURL + '/api/layouts/' + name + '?target=project', {
      data: {
        schema: 3, project: { id: 'pdf-layer-test', name },
        canvases: [{
          id: 'c1', name, schema: 2, page: { w: 140, h: 100 }, guides: [], updatedAt: 1,
          objects: [
            { type: 'panel', id: 'figure', name: 'Main figure', x: 15, y: 10, w: 70, h: 55,
              fileId, fileKind: 'pdf', nativeW: 100, nativeH: 80, overrides: [] },
            { type: 'panel', id: 'detail', name: 'Detail', x: 90, y: 10, w: 35, h: 27.5,
              fileId, fileKind: 'pdf', nativeW: 100, nativeH: 80, overrides: [] },
            { type: 'text', id: 'label', x: 15, y: 70, w: 55, h: 10,
              text: 'Canvas annotation', sizePt: 12, color: '#224466', bold: false, align: 'left' },
          ],
        }],
        activeCanvasId: 'c1', createdAt: 1, updatedAt: 1,
      },
    })
    expect(saved.ok(), await saved.text()).toBe(true)
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    await page.keyboard.press('ControlOrMeta+k')
    await page.locator('[data-palette-input]').fill('打开排版')
    await page.locator('[data-cmd-id="load-layout"]').click()
    await page.locator('[data-layout-row="LayeredCanvas"]').click()
    await expect(page.locator('[data-canvas-stage] [data-object-id="label"]')).toBeVisible()
    await page.locator('[data-onboarding-anchor="export"]').click()
    const dialog = page.locator('[data-export-group="format"]')
    const pdf = dialog.locator('[data-export-format="pdf"] input')
    if (!(await pdf.isChecked())) await pdf.check()
    for (const hook of ['bookmarks', 'panel-layers', 'annotation-layer', 'text-attachment']) {
      await expect(dialog.locator(`[data-export-pdf-${hook}]`)).toHaveCount(0)
    }
    const started = page.waitForResponse(r =>
      new URL(r.url()).pathname === '/api/export/start' && r.request().method() === 'POST')
    await page.locator('[data-export-start]').click()
    const job = await started
    expect(job.ok(), await job.text()).toBe(true)
    expect(job.request().postDataJSON().pdf_panel_layers).toBe(true)
    expect(job.request().postDataJSON().pdf_panel_bookmarks).toBe(true)
    expect(job.request().postDataJSON().canvas.objects
      .filter((object: { type: string }) => object.type === 'panel')
      .map((object: { bookmark_title?: string }) => object.bookmark_title))
      .toEqual(['Main figure', 'Detail'])
    expect(job.request().postDataJSON().pdf_annotation_layer).toBe(true)
    expect(job.request().postDataJSON().pdf_text_attachment).toBe(true)
    const { export_dir } = await job.json()
    await expect(page.locator('[data-export-result]')).toBeVisible({ timeout: 60_000 })
    const files = readdirSync(export_dir).filter(file => file.endsWith('.pdf'))
    expect(files).toHaveLength(1)
    const published = readFileSync(path.join(export_dir, files[0])).toString('latin1')
    expect(published).toContain('/OCProperties')
    expect(published.match(/\/Type \/OCG\b/g)).toHaveLength(3)
    expect(published).toContain('/Name (1. Main figure)')
    expect(published).toContain('/Name (2. Detail)')
    expect(published).toContain('/Name (Canvas annotations)')
    expect(published).toContain('/EmbeddedFiles')
    expect(published).toContain('/Type /EmbeddedFile')
    expect(published).toContain('(tavotto-canvas-text.json)')
  } finally {
    await instance?.stop()
    rmSync(project, { recursive: true, force: true })
  }
})

test('opens an Origin project from the document menu and reopens its editable panel', {
  tag: '@feature:assets.origin-opju',
}, async ({ app, page }) => {
  test.setTimeout(180_000)
  const project = mkdtempSync(path.join(os.tmpdir(), 'tavotto-origin-open-'))
  let instance: Awaited<ReturnType<typeof app>> | undefined
  try {
    instance = await app({ figures: project })
    await page.goto(instance.baseURL)
    await waitForDocumentReady(page)
    const addCanvas = page.locator('[data-new-canvas-tab]')
    await expect(addCanvas).toHaveCount(1)
    await addCanvas.click()
    const tabs = page.locator('[data-canvas-tab]')
    await expect(tabs).toHaveCount(2)
    const canvases = await tabs.evaluateAll(nodes => nodes.map(node => ({ id: node.getAttribute('data-canvas-tab'), objects: [] })))
    const activeCanvasId = await page.locator('[data-canvas-tab][data-active]').getAttribute('data-canvas-tab')
    const checkpoint = page.waitForResponse(r => {
      if (r.request().method() !== 'POST' || !new URL(r.url()).pathname.startsWith('/api/versions/')) return false
      const body = r.request().postDataJSON()
      return body?.auto === true && Boolean(body.name) && !body.moment && body.doc?.schema === 3
    })
    await page.locator('[data-document-menu]').click()
    const choosing = page.waitForEvent('filechooser')
    await page.getByRole('menuitem', { name: /打开 Origin 图|Open Origin graph/ }).click()
    const chooser = await choosing
    const imported = page.waitForResponse(r =>
      new URL(r.url()).pathname === '/api/assets/import' && r.request().method() === 'POST', { timeout: 90_000 })
    const rendering = page.waitForRequest(r =>
      new URL(r.url()).pathname === '/api/engine/render' && r.method() === 'POST' &&
      r.postDataJSON()?.id === 'iris.svg', { timeout: 90_000 })
    await chooser.setFiles(path.join(import.meta.dirname, '..', '..', 'tests', 'fixtures', 'origin', 'iris.opju'))
    const reply = await imported
    expect(reply.status()).toBe(201)
    expect(existsSync(path.join(project, 'iris.svg'))).toBe(true)
    const before = await checkpoint
    expect(before.ok()).toBe(true)
    const versionId = (await before.json()).version?.id
    expect(versionId).toMatch(/\S/)
    const backup = new URL(before.url())
    backup.pathname += `/${encodeURIComponent(versionId)}`
    const model = (await rendering).postDataJSON().chart.model
    expect(model.series.filter((s: { kind: string }) => s.kind === 'band')).toHaveLength(1)
    expect(model.texts[0].text).toBe('r = 0.87')
    const drawn = page.locator('[data-canvas-stage] [data-object-id] [data-display="exact"]')
    await expect(drawn).toBeVisible({ timeout: 60_000 })
    const object = page.locator('[data-canvas-stage] [data-object-id]:visible')
    await expect(object).toHaveCount(1)
    await object.dblclick()
    await page.getByRole('treeitem', { name: /^图例（图例）/ }).click()
    await page.locator('[data-legend-entry-menu="axes_0.legend.texts_0"]').click()
    await page.locator('[data-legend-source="axes_0.lines_0"]').click()
    await expect(page.locator('[data-gid="axes_0.lines_0"][data-prop="marker"]')).toBeVisible()
    const note = page.getByRole('treeitem').filter({ hasText: 'r = 0.87' })
    await note.click({ timeout: 30_000 })
    const input = page.locator('[data-gid="fig.texts_0"][data-prop="text"] [data-rich-text="field"]')
    await input.fill('Pearson correlation for 150 observations: r = 0.87')
    await input.press('Enter')
    await expect.poll(async () => (await object.textContent())?.includes('Pearson correlation for 150 observations: r = 0.87'), { timeout: 60_000 }).toBe(true)
    await page.keyboard.press('Escape')
    await flushProjectLayout(page)
    await page.reload()
    await waitForDocumentReady(page)
    await expect(drawn).toBeVisible({ timeout: 60_000 })
    // Read the durable version after saving and reloading the upgraded project.
    const saved = await page.request.get(backup.toString())
    expect(saved.ok()).toBe(true)
    expect((await saved.json()).doc).toMatchObject({ schema: 3, canvases, activeCanvasId })
    await page.locator('[data-document-menu]').click()
    const save = page.locator('[data-save-origin-copy]')
    await expect(save).toBeEnabled({ timeout: 90_000 })
    const saving = page.waitForResponse(r => r.url().includes('/api/assets/origin-copy') && r.request().method() === 'POST', { timeout: 90_000 })
    await save.click()
    expect((await saving).status()).toBe(201)
    const stored = readFileSync(path.join(project, 'tavottofile', 'export', 'iris-edited.opju'))
    expect(stored.subarray(0, 6).toString()).toBe('CPYUA ')
    expect(stored.includes(Buffer.from('Pearson correlation for 150 observations: r = 0.87'))).toBe(true)
  } finally {
    await instance?.stop()
    rmSync(project, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  }
})
