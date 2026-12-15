import { writeFileSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { expect, test, waitForDocumentReady } from './fixtures'
import { showExportResult } from './exportResult'

const source = '<svg xmlns="http://www.w3.org/2000/svg" width="100pt" height="100pt" viewBox="0 0 100 100"><rect width="100" height="100" fill="white"/><g id="old_axis"><path d="M10 10L10 90L90 90" fill="none" stroke="black"/></g><path id="curve" d="M10 90L90 10" fill="none" stroke="blue"/></svg>'

for (const scope of ['original', 'canvas'] as const) {
  test(`统一导出：真实图表绑定与 /2 来源经界面导出 ${scope}`, async ({ app, page }) => {
    const a = await app()
    writeFileSync(path.join(a.figures, 'chart.svg'), source)
    const inspection = await fetch(`${a.baseURL}/api/svg/chart/inspect?id=chart.svg`)
    expect(inspection.ok, await inspection.clone().text()).toBe(true)
    const inspected = await inspection.json()
    const axis = { p1_user: 0, p1_value: 0, p2_user: 1, p2_value: 1, scale: 'linear' }
    const bound = await fetch(`${a.baseURL}/api/svg/chart/bind`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file: 'chart.svg', scene_digest: inspected.scene_digest,
        axes_id: 'ax1', rect: [10, 10, 80, 80], x: axis, y: axis, axes_nodes: ['old_axis'],
        series: [{ node: 'curve', x_col: 'x', y_col: 'y', kind: 'line', style: { color: '#0000ff', linewidth: 3 } }],
        dataset_text: 'x,y\n0,0.25\n1,0.25\n', completeness: 'self-contained' }),
    })
    expect(bound.ok, await bound.clone().text()).toBe(true)
    const body = await bound.json()
    const chart = { model: body.model, binding: body.binding }
    const panel = { id: 'p1', type: 'panel', fileId: 'chart.svg', fileKind: 'svg', chart,
      chartFrame: { version: 1, renderProfile: 'native-manifest/2', originPt: [0, 0] },
      x: 10, y: 10, w: 60, h: 60, nativeW: 100 * 25.4 / 72, nativeH: 100 * 25.4 / 72,
      overrides: [{ gid: 'axes_0.lines_0', prop: 'color', value: '#ff0000' }] }
    const doc = { schema: 4, project: { id: 'export', name: 'Unified' },
      canvases: [{ id: 'c1', name: 'Canvas', page: { w: 120, h: 100 },
        objects: scope === 'canvas' ? [panel, { ...panel, id: 'p2', x: 75, w: 35, h: 35 }] : [panel], guides: [] }], activeCanvasId: 'c1' }
    const saved = await fetch(`${a.baseURL}/api/layouts/Unified?target=project`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(doc),
    })
    expect(saved.ok, await saved.clone().text()).toBe(true)
    const receipt = await saved.json()
    expect(receipt.chart_sources).toHaveLength(scope === 'canvas' ? 2 : 1)
    await page.goto(a.baseURL)
    await waitForDocumentReady(page)
    await page.locator('[data-document-menu]').click()
    await page.getByRole('menuitem', { name: /^打开(文档|排版)/ }).click()
    await page.getByRole('dialog').locator('[data-layout-row="Unified"]').click()
    await expect(page.getByRole('dialog')).toBeHidden()
    const object = page.locator('[data-canvas-stage] [data-object-id="p1"]')
    await expect(object).toBeVisible()
    await object.click()
    if (scope === 'original') await object.dblclick()
    await page.keyboard.press('ControlOrMeta+e')
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    for (const format of ['PDF', 'SVG', 'PNG', 'TIFF']) {
      const box = dialog.getByRole('checkbox', { name: format, exact: true })
      if (!await box.isChecked()) await box.check()
    }
    if (scope === 'original') {
      const eps = dialog.getByRole('checkbox', { name: 'EPS', exact: true })
      await expect(eps).toBeEnabled()
      await eps.check()
      await expect(eps).toBeChecked()
    }
    const started = page.waitForResponse(r => new URL(r.url()).pathname === '/api/export/start' && r.request().method() === 'POST')
    await dialog.locator('[data-export-start]').click()
    const response = await started
    const request = response.request().postDataJSON()
    expect(request.scope).toBe(scope)
    const sent = scope === 'original' ? request.original : request.canvas.objects.find((o: { type: string }) => o.type === 'panel')
    expect(sent.chart).toEqual(chart)
    expect(sent.chart_source).toEqual(receipt.chart_sources[0].chart_source)
    expect(sent.chart_render_profile).toBe('native-manifest/2')
    expect(sent.overrides).toEqual(panel.overrides)
    const job = await response.json()
    await showExportResult(page, 120_000)
    const state = await (await fetch(`${a.baseURL}/api/export/state?job_id=${encodeURIComponent(job.job_id)}`)).json()
    expect(state.status).toBe('done')
    expect(state.outputs.filter((o: { status: string; format: string }) => o.status === 'done' && o.format !== 'report')).toHaveLength(scope === 'original' ? 5 : 4)
    const pdf = state.outputs.find((o: { format: string }) => o.format === 'pdf')
    expect(readFileSync(path.join(job.export_dir, pdf.name)).subarray(0, 5).toString()).toBe('%PDF-')
    const svg = state.outputs.find((o: { format: string }) => o.format === 'svg')
    expect(readFileSync(path.join(job.export_dir, svg.name), 'utf8')).toContain('#ff0000')
  })
}
