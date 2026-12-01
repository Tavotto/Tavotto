/**
 * N5 第 6 步：/2 计算图表的完整用户生命周期（拆成两条串行用例，缩短单测暴露面：
 * 本机存在 Playwright Node test-worker 原生退出 0xC0000409 的已知机器问题，
 * 长链用例更容易撞上；断言与链路一步不少）。
 *
 * 种子：100pt 方幅源 + 真实 bind API，再经统一排版接口写一份带 `chartFrame`
 * （/2、诞生外框 = 源 viewport）的排版——/2 的入口是持久化的坐标合同。
 * 之后全部走真实界面：打开排版 → 成功的 /2 渲染在文档事务里自动采用 F
 * （native 保比例、originPt 跟上）→ 进图内编辑改轴标签 → 撤销/重做 → 存进项目；
 * 第二条用例停实例、同 data/config 冷开 → 重开排版 → 帧与轴标签都在 → 导出 PDF
 * （页面 = F）。
 */
import { expect, test } from './fixtures'
import { startApp, type RunningApp } from './fixtures'
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const PT_MM = 25.4 / 72
const LAYOUT = 'F2Layout'
const NEW_LABEL = 'T11 计算外框'

/** 100pt 方幅的源（与 tests/test_chart_native_api.py 同一份）：轴标签会越出源框，
 *  F ≠ S 是 N5 要处理的真实情形。 */
const SOURCE = Buffer.from(
  '<svg xmlns="http://www.w3.org/2000/svg" width="100pt" height="100pt" ' +
  'viewBox="0 0 100 100"><rect width="100" height="100" fill="white"/>' +
  '<g id="old_axis"><path d="M10 10L10 90L90 90" fill="none" stroke="black"/></g>' +
  '<path id="curve" d="M10 90L90 10" fill="none" stroke="#888888"/>' +
  '<text id="keep" x="3" y="7" font-size="5" ' +
  'font-family="Liberation Sans">Source keep</text></svg>',
  'utf-8',
)

/** 绑定请求（与 tests/test_chart_native_api.py 的 _bind 同一组事实） */
const BIND = {
  file: 'chart.svg',
  axes_id: 'ax1',
  rect: [10, 10, 80, 80],
  x: { p1_user: 0.0, p1_value: 0.0, p2_user: 1.0, p2_value: 1.0, scale: 'linear' },
  y: { p1_user: 0.0, p1_value: 0.0, p2_user: 1.0, p2_value: 1.0, scale: 'linear' },
  axes_nodes: ['old_axis'],
  series: [{ node: 'curve', x_col: 'x', y_col: 'y', kind: 'line', style: { color: '#0000ff', linewidth: 3.0 } }],
  dataset_text: 'x,y\n0,0.25\n1,0.25\n',
  completeness: 'self-contained',
}

const layoutDoc = (chart: unknown) => ({
  // 计算图表项目使用 schema 4，经统一文档接口保存。
  schema: 4,
  project: { id: 'proj-f2', name: 'F2' },
  canvases: [
    {
      id: 'c1',
      name: 'Canvas',
      schema: 4,
      page: { w: 210, h: 297 },
      objects: [
        {
          id: 'p1',
          type: 'panel',
          x: 20,
          y: 20,
          w: 80,
          h: 66,
          fileId: 'chart.svg',
          fileKind: 'svg',
          // 源 viewport 100×100pt；诞生形状的外框与它重合
          nativeW: 100 * PT_MM,
          nativeH: 100 * PT_MM,
          overrides: [],
          chart,
          chartFrame: { version: 1, renderProfile: 'native-manifest/2', originPt: [0, 0] },
        },
      ],
      guides: [],
      updatedAt: 1,
    },
  ],
  activeCanvasId: 'c1',
  createdAt: 1,
  updatedAt: 1,
})

async function openLayout(page: import('@playwright/test').Page) {
  await page.locator('[data-document-menu]').click()
  await page.getByRole('menuitem', { name: /^打开(文档|排版)/ }).click()
  const dialog = page.getByRole('dialog')
  await dialog.locator(`[data-layout-row="${LAYOUT}"]`).click()
  await expect(dialog).toBeHidden()
  await expect(page.locator('[data-canvas-stage] [data-object-id]')).toHaveCount(1, { timeout: 30_000 })
}

test.describe.serial('计算图表 /2 生命周期', () => {
  const root = realpathSync.native(mkdtempSync(path.join(os.tmpdir(), 'tavotto-f2-')))
  const keepRoot = realpathSync.native(mkdtempSync(path.join(os.tmpdir(), 'tavotto-f2-keep-')))
  const project = path.join(root, 'F2')
  let layoutFile: string
  let a: RunningApp | undefined
  let second: RunningApp | undefined
  let port = 0
  let frame: number[]
  let nativeLabel: string

  test.beforeAll(() => {
    mkdirSync(project, { recursive: true })
    writeFileSync(path.join(project, 'chart.svg'), SOURCE)
  })
  test.afterAll(async () => {
    await second?.stop().catch(() => undefined)
    await a?.stop().catch(() => undefined)
    for (const d of [root, keepRoot]) {
      try {
        rmSync(d, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
      } catch {
        /* 清理失败不盖住主失败 */
      }
    }
  })

  test('绑定 → 打开 → 自动采用 F → 编辑 → undo/redo → 存进项目', { tag: '@feature:figure.computational-svg' }, async ({ app, page }) => {
    test.setTimeout(600_000)
    page.setDefaultTimeout(30_000)
    a = await app({ figures: project })
    await page.goto(a.baseURL)
    // ---- 真实绑定 + 产品排版保存：写入 /2 的持久合同
    const inspected = await page.request.get(`${a.baseURL}/api/svg/chart/inspect`, {
      params: { id: BIND.file },
    })
    expect(inspected.ok(), await inspected.text()).toBe(true)
    const { scene_digest } = await inspected.json()
    const bound = await page.request.post(`${a.baseURL}/api/svg/chart/bind`, {
      data: { ...BIND, scene_digest },
    })
    expect(bound.ok(), await bound.text()).toBe(true)
    const chart = await bound.json()
    // 轴标签让墨迹越出源 viewport：F ≠ S（与 complete_frame_http 同一组标签事实）
    chart.model.axes[0].xlabel = 'Sample time (seconds)'
    chart.model.axes[0].ylabel = 'Response (a.u.)'
    const rendered = await page.request.post(`${a.baseURL}/api/engine/render`, {
      data: { id: 'chart.svg', chart, patches: [], render_profile: 'native-manifest/2', inline_svg: true },
    })
    expect(rendered.ok(), await rendered.text()).toBe(true)
    frame = (await rendered.json()).manifest.render_frame.rect_pt
    expect(frame[0]).toBeLessThan(0)
    expect(frame[2]).toBeGreaterThan(100)
    nativeLabel = `原始 ${(frame[2] * PT_MM).toFixed(1)} × ${(frame[3] * PT_MM).toFixed(1)}`
    const saved = await page.request.post(`${a.baseURL}/api/layouts/${LAYOUT}?target=project`, {
      data: layoutDoc(chart),
    })
    expect(saved.ok(), await saved.text()).toBe(true)
    layoutFile = path.join(project, 'tavottofile', `${LAYOUT}.tavotto`, 'layout.json')
    const onDisk = JSON.parse(readFileSync(layoutFile, 'utf-8')) as {
      canvases: { objects: { chartFrame?: { renderProfile?: string } }[] }[]
    }
    expect(onDisk.canvases[0].objects[0].chartFrame?.renderProfile).toBe('native-manifest/2')

    // ---- 打开排版：成功的 /2 渲染在文档事务里自动采用 F
    const bodies: string[] = []
    page.on('request', (req) => {
      if (req.url().includes('/api/engine/render')) bodies.push(req.postData() ?? '')
    })
    await openLayout(page)
    await expect
      .poll(() => {
        for (const b of bodies) {
          try {
            if ((JSON.parse(b) as { render_profile?: string }).render_profile === 'native-manifest/2') return true
          } catch { /* ignore */ }
        }
        return false
      }, { timeout: 120_000, message: '/2 渲染请求必须带 render_profile' })
      .toBe(true)
    await page.locator('[data-canvas-stage] [data-object-id="p1"]').click()
    const inspector = page.locator('[data-inspector-panel]')
    // 采用后的原生尺寸必须等于本次权威渲染的 F。
    await expect
      .poll(async () => inspector.getByText(nativeLabel, { exact: true }).count(), { timeout: 120_000 })
      .toBeGreaterThan(0)

    // ---- 进图内编辑改轴标签（真实权威渲染），撤销/重做
    await page.locator('[data-canvas-stage] [data-object-id="p1"]').dblclick()
    await expect(page.locator('[data-element-svg="p1"] > svg')).toBeVisible({ timeout: 180_000 })
    const elementsRail = page.locator('[data-rail="elements"]')
    if (await elementsRail.getAttribute('aria-expanded') !== 'true') await elementsRail.click()
    await page.locator('[data-tree="elements"] [data-el="axes_0.xlabel"]').click()
    const labelField = inspector.locator('[data-prop="text"] [data-rich-text]')
    await expect(labelField).toBeVisible({ timeout: 30_000 })
    await labelField.fill(NEW_LABEL)
    await labelField.press('Enter')
    await expect(labelField).toHaveText(NEW_LABEL)
    await page.keyboard.press('ControlOrMeta+z')
    await expect(labelField).not.toHaveText(NEW_LABEL)
    await page.keyboard.press('ControlOrMeta+Shift+z')
    await expect(labelField).toHaveText(NEW_LABEL)

    // 自动保存必须把真实编辑与采用后的坐标合同写入默认目录正文。
    await labelField.press('Tab')
    await expect.poll(() => {
      const doc = JSON.parse(readFileSync(layoutFile, 'utf-8'))
      return doc.canvases[0].objects[0].overrides.some(
        (p: { gid: string; prop: string; value: unknown }) => p.gid === 'axes_0.xlabel' && p.prop === 'text' && p.value === NEW_LABEL,
      )
    }, { timeout: 30_000 }).toBe(true)
    const panel = JSON.parse(readFileSync(layoutFile, 'utf-8')).canvases[0].objects[0]
    const editedRender = await page.request.post(`${a.baseURL}/api/engine/render`, {
      data: { id: 'chart.svg', chart: panel.chart, patches: panel.overrides, render_profile: 'native-manifest/2' },
    })
    expect(editedRender.ok(), await editedRender.text()).toBe(true)
    const editedFrame = (await editedRender.json()).manifest.render_frame.rect_pt
    expect(panel.chartFrame.originPt).toEqual(editedFrame.slice(0, 2))
    expect(panel.nativeW).toBeCloseTo(editedFrame[2] * PT_MM, 5)
    expect(panel.nativeH).toBeCloseTo(editedFrame[3] * PT_MM, 5)
    expect(panel.chartFrame.originPt[0]).toBeLessThan(0)
    expect(panel.nativeW).toBeGreaterThan(100 * PT_MM)
    nativeLabel = `原始 ${panel.nativeW.toFixed(1)} × ${panel.nativeH.toFixed(1)}`

    // ---- 停实例，保存 data/config 供冷开
    port = a.port
    const keptData = path.join(keepRoot, 'data')
    const keptConfig = path.join(keepRoot, 'config')
    cpSync(a.dataDir, keptData, { recursive: true })
    cpSync(path.join(path.dirname(a.dataDir), 'config'), keptConfig, { recursive: true })
    await a.stop()
    a = undefined
  })

  test('同 data/config 冷开 → 重开排版 → 帧与轴标签都在 → 导出 PDF（页面 = F）', { tag: '@feature:figure.computational-svg' }, async ({ page }) => {
    test.setTimeout(600_000)
    page.setDefaultTimeout(30_000)
    second = await startApp({
      figures: project,
      port,
      env: { TAVOTTO_DATA_DIR: path.join(keepRoot, 'data'), TAVOTTO_CONFIG_DIR: path.join(keepRoot, 'config') },
    })
    await page.goto(second.baseURL)
    await openLayout(page)
    await page.locator('[data-canvas-stage] [data-object-id="p1"]').click()
    const inspector = page.locator('[data-inspector-panel]')
    // 冷开重放：chartFrame（F 尺寸）与轴标签修改都在
    await expect
      .poll(async () => inspector.getByText(nativeLabel, { exact: true }).count(), { timeout: 120_000 })
      .toBeGreaterThan(0)
    await page.locator('[data-canvas-stage] [data-object-id="p1"]').dblclick()
    await expect(page.locator('[data-element-svg="p1"] > svg')).toBeVisible({ timeout: 180_000 })
    const elementsRail = page.locator('[data-rail="elements"]')
    if (await elementsRail.getAttribute('aria-expanded') !== 'true') await elementsRail.click()
    await page.locator('[data-tree="elements"] [data-el="axes_0.xlabel"]').click()
    await expect(inspector.locator('[data-prop="text"] [data-rich-text]')).toHaveText(NEW_LABEL, { timeout: 30_000 })

    // ---- 导出 PDF：真实落盘，页面 = F（宽 > 100.5pt）
    await page.keyboard.press('Escape')
    await page.keyboard.press('ControlOrMeta+e')
    const exportDialog = page.getByRole('dialog')
    await expect(exportDialog).toBeVisible()
    for (const fmt of ['PNG', 'TIFF', 'EPS']) {
      const box = exportDialog.getByRole('checkbox', { name: fmt, exact: true })
      if ((await box.count()) && (await box.isChecked())) await box.uncheck()
    }
    const pdfBox = exportDialog.getByRole('checkbox', { name: 'PDF', exact: true })
    if (!(await pdfBox.isChecked())) await pdfBox.check()
    const started = page.waitForResponse(
      (r) => new URL(r.url()).pathname === '/api/export/start' && r.request().method() === 'POST',
    )
    await exportDialog.locator('[data-export-start]').click()
    const job = (await (await started).json()) as { export_dir?: string; job_id: string }
    expect(job.export_dir, 'start 回包里应当有导出目录').toBeTruthy()
    await expect(exportDialog.locator('[data-export-result]')).toBeVisible({ timeout: 240_000 })
    const state = await page.request.get(`${second.baseURL}/api/export/state`, { params: { job_id: job.job_id } })
    expect(state.ok(), await state.text()).toBe(true)
    const completed = await state.json()
    expect(completed.status).toBe('done')
    const pdfOutputs = completed.outputs.filter((o: { format: string }) => o.format === 'pdf')
    expect(pdfOutputs).toHaveLength(1)
    const outputPath = path.join(job.export_dir!, pdfOutputs[0].name)
    const exported = readFileSync(outputPath)
    expect(exported.subarray(0, 5).toString('latin1')).toBe('%PDF-')
    const media = exported.toString('latin1').match(/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]/)
    expect(media, 'PDF 应当带 MediaBox').not.toBeNull()
    expect(Number(media![1])).toBeGreaterThan(100.5)
    expect(existsSync(outputPath)).toBe(true)
  })
})
