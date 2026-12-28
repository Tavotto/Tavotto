import type { APIRequestContext, Locator, Page, Request, Response } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdirSync, readFileSync, realpathSync, renameSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { expect, figurePython as workerPython, openElementsTab, test, type AppOptions, type RunningApp } from './fixtures'

/** Real saved PNGs, real UI admission, and real disk identity. No injected stores or mocked routes. */
const FILE = 'same.png'
const POLICY = 'selected-figsize-v1'
const FRAME = { gid: 'figure', prop: 'frame', value: 'figsize' }
const TITLE = 'axes_0.title'
const VIEWPORT = { width: 1600, height: 1100 }
const SOURCE_CHANGED = 'The source file changed. Your edits are preserved.'

test.use({ viewport: VIEWPORT, locale: 'en-US' })

type Patch = { gid: string; prop: string; value: unknown; identity?: string }
type Guard = { version: 1; requiredFrame: 'figsize'; sourceId: string; bytesSha256: string; sizeBytes: number }
type Panel = {
  id: string; type: 'panel'; fileId: string; fileKind: 'raster'; script: string; cost: string
  x: number; y: number; w: number; h: number; nativeW: number; nativeH: number
  pxW: number; pxH: number; crop?: { x: number; y: number; w: number; h: number }
  figureFrame: 1; overrides: Patch[]; artifactValidation?: Guard
}
type Saved = { canvases: { id: string; objects: Panel[] }[] }
type PanelInfo = {
  id: string; kind: string; script: string; cost: string
  native_w_mm: number; native_h_mm: number; px_w: number; px_h: number
}
type RenderRequest = {
  id: string; patches: Patch[]; source_policy?: string
  expected_source?: { bytes_sha256: string; size_bytes: number }; with_manifest?: boolean
}
type Manifest = {
  size_mm: [number, number]
  elements: { gid: string; editable: { prop: string; value: unknown }[] }[]
}
type RenderBody = {
  manifest?: Manifest; png?: string; svg?: string
  artifact_source?: { render_policy: string; origin: string; kind: string; bytes_sha256: string; size_bytes: number }
  code?: string; params?: { reason?: string }
}
type RenderRecord = { endpoint: string; request: RenderRequest; body: RenderBody; status: number }

const sha256 = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex')

function sourceProject(root: string, tightLayout: boolean, legend = false, editAfterSave = false) {
  const figures = path.join(root, 'figures')
  const staging = path.join(root, 'staging')
  mkdirSync(figures, { recursive: true })
  mkdirSync(staging)
  const tmp = path.join(root, 'tmp')
  const cache = path.join(root, 'cache')
  mkdirSync(tmp)
  mkdirSync(cache)
  const script = [
    'import matplotlib',
    'matplotlib.use("Agg")',
    'import matplotlib.pyplot as plt',
    '',
    'def main():',
    '    fig, ax = plt.subplots(figsize=(4, 3))',
    legend ? '    ax.plot([0, 1, 2, 3], [0.2, 0.8, 0.4, 0.9], label="Response")' : '    ax.plot([0, 1, 2, 3], [0.2, 0.8, 0.4, 0.9])',
    legend ? '    ax.legend()' : '',
    '    ax.set_title("Guarded source", fontsize=12)',
    '    ax.set_xlabel("Time")',
    '    ax.set_ylabel("Response")',
    tightLayout ? '    fig.tight_layout()' : '    fig.subplots_adjust(left=0.18, bottom=0.20, right=0.92, top=0.82)',
    '    fig.savefig("same.pdf", bbox_inches="tight", pad_inches=0.02)',
    `    fig.savefig("same.png", bbox_inches=None, dpi=${tightLayout ? 100 : 72}, transparent=${tightLayout ? 'False' : 'True'})`,
    // 保存之后脚本又改了 Figure：原件与 Tavotto 重画之间有可见差异（ADR 0139 §八）
    editAfterSave ? '    ax.set_title("Edited after save", fontsize=12)' : '',
    '    plt.close(fig)',
    '',
  ].join('\n')
  writeFileSync(path.join(figures, 'figure.py'), script)
  // Match the project's canonical serializer so the byte check measures content changes.
  writeFileSync(path.join(figures, 'tavotto_registry.json'), JSON.stringify({
    scripts: { 'figure.py': { entry: 'main', cost: 'light', stems: ['same'] } },
  }, null, 1))
  // The bundled Windows interpreter isolates sys.path from cwd. Run the fixture by
  // its actual path so both originals still use the same interpreter as the worker.
  execFileSync(workerPython(), ['-c', 'import runpy, sys; runpy.run_path(sys.argv[1])["main"]()', path.join(figures, 'figure.py')], {
    cwd: figures, timeout: 120_000,
    env: {
      ...process.env, MPLCONFIGDIR: path.join(root, 'mplconfig'), XDG_CACHE_HOME: cache,
      TMPDIR: tmp, TMP: tmp, TEMP: tmp, OPENBLAS_NUM_THREADS: '1', OMP_NUM_THREADS: '1',
    },
  })
  const png = readFileSync(path.join(figures, FILE))
  const pdf = readFileSync(path.join(figures, 'same.pdf'))
  const registry = readFileSync(path.join(figures, 'tavotto_registry.json'))
  renameSync(path.join(figures, 'same.pdf'), path.join(staging, 'same.pdf'))
  return {
    figures, png, pdf,
    guard: { version: 1, requiredFrame: 'figsize', sourceId: FILE, bytesSha256: sha256(png), sizeBytes: png.length } as Guard,
    revealPdf() { renameSync(path.join(staging, 'same.pdf'), path.join(figures, 'same.pdf')) },
    expectUnchanged(expectedPng = png, { registry: checkRegistry = true } = {}) {
      expect(readFileSync(path.join(figures, FILE))).toEqual(expectedPng)
      expect(readFileSync(path.join(figures, 'same.pdf'))).toEqual(pdf)
      expect(readFileSync(path.join(figures, 'figure.py'), 'utf8')).toBe(script)
      // 显式「重建为可编辑图」会真的运行脚本，运行会把新图登记进注册表——那是预期内的写入
      if (checkRegistry) expect(readFileSync(path.join(figures, 'tavotto_registry.json'))).toEqual(registry)
    },
  }
}

async function only(locator: Locator) {
  await expect(locator).toHaveCount(1)
  return locator
}
const object = (page: Page, id: string) => page.locator(`[data-object-id="${id}"]`)
const currentImage = (page: Page, id: string) => object(page, id).locator('[data-display] img:not([aria-hidden="true"])')
const endpoint = (r: Response, pathname: string, method = 'POST') =>
  new URL(r.url()).pathname === pathname && r.request().method() === method

function watchRenders(page: Page) {
  const requests: { endpoint: string; request: RenderRequest }[] = []
  const records: RenderRecord[] = []
  const paths = ['/api/engine/render', '/api/engine/preview_png']
  page.on('request', r => {
    const pathname = new URL(r.url()).pathname
    if (r.method() === 'POST' && paths.includes(pathname)) requests.push({ endpoint: pathname, request: r.postDataJSON() })
  })
  page.on('response', async r => {
    const pathname = new URL(r.url()).pathname
    if (r.request().method() !== 'POST' || !paths.includes(pathname)) return
    try {
      records.push({ endpoint: pathname, request: r.request().postDataJSON(), body: await r.json(), status: r.status() })
    } catch { /* Aborted preview requests have no response body; positive witnesses below remain required. */ }
  })
  return { requests, records }
}

function watchReopenAdmission(page: Page, guard: Guard) {
  // Keep only structural facts. This observer must never print user/server strings.
  const requests = new Map<Request, {
    sequence: number; sameSource: boolean; policyMatches: boolean
    patchCount: number | null; expectedSourcePresent: boolean; expectedSourceMatches: boolean
  }>()
  let sequence = 0
  let beforeClick: number | null = null
  page.on('request', request => {
    if (request.method() !== 'POST' || new URL(request.url()).pathname !== '/api/engine/render') return
    let body: RenderRequest | null = null
    try { body = request.postDataJSON() as RenderRequest } catch { /* No payload is logged. */ }
    requests.set(request, {
      sequence: ++sequence,
      sameSource: body?.id === FILE,
      policyMatches: body?.source_policy === POLICY,
      patchCount: Array.isArray(body?.patches) ? body.patches.length : null,
      expectedSourcePresent: body?.expected_source != null,
      expectedSourceMatches: body?.expected_source?.bytes_sha256 === guard.bytesSha256 &&
        body?.expected_source?.size_bytes === guard.sizeBytes,
    })
  })
  return {
    beforeClick: () => { beforeClick = sequence },
    async reportFailure(response: Response) {
      if (response.ok()) return
      const body = await response.json().catch(() => null) as RenderBody | null
      const observed = requests.get(response.request())
      // Exact closed sets, not a regexp or a raw fallback. Unknown text stays private.
      const code = ['queue_superseded', 'session_dead', 'artifact_source_unavailable',
        'protocol_mismatch', 'worker_timeout', 'workerd_dead', 'missing_dependency',
        'script_error', 'internal_error'].find(value => value === body?.code) ?? 'unknown'
      const reason = ['source_changed', 'source_unreadable', 'source_mismatch',
        'capture_incomplete', 'unsupported_render_state', 'background_visibility_required',
        'validation_budget_exceeded'].find(value => value === body?.params?.reason) ?? 'unknown'
      // stdout survives a successful retry even when failure-only artifacts are skipped.
      console.log('[guarded-png-reopen] ' + JSON.stringify({
        status: response.status(), code, reason,
        requestSequence: observed?.sequence ?? null,
        lastSequenceBeforeClick: beforeClick,
        requestObserved: observed !== undefined,
        sentBeforeClick: observed && beforeClick !== null ? observed.sequence <= beforeClick : null,
        sameSource: observed?.sameSource ?? null,
        policyMatches: observed?.policyMatches ?? null,
        patchCount: observed?.patchCount ?? null,
        expectedSourcePresent: observed?.expectedSourcePresent ?? null,
        expectedSourceMatches: observed?.expectedSourceMatches ?? null,
      }))
    },
  }
}

async function seed(request: APIRequestContext, baseURL: string, ids: string[], docId: string, opts: { uncropped?: boolean } = {}) {
  const projects = await request.get(`${baseURL}/api/projects`)
  expect(projects.ok()).toBe(true)
  const { default: pj } = await projects.json() as { default: string }
  expect(pj).toBeTruthy()
  const query = `?pj=${encodeURIComponent(pj)}`
  const panelsResponse = await request.get(`${baseURL}/api/panels${query}`)
  expect(panelsResponse.ok()).toBe(true)
  const { panels } = await panelsResponse.json() as { panels: PanelInfo[] }
  expect(panels.map(p => p.id)).toEqual([FILE])
  const info = panels[0]
  expect(info).toMatchObject({ kind: 'raster', script: 'figure.py', cost: 'light' })
  expect(info.px_w).toBeGreaterThan(0)
  expect(info.px_h).toBeGreaterThan(0)
  const objects: Panel[] = ids.map((id, index) => ({
    id, type: 'panel', fileId: FILE, fileKind: 'raster', script: info.script, cost: info.cost,
    nativeW: info.native_w_mm, nativeH: info.native_h_mm, pxW: info.px_w, pxH: info.px_h,
    x: 15 + 105 * index, y: 20,
    ...(opts.uncropped
      ? { w: info.native_w_mm * 0.84, h: info.native_h_mm * 0.84 }
      : { w: 84, h: 63, crop: { x: 0.025, y: 0.015, w: 0.95, h: 0.95 } }),
    figureFrame: 1, overrides: [],
  }))
  const doc = {
    schema: 3, project: { id: docId, name: 'Guarded PNG acceptance' },
    canvases: [{ id: 'c1', name: 'Guarded PNG', page: { w: 225, h: 110 }, objects, guides: [] }],
    activeCanvasId: 'c1', createdAt: 1756800000000, updatedAt: 1756800000000,
  }
  expect((await request.put(`${baseURL}/api/autosave/${docId}${query}`, { data: doc })).ok()).toBe(true)
  expect((await request.put(`${baseURL}/api/layout-session/last${query}`, {
    data: { doc_id: docId, name: 'Guarded PNG acceptance' },
  })).ok()).toBe(true)
  expect((await request.put(`${baseURL}/api/preferences/export-defaults`, {
    data: { formats: ['png'], dpi: '100', withProof: false, strictInspection: false },
  })).ok()).toBe(true)
  const saved = async () => {
    const r = await request.get(`${baseURL}/api/autosave/${docId}${query}`)
    expect(r.ok()).toBe(true)
    const doc = await r.json() as Saved
    expect(doc.canvases).toHaveLength(1)
    expect(doc.canvases[0].objects).toHaveLength(ids.length)
    return doc.canvases[0].objects
  }
  const savedPanel = async (id: string) => {
    const matches = (await saved()).filter(p => p.id === id)
    expect(matches).toHaveLength(1)
    return matches[0]
  }
  return { pj, query, objects, saved, savedPanel }
}

type Seed = Awaited<ReturnType<typeof seed>>
function placement(p: Panel) {
  const { id, fileId, fileKind, script, cost, x, y, w, h, crop, pxW, pxH, figureFrame } = p
  return { id, fileId, fileKind, script, cost, x, y, w, h, crop, pxW, pxH, figureFrame }
}
function expectedSource(guard: Guard) {
  return { source_policy: POLICY, expected_source: { bytes_sha256: guard.bytesSha256, size_bytes: guard.sizeBytes } }
}
async function settled(page: Page) {
  await expect(page.locator('[data-view-tweening]')).toHaveCount(0)
  // Sidebar CSS transitions are separate from the world-transform tween.
  await page.waitForTimeout(400)
  await expect(page.locator('[data-view-tweening]')).toHaveCount(0)
}
async function paintedOriginal(page: Page, id: string, bytes: Buffer) {
  const img = await only(currentImage(page, id))
  await expect(img).toBeVisible()
  await expect.poll(() => img.evaluate(n => (n as HTMLImageElement).complete && (n as HTMLImageElement).naturalWidth > 0)).toBe(true)
  const src = await img.getAttribute('src')
  expect(src).toBeTruthy()
  const url = new URL(src!, page.url())
  expect(url.pathname).toBe('/api/file')
  expect(url.searchParams.get('id')).toBe(FILE)
  const response = await page.request.get(url.href)
  expect(response.ok()).toBe(true)
  expect(await response.body()).toEqual(bytes)
}
async function revealCompanion(page: Page, source: ReturnType<typeof sourceProject>) {
  source.revealPdf()
  const refreshed = page.waitForResponse(r => endpoint(r, '/api/panels', 'GET') && r.ok())
  await (await only(page.locator('[data-asset-refresh]'))).click()
  const { panels } = await (await refreshed).json() as { panels: PanelInfo[] }
  expect(panels.map(p => p.id)).toContain('same.pdf')
  expect(panels.map(p => p.id)).not.toContain(FILE)
  await expect(page.locator('[data-card="same.pdf"]')).toHaveCount(1)
  await expect(page.locator('[data-card="same.png"]')).toHaveCount(0)
}
async function enter(page: Page, id: string, guard?: Guard, beforeClick?: () => void) {
  await (await only(object(page, id))).click({ button: 'right' })
  const menu = await only(page.locator('[data-quick-menu="panel"]'))
  await expect(menu).toBeVisible()
  const admitted = page.waitForResponse(r => endpoint(r, '/api/engine/render') &&
    r.request().postDataJSON().id === FILE && r.request().postDataJSON().patches.length === 0)
  const edit = await only(menu.locator('[data-quick-item="edit-elements"]'))
  beforeClick?.()
  await edit.click()
  const response = await admitted
  const req = response.request().postDataJSON() as RenderRequest
  expect(req).toMatchObject({ id: FILE, patches: [], source_policy: POLICY })
  if (guard) expect(req).toMatchObject(expectedSource(guard))
  else expect(req.expected_source).toBeUndefined()
  return response
}
async function exact(page: Page, id: string) {
  const host = await only(object(page, id))
  const display = await only(host.locator('[data-display]'))
  await expect(display).toHaveAttribute('data-display', 'exact', { timeout: 120_000 })
  await expect(display).toHaveAttribute('data-display-key', /.+/)
  await expect(await only(host.locator('[data-authority]'))).toHaveAttribute('data-authority', 'ready', { timeout: 120_000 })
  const svg = await only(host.locator(`[data-element-svg="${id}"] > svg`))
  await expect(svg).toBeVisible()
  return (await display.getAttribute('data-display-key'))!
}
async function exitEdit(page: Page) {
  await (await only(page.locator('[data-exit-element-edit]'))).click()
  await expect(page.locator('[data-element-svg]')).toHaveCount(0)
}
async function screenGeometry(page: Page, id: string, content: Locator) {
  const panel = await only(object(page, id))
  // 画布上只有一张图 = 单图编辑，不画页面纸：页面纸在场（多图排版）才量它
  const sheetLoc = page.locator('[data-page-sheet]')
  const sheet = (await sheetLoc.count()) ? await only(sheetLoc) : null
  const world = await only(page.locator('[data-world-transform]'))
  const rect = async (loc: Locator) => {
    const b = await loc.boundingBox()
    expect(b).not.toBeNull()
    return { left: b!.x, top: b!.y, right: b!.x + b!.width, bottom: b!.y + b!.height }
  }
  return {
    panel: await rect(panel), sheet: sheet ? await rect(sheet) : null, content: await rect(await only(content)),
    transform: await world.evaluate(n => getComputedStyle(n).transform),
  }
}
async function openOriginalExport(page: Page, id: string, snapshot = false) {
  await (await only(object(page, id))).click()
  await page.keyboard.press('ControlOrMeta+e')
  const dialog = await only(page.locator('[data-dialog="export"]'))
  await expect(dialog).toBeVisible()
  // 单图档（只有一张图）没有范围控件，默认就是原图；多图档才有「导出内容」，其中「每张图单独导出」（value=original）才是原图口径
  const scopeOriginal = dialog.locator('[data-onboarding-anchor="export-scope"] [data-value="original"]')
  if (await scopeOriginal.count()) await (await only(scopeOriginal)).click()
  // The displayed name is a stem; identity belongs to the actual source thumbnail and request.
  // 标题下不再有对象头（2026-12-17）：对话框就绪的标志改认预览上方的尺寸
  await only(dialog.locator('[data-export-preview-size]'))
  // 左栏大预览（对象头不再重复缩略图）：图带着图内修改（或在引擎里）时是引擎 SVG（`data-export-thumb="svg"`，
  // 身份由引擎渲染与下面的导出请求认），否则是磁盘原图的 <img>（身份认它 src 里的 id）。两种都只有一个、不能是占位
  // 引擎重画 / 取图期间预览位置是占位（`none`），「正在加载预览…」标记在场；等它退场才读形态（Windows 冻结包上渲染更慢）
  await expect(dialog.locator('[data-export-preview-status]')).toHaveCount(0)
  const thumb = await only(dialog.locator('[data-export-preview-stage] [data-export-thumb]'))
  const kind = await thumb.getAttribute('data-export-thumb')
  expect(['file', 'svg'], `缩略图形态 ${kind}`).toContain(kind)
  if (snapshot) {
    // A saved redraw is displayed as a separate Blob URL in each view.
    // Compare the actual image bytes, not the two temporary URLs.
    const svg = async (img: Locator) => {
      await expect(img).toHaveAttribute('src', /^blob:/)
      return img.evaluate(async node => (await fetch((node as HTMLImageElement).src)).text())
    }
    const onCanvas = await svg(currentImage(page, id))
    expect(onCanvas).toContain('<svg')
    expect(await svg(thumb)).toBe(onCanvas)
  } else if (kind === 'file') {
    await expect.poll(async () => {
      const src = await thumb.getAttribute('src')
      return src ? new URL(src, page.url()).searchParams.get('id') : null
    }).toBe(FILE)
  } else {
    await expect(thumb.locator('svg')).toHaveCount(1)
  }
  // Deliberately stays red on the old asset-list-only sourceReachable predicate.
  await expect(await only(dialog.locator('[data-export-start]'))).toBeEnabled()
  return dialog
}
function titleSize(manifest: Manifest) {
  const elements = manifest.elements.filter(e => e.gid === TITLE)
  expect(elements).toHaveLength(1)
  const fields = elements[0].editable.filter(p => p.prop === 'fontsize')
  expect(fields).toHaveLength(1)
  return fields[0].value
}
async function fullRender(records: RenderRecord[], patches: Patch[], guard: Guard) {
  const matches = () => records.filter(r => r.endpoint === '/api/engine/render' && r.status === 200 &&
    JSON.stringify(r.request.patches) === JSON.stringify(patches))
  await expect.poll(() => matches().length, { timeout: 120_000 }).toBeGreaterThan(0)
  const record = matches().at(-1)!
  expect(record.request).toMatchObject({ id: FILE, ...expectedSource(guard) })
  expect(record.body.manifest).toBeTruthy()
  return record.body.manifest!
}

/** Decode actual PNG pixels; URL identity and compressed bytes are not the visual oracle. */
async function decodedPixels(page: Page, png: string) {
  return page.evaluate(async data => {
    const img = new Image()
    img.src = `data:image/png;base64,${data}`
    await img.decode()
    const canvas = document.createElement('canvas')
    canvas.width = img.naturalWidth
    canvas.height = img.naturalHeight
    const ctx = canvas.getContext('2d')!
    ctx.drawImage(img, 0, 0)
    const rgba = ctx.getImageData(0, 0, canvas.width, canvas.height).data
    const digest = await crypto.subtle.digest('SHA-256', rgba)
    return { w: canvas.width, h: canvas.height, rgba: Array.from(new Uint8Array(digest)).map(n => n.toString(16).padStart(2, '0')).join('') }
  }, png)
}
async function paintedPreview(page: Page, id: string, records: RenderRecord[], panel: Panel) {
  await exitEdit(page)
  const matches = () => records.filter(r => r.endpoint === '/api/engine/preview_png' && r.status === 200 &&
    JSON.stringify(r.request.patches) === JSON.stringify(panel.overrides))
  await expect.poll(() => matches().length, { timeout: 120_000 }).toBeGreaterThan(0)
  const img = await only(currentImage(page, id))
  await expect(img).toBeVisible()
  // Match the response actually mounted now, including a valid cached preview on re-entry.
  let paired: RenderRecord | undefined
  await expect.poll(async () => {
    const src = await img.getAttribute('src')
    paired = matches().find(r => src === `data:image/png;base64,${r.body.png}`)
    return !!paired
  }, { timeout: 120_000 }).toBe(true)
  expect(paired!.request).toMatchObject({ id: FILE, with_manifest: true, ...expectedSource(panel.artifactValidation!) })
  expect(paired!.body.png).toBeTruthy()
  expect(titleSize(paired!.body.manifest!)).toBe(panel.overrides.find(p => p.gid === TITLE && p.prop === 'fontsize')!.value)
  await expect.poll(() => img.evaluate(n => (n as HTMLImageElement).complete && (n as HTMLImageElement).naturalWidth > 0)).toBe(true)
  await expect(await only(object(page, id).locator('[data-display]'))).toHaveAttribute('data-display', 'exact')
  return decodedPixels(page, paired!.body.png!)
}
async function changeTitle(page: Page, id: string, data: Seed, records: RenderRecord[], guard: Guard, size: number) {
  await exact(page, id)
  await settled(page)
  const title = await only(object(page, id).locator(`[data-element-svg="${id}"] [id="${TITLE}"]`))
  const before = await title.boundingBox()
  expect(before).not.toBeNull()
  await page.mouse.click(before!.x + before!.width / 2, before!.y + before!.height / 2)
  const input = await only(page.locator('input[data-inspector-prop="fontsize"]'))
  await expect(input).toBeVisible()
  await input.fill(String(size))
  await input.press('Enter')
  await expect.poll(async () => (await data.savedPanel(id)).overrides.some(p => p.gid === TITLE && p.prop === 'fontsize'), { timeout: 30_000 }).toBe(true)
  const panel = await data.savedPanel(id)
  expect(panel.overrides).toHaveLength(2)
  expect(panel.overrides).toContainEqual(FRAME)
  const manifest = await fullRender(records, panel.overrides, guard)
  expect(titleSize(manifest)).toBe(panel.overrides.find(p => p.gid === TITLE && p.prop === 'fontsize')!.value)
  const key = await exact(page, id)
  await expect(input).toHaveValue(String(size))
  await expect.poll(async () => (await title.boundingBox())!.height).toBeGreaterThan(before!.height)
  return { panel, key }
}

function replaceAncillaryText(figures: string) {
  // Insert a valid tEXt chunk only. Keep IHDR, IDAT, pHYs, alpha, and all original chunks verbatim.
  execFileSync(workerPython(), ['-c', [
    'from pathlib import Path',
    'import binascii, io, struct',
    'from PIL import Image',
    'p = Path("same.png")',
    'old = p.read_bytes()',
    'assert old[-12:] == bytes.fromhex("0000000049454e44ae426082")',
    'text = b"tEXt" + b"GuardedAcceptance\\0changed identity, same pixels"',
    'chunk = struct.pack(">I", len(text) - 4) + text + struct.pack(">I", binascii.crc32(text) & 0xffffffff)',
    'new = old[:-12] + chunk + old[-12:]',
    'a, b = Image.open(io.BytesIO(old)), Image.open(io.BytesIO(new))',
    'assert a.mode == b.mode and a.size == b.size and a.tobytes() == b.tobytes()',
    'assert a.info.get("dpi") == b.info.get("dpi")',
    'p.write_bytes(new)',
  ].join('\n')], { cwd: figures, timeout: 30_000 })
  return readFileSync(path.join(figures, FILE))
}

test('guarded PNG: hidden companion, stable adoption, undo, re-entry, and original export as cropped on the canvas', async ({ app, page }, testInfo) => {
  test.setTimeout(300_000)
  const source = sourceProject(testInfo.outputPath('source'), false)
  const a = await app({ figures: source.figures })
  const data = await seed(page.request, a.baseURL, ['a'], 'guarded-png-copy')
  const traffic = watchRenders(page)
  await page.goto(`${a.baseURL}/${data.query}`)
  await expect(await only(object(page, 'a'))).toBeVisible({ timeout: 60_000 })
  await paintedOriginal(page, 'a', source.png)
  expect(await data.savedPanel('a')).toEqual(data.objects[0])
  expect(traffic.requests).toEqual([])

  await revealCompanion(page, source)
  await paintedOriginal(page, 'a', source.png)
  expect(await data.savedPanel('a')).toEqual(data.objects[0])
  expect(traffic.requests).toEqual([])
  await object(page, 'a').click()
  await settled(page)
  const before = await screenGeometry(page, 'a', currentImage(page, 'a'))
  const admission = await enter(page, 'a')
  expect(admission.ok()).toBe(true)
  const body = await admission.json() as RenderBody
  expect(body.artifact_source).toMatchObject({
    render_policy: POLICY, origin: 'static', kind: 'png', bytes_sha256: source.guard.bytesSha256, size_bytes: source.png.length,
  })
  expect(body.manifest!.size_mm[0]).toBeCloseTo(101.6, 6)
  expect(body.manifest!.size_mm[1]).toBeCloseTo(76.2, 6)
  await exact(page, 'a')
  await expect.poll(async () => (await data.savedPanel('a')).artifactValidation).toEqual(source.guard)
  const adopted = await data.savedPanel('a')
  expect(adopted.overrides).toEqual([FRAME])
  expect(placement(adopted)).toEqual(placement(data.objects[0]))
  expect([adopted.nativeW, adopted.nativeH]).toEqual(body.manifest!.size_mm)
  await fullRender(traffic.records, [FRAME], source.guard)
  await settled(page)
  const after = await screenGeometry(page, 'a', object(page, 'a').locator('[data-element-svg="a"]'))
  expect(after.transform).toBe(before.transform)
  for (const part of ['panel', 'sheet', 'content'] as const) {
    const was = before[part]
    const now = after[part]
    if (!was || !now) {
      expect(!was && !now, `${part} 的在场与否在采用前后不一致`).toBe(true)
      continue
    }
    for (const edge of ['left', 'top', 'right', 'bottom'] as const) {
      expect(Math.abs(now[edge] - was[edge]), `${part}.${edge} moved on admission`).toBeLessThanOrEqual(0.5)
    }
  }

  const undoStart = traffic.requests.length
  await (await only(page.locator('[data-canvas-stage]'))).focus()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(page.locator('[data-exit-element-edit]')).toHaveCount(0)
  await expect(page.locator('[data-element-svg]')).toHaveCount(0)
  await expect.poll(() => data.savedPanel('a')).toEqual(data.objects[0])
  await paintedOriginal(page, 'a', source.png)
  expect(traffic.requests.slice(undoStart)).toEqual([])
  await page.keyboard.press('ControlOrMeta+Shift+z')
  await expect.poll(() => data.savedPanel('a')).toEqual(adopted)
  await expect(page.locator('[data-exit-element-edit]')).toHaveCount(0)
  expect((await enter(page, 'a', source.guard)).ok()).toBe(true)
  await exact(page, 'a')
  await exitEdit(page)

  const dialog = await openOriginalExport(page, 'a')
  const preflight = page.waitForResponse(r => endpoint(r, '/api/export/validate'))
  const started = page.waitForResponse(r => endpoint(r, '/api/export/start'))
  await dialog.locator('[data-export-start]').click()
  const validation = await preflight
  expect(validation.ok()).toBe(true)
  expect((await validation.json()).artifact_sources[FILE]).toMatchObject({
    render_policy: POLICY, bytes_sha256: source.guard.bytesSha256, size_bytes: source.png.length,
  })
  const start = await started
  expect(start.ok()).toBe(true)
  expect(start.request().postDataJSON()).toMatchObject({ scope: 'original', formats: ['png'], original: { figure_id: FILE, ...expectedSource(source.guard) } })
  expect(start.request().postDataJSON().original).not.toHaveProperty('overrides')
  const job = await start.json() as { job_id: string; export_dir: string }
  let result: { status: string; outputs: { status: string; format: string; name: string }[] } | undefined
  await expect.poll(async () => {
    const r = await page.request.get(`${a.baseURL}/api/export/state${data.query}&job_id=${encodeURIComponent(job.job_id)}`)
    expect(r.ok()).toBe(true)
    result = await r.json()
    return result!.status
  }, { timeout: 120_000 }).toBe('done')
  expect(result!.outputs.map(o => o.format).sort()).toEqual(
    start.request().postDataJSON().include_style_check_report ? ['png', 'report'] : ['png'],
  )
  expect(result!.outputs.every(o => o.status === 'done')).toBe(true)
  const pngOutputs = result!.outputs.filter(o => o.format === 'png')
  expect(pngOutputs).toHaveLength(1)
  // 结果现在是一句摘要，逐个文件在折叠的「详情」里：先展开再认文件名
  await expect(dialog.locator('[data-export-result]')).toBeVisible()
  await dialog.locator('[data-export-result] [data-notice-detail-toggle]').click()
  await expect(dialog.locator('[data-export-result]')).toContainText(pngOutputs[0].name)
  // 所见即所得（ADR 0028 §6，维护者 12-13 裁决）：这张图在画布上裁过（crop 0.95），导出的是裁剪那块——源像素网格不变、
  // 不重采样，四边吸附到源像素。原样照抄磁盘 PNG 只在画布上没有呈现时成立（`copiesSourceVerbatim`）
  const panel = data.objects[0]
  const crop = panel.crop!
  const span = (start: number, len: number, n: number) => {
    const a = Math.min(n - 1, Math.max(0, Math.round(start * n)))
    return Math.max(a + 1, Math.min(n, Math.round((start + len) * n))) - a
  }
  expect(start.request().postDataJSON().original.crop).toBeTruthy()
  const out = readFileSync(path.join(job.export_dir, pngOutputs[0].name))
  expect(out.subarray(1, 4).toString('latin1')).toBe('PNG')
  expect([out.readUInt32BE(16), out.readUInt32BE(20)]).toEqual([
    span(crop.x, crop.w, panel.pxW),
    span(crop.y, crop.h, panel.pxH),
  ])
  source.expectUnchanged()
})

test('guarded PNG: not cropped on the canvas → original export copies the disk PNG byte for byte', async ({ app, page }, testInfo) => {
  // 所见即所得的另一半（ADR 0028 §6）：画布上没有任何呈现时，原图导出仍原样照抄磁盘 PNG（`copiesSourceVerbatim`）
  test.setTimeout(240_000)
  const source = sourceProject(testInfo.outputPath('source'), false)
  const a = await app({ figures: source.figures })
  const data = await seed(page.request, a.baseURL, ['a'], 'guarded-png-verbatim', { uncropped: true })
  await page.goto(`${a.baseURL}/${data.query}`)
  await expect(await only(object(page, 'a'))).toBeVisible({ timeout: 60_000 })
  await paintedOriginal(page, 'a', source.png)
  const dialog = await openOriginalExport(page, 'a')
  const started = page.waitForResponse(r => endpoint(r, '/api/export/start'))
  await dialog.locator('[data-export-start]').click()
  const start = await started
  expect(start.ok()).toBe(true)
  const original = start.request().postDataJSON().original
  for (const k of ['crop', 'rotation', 'flip_h', 'flip_v', 'opacity']) expect(original).not.toHaveProperty(k)
  const job = await start.json() as { job_id: string; export_dir: string }
  let result: { status: string; outputs: { status: string; format: string; name: string }[] } | undefined
  await expect.poll(async () => {
    const r = await page.request.get(`${a.baseURL}/api/export/state${data.query}&job_id=${encodeURIComponent(job.job_id)}`)
    expect(r.ok()).toBe(true)
    result = await r.json()
    return result!.status
  }, { timeout: 120_000 }).toBe('done')
  const png = result!.outputs.find(o => o.format === 'png')!
  expect(png.status).toBe('done')
  expect(readFileSync(path.join(job.export_dir, png.name))).toEqual(source.png)
  expect(readFileSync(path.join(source.figures, FILE))).toEqual(source.png)
})

test('guarded PNG: independent A→B→A variants survive empty-context reopen and refuse changed bytes', async ({ app, browser }, testInfo) => {
  test.setTimeout(420_000)
  const source = sourceProject(testInfo.outputPath('source'), true)
  const a = await app({ figures: source.figures })
  const first = await browser.newContext({ viewport: VIEWPORT, locale: 'en-US' })
  let second: Awaited<ReturnType<typeof browser.newContext>> | undefined
  try {
    const page = await first.newPage()
    const data = await seed(page.request, a.baseURL, ['a', 'b'], 'guarded-png-variants')
    const traffic = watchRenders(page)
    await page.goto(`${a.baseURL}/${data.query}`)
    await expect(page.locator('[data-object-id]')).toHaveCount(2)
    await paintedOriginal(page, 'a', source.png)
    await paintedOriginal(page, 'b', source.png)
    expect(traffic.requests).toEqual([])
    await revealCompanion(page, source)

    expect((await enter(page, 'a')).ok()).toBe(true)
    const variantA = await changeTitle(page, 'a', data, traffic.records, source.guard, 18)
    const pixelsA = await paintedPreview(page, 'a', traffic.records, variantA.panel)
    expect((await enter(page, 'b')).ok()).toBe(true)
    const variantB = await changeTitle(page, 'b', data, traffic.records, source.guard, 25)
    const pixelsB = await paintedPreview(page, 'b', traffic.records, variantB.panel)
    expect(pixelsA.w).toBe(pixelsB.w)
    expect(pixelsA.h).toBe(pixelsB.h)
    expect(pixelsA.rgba).not.toBe(pixelsB.rgba)
    expect(await data.savedPanel('a')).toEqual(variantA.panel)
    expect(variantA.panel.artifactValidation).toEqual(source.guard)
    expect(variantB.panel.artifactValidation).toEqual(source.guard)
    expect(placement(variantA.panel)).toEqual(placement(data.objects[0]))
    expect(placement(variantB.panel)).toEqual(placement(data.objects[1]))
    expect(variantA.panel.overrides).not.toEqual(variantB.panel.overrides)
    expect(variantA.key).not.toBe(variantB.key)

    expect((await enter(page, 'a', source.guard)).ok()).toBe(true)
    expect(await exact(page, 'a')).toBe(variantA.key)
    const backA = await fullRender(traffic.records, variantA.panel.overrides, source.guard)
    expect(titleSize(backA)).toBe(variantA.panel.overrides.find(p => p.prop === 'fontsize')!.value)
    expect(await paintedPreview(page, 'a', traffic.records, variantA.panel)).toEqual(pixelsA)
    const saved = [variantA.panel, variantB.panel]
    await expect.poll(data.saved).toEqual(saved)
    // seed() awaited the real session PUT; an unchanged open document correctly deduplicates later writes.
    const last = await page.request.get(`${a.baseURL}/api/layout-session${data.query}`)
    expect((await last.json()).last.doc_id).toBe('guarded-png-variants')
    source.expectUnchanged()
    await first.close()

    second = await browser.newContext({ viewport: VIEWPORT, locale: 'en-US' })
    expect((await second.storageState()).origins).toEqual([])
    const reopened = await second.newPage()
    const reopenedTraffic = watchRenders(reopened)
    const admission = watchReopenAdmission(reopened, source.guard)
    await reopened.goto(`${a.baseURL}/${data.query}`)
    await expect(reopened.locator('[data-object-id]')).toHaveCount(2)
    // Read persistence from the fresh context, not the closed context's request handle.
    const reopenedSaved = async () => {
      const r = await reopened.request.get(`${a.baseURL}/api/autosave/guarded-png-variants${data.query}`)
      expect(r.ok()).toBe(true)
      return (await r.json() as Saved).canvases[0].objects
    }
    await expect.poll(reopenedSaved).toEqual(saved)
    const admitted = await enter(reopened, 'a', source.guard, admission.beforeClick)
    await admission.reportFailure(admitted)
    expect(admitted.ok()).toBe(true)
    await exact(reopened, 'a')
    const reopenedManifest = await fullRender(reopenedTraffic.records, variantA.panel.overrides, source.guard)
    expect(titleSize(reopenedManifest)).toBe(titleSize(backA))
    expect(await paintedPreview(reopened, 'a', reopenedTraffic.records, variantA.panel)).toEqual(pixelsA)

    const replacement = replaceAncillaryText(source.figures)
    expect(sha256(replacement)).not.toBe(source.guard.bytesSha256)
    const refusal = reopened.waitForResponse(r => endpoint(r, '/api/engine/render') && r.status() === 409)
    await reopened.reload()
    const rejected = await refusal
    expect(rejected.request().postDataJSON()).toMatchObject({ id: FILE, ...expectedSource(source.guard) })
    expect(await rejected.json()).toMatchObject({ code: 'artifact_source_unavailable', params: { reason: 'source_changed' } })
    await expect(reopened.locator('[data-element-svg]')).toHaveCount(0)
    await expect(reopened.locator('[data-authority="ready"]')).toHaveCount(0)
    await paintedOriginal(reopened, 'a', replacement)
    await paintedOriginal(reopened, 'b', replacement)
    await expect.poll(reopenedSaved).toEqual(saved)
    const entryRefusal = await enter(reopened, 'a', source.guard)
    expect(entryRefusal.status()).toBe(409)
    expect(await entryRefusal.json()).toMatchObject({ code: 'artifact_source_unavailable', params: { reason: 'source_changed' } })
    const live = await only(reopened.locator('[data-status-live]'))
    const toast = await only(live.locator('..').locator('[data-state]:not([data-onboarding-hint]):not([data-fast-edit-added-note])'))
    await expect(toast).toBeVisible()
    await expect(toast).toContainText(SOURCE_CHANGED)
    await expect(reopened.locator('[data-element-svg]')).toHaveCount(0)
    await expect(reopened.locator('[data-authority="ready"]')).toHaveCount(0)

    const publications: string[] = []
    reopened.on('request', r => {
      if (r.method() === 'POST' && ['/api/export/start', '/api/export'].includes(new URL(r.url()).pathname)) publications.push(r.url())
    })
    const dialog = await openOriginalExport(reopened, 'a')
    const exportRefused = reopened.waitForResponse(r => endpoint(r, '/api/export/validate') && r.status() === 409)
    await dialog.locator('[data-export-start]').click()
    expect(await (await exportRefused).json()).toMatchObject({ code: 'artifact_source_unavailable', params: { reason: 'source_changed' } })
    const visibleReason = await only(dialog.locator('[data-export-start-error]'))
    await expect(visibleReason).toBeVisible()
    await expect(visibleReason).toContainText(SOURCE_CHANGED)
    expect(publications).toEqual([])
    expect(await reopenedSaved()).toEqual(saved)
    source.expectUnchanged(replacement)
  } finally {
    await first.close()
    await second?.close()
  }
})

test('guarded PNG: a dependency gate opens one-click repair and completion resumes real source validation', { tag: '@feature:assets.dependency-one-click-repair' }, async ({ app, page }, testInfo) => {
  const source = sourceProject(testInfo.outputPath('source'), false)
  const a = await app({ figures: source.figures })
  const data = await seed(page.request, a.baseURL, ['a'], 'guarded-png-dependency-repair')
  const traffic = watchRenders(page)
  const planId = 'png-entry-repair'
  const requirements = ['ovito']
  const joint = {
    plan_version: 1, status: 'ready', target_kind: 'tavotto_managed', script: 'figure.py',
    needed: [], missing: [], satisfied: [], unknown: [], possible: [], requirements,
    constraints: [], require_hashes: false, adapter: [], blocked: [], identity: planId,
    selection: { selected_groups: [], available_groups: [], unselected_groups: [], skipped_marker: [] },
  }
  const impactDigest = 'png-entry-impact-digest-0123456789'
  const offer = {
    code: 'dependency_preparation_required', script: 'figure.py', plan: joint, impact_digest: impactDigest,
    target_kind: 'tavotto_managed', rounds_remaining: 3, skipped: false, user_environments: [],
    targets: [{ kind: 'tavotto_managed', venv: '', python: '', modifies_user_environment: false,
      creates_environment: true, available: true, reason: '' }],
  }
  // Only the missing-package gate and installation are served by the fixture. After the user's
  // single click and the real SSE handler, selected-source validation/render use the real worker.
  let repaired = false
  const events: string[] = []
  // 每次响应即结束、浏览器按 retry 重连；每次重连前端都会重新同步几条状态端点。150 ms 会让它们
  // 每秒二十多个请求、把每主机 6 条连接占满（Windows 上到 ERR_INSUFFICIENT_RESOURCES），保存链路上
  // 的请求排不上队。1 s 仍足够把「修好了」的事件及时送到。
  await page.route('**/api/events**', async route => {
    await route.fulfill({
      status: 200, headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
      body: `retry: 1000\n\n${events.splice(0).join('')}`,
    })
  })
  await page.route(/\/api\/engine\/render(\?|$)/, async route => {
    if (repaired) return route.fallback()
    await route.fulfill({status: 500, json: {
      code: offer.code, error: 'Needs ovito', dependency_preparation: offer,
    }})
  })
  const plans: unknown[] = [], starts: unknown[] = []
  await page.route(/\/api\/engine\/dependencies\/plan(\?|$)/, async route => {
    plans.push(route.request().postDataJSON())
    await route.fulfill({json: {plan: {
      plan_id: planId, impact_digest: impactDigest, script: 'figure.py', target_kind: 'tavotto_managed', python: '',
      requirements, constraints: [], require_hashes: false, adapter: [], identity: planId,
      needed_imports: ['ovito'], groups: [], modifies_user_environment: false,
      creates_environment: true, network_required: true, expires_at: Date.now() / 1000 + 600, joint,
    }}})
  })
  await page.route(/\/api\/engine\/dependencies\/prepare(\?|$)/, async route => {
    starts.push(route.request().postDataJSON())
    repaired = true
    events.push(`event: engine.dependency\ndata: ${JSON.stringify({
      plan_id: planId, state: 'done', log: '', error: null, code: '', flow: 'joint',
      requirements, target_kind: 'tavotto_managed', script: 'figure.py',
    })}\n\n`)
    await route.fulfill({json: {ok: true}})
  })
  await page.goto(`${a.baseURL}/${data.query}`)
  await paintedOriginal(page, 'a', source.png)
  await revealCompanion(page, source)
  const stopped = await enter(page, 'a')
  expect(stopped.status()).toBe(500)
  expect(await stopped.json()).toMatchObject({code: offer.code})
  const dialog = page.locator('[data-dialog="dependency-prepare"]')
  await expect(dialog).toHaveCount(1)
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('ovito')
  await expect(page.locator('[data-element-svg]')).toHaveCount(0)
  expect((await data.savedPanel('a')).artifactValidation).toBeUndefined()
  const repair = dialog.locator('[data-dependency-prepare-start]')
  await expect(repair).toHaveText('Fix it')
  await expect(repair).toBeEnabled()
  await page.screenshot({path: testInfo.outputPath('png-dependency-repair-dialog.png')})
  await repair.click()
  await expect(dialog).toHaveCount(0)
  await exact(page, 'a')
  await expect.poll(async () => (await data.savedPanel('a')).artifactValidation, {timeout: 30_000}).toEqual(source.guard)
  const adopted = await data.savedPanel('a')
  expect(adopted.artifactValidation).toEqual(source.guard)
  expect(adopted.overrides).toEqual([FRAME])
  expect(placement(adopted)).toEqual(placement(data.objects[0]))
  expect(plans).toEqual([{script: 'figure.py', target: 'tavotto_managed'}])
  expect(starts).toEqual([{plan_id: planId, impact_digest: impactDigest}])
  const admissions = traffic.requests.filter(r => r.request.patches.length === 0)
  expect(admissions).toHaveLength(2)
  expect(admissions.every(r => r.request.source_policy === POLICY)).toBe(true)
  await fullRender(traffic.records, [FRAME], source.guard)
  source.expectUnchanged()
})

test('guarded PNG: an unverifiable legend gets one sentence and one rebuild button; the PNG stays and a new editable figure appears beside it', { tag: '@feature:assets.png-adoption-recovery' }, async ({ app, page }, testInfo) => {
  test.setTimeout(300_000)
  const source = sourceProject(testInfo.outputPath('source'), false, true)
  // 来源驱动采用默认开（ADR 0139）：这条量的是它被应急关掉时的退路，所以显式关
  const config = testInfo.outputPath('config')
  mkdirSync(config, { recursive: true })
  writeFileSync(path.join(config, 'config.json'), JSON.stringify({ experiments: { script_backed_figure: false } }))
  const a = await app({ figures: source.figures, env: { TAVOTTO_CONFIG_DIR: config } })
  const data = await seed(page.request, a.baseURL, ['a'], 'guarded-png-legend')
  const traffic = watchRenders(page)
  await page.goto(`${a.baseURL}/${data.query}`)
  await expect(await only(object(page, 'a'))).toBeVisible({ timeout: 60_000 })
  await paintedOriginal(page, 'a', source.png)
  await revealCompanion(page, source)

  // 1. The strict adoption refuses a figure with a legend: a definite refusal, not a crash.
  const refusal = await enter(page, 'a')
  expect(refusal.status()).toBe(409)
  expect(await refusal.json()).toMatchObject({ code: 'artifact_source_unavailable', params: { reason: 'artist_profile' } })
  const toast = await only(page.locator('[data-status-tone="info"]'))
  await expect(page.locator('[data-status-live]')).toHaveAttribute('data-status-key', 'artifact.artistProfile')
  await expect(toast).toContainText('legend')
  const rebuild = await only(page.locator('[data-toast-action]'))
  await expect(rebuild).toHaveText('Rebuild as editable figure')
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0)
  // 2. Nothing about the PNG changed, and asking again does not run the script again.
  expect(await data.savedPanel('a')).toEqual(data.objects[0])
  const admissions = () => traffic.requests.filter(r => r.request.patches.length === 0).length
  expect(admissions()).toBe(1)
  await (await only(object(page, 'a'))).click({ button: 'right' })
  await (await only(page.locator('[data-quick-item="edit-elements"]'))).click()
  await expect(page.locator('[data-status-live]')).toHaveAttribute('data-status-key', 'artifact.artistProfile')
  await page.waitForTimeout(500)
  expect(admissions()).toBe(1)

  // 3. The one button redraws an editable figure from the script, beside the untouched PNG.
  await (await only(page.locator('[data-toast-action]'))).click()
  await expect.poll(async () => {
    const r = await page.request.get(`${a.baseURL}/api/autosave/guarded-png-legend${data.query}`)
    if (!r.ok()) return 0
    return ((await r.json()) as Saved).canvases[0].objects.length
  }, { timeout: 120_000 }).toBe(2)
  const doc = await (await page.request.get(`${a.baseURL}/api/autosave/guarded-png-legend${data.query}`)).json() as Saved
  const [original, rebuilt] = doc.canvases[0].objects as unknown as (Panel & { fileKind: string })[]
  expect(original).toEqual(data.objects[0])
  expect(rebuilt.fileKind).toBe('runtime')
  expect(rebuilt.overrides).toEqual([])
  expect(rebuilt.artifactValidation).toBeUndefined()
  await exact(page, rebuilt.id)
  await expect(page.locator('[data-status-live]')).toHaveAttribute('data-status-key', 'artifact.rebuilt')

  // 4. Back on the layout the original still shows its own pixels.
  await (await only(page.locator('[data-context-back]'))).click()
  await paintedOriginal(page, 'a', source.png)
  source.expectUnchanged(source.png, { registry: false })
})


const SB_POLICY = 'script-backed-figure-v1'
type SourceBackedGuard = {
  version: 1; policy: string; sourceId: string; bytesSha256: string; sizeBytes: number
  status: 'exact' | 'reconstructed'; reconstructionSha256: string; confirmedAt?: string
}

/** 把图里某块归一化区域的「墨迹量」（不透明且不白的像素占比）量出来：原图与引擎图用同一把尺 */
async function inkIn(page: Page, src: string, rel: { x: number; y: number; w: number; h: number }) {
  return page.evaluate(async ({ src, rel }) => {
    const img = new Image()
    img.src = src
    await img.decode()
    const c = document.createElement('canvas')
    c.width = img.naturalWidth; c.height = img.naturalHeight
    const ctx = c.getContext('2d')!
    ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height)
    ctx.drawImage(img, 0, 0)
    const x = Math.floor(rel.x * c.width), y = Math.floor(rel.y * c.height)
    const w = Math.max(1, Math.floor(rel.w * c.width)), h = Math.max(1, Math.floor(rel.h * c.height))
    const d = ctx.getImageData(x, y, w, h).data
    let ink = 0
    for (let i = 0; i < d.length; i += 4) if (d[i] + d[i + 1] + d[i + 2] < 3 * 200) ink++
    return ink / (w * h)
  }, { src, rel })
}

async function reviewMenuRedraw(
  app: (o?: AppOptions) => Promise<RunningApp>, page: Page, directory: string, uncropped: boolean,
) {
  const source = sourceProject(directory, false, true)
  const script = path.join(source.figures, 'figure.py')
  writeFileSync(script, readFileSync(script, 'utf8').replace('Guarded source', 'Changed in script'))
  const a = await app({ figures: source.figures })
  const data = await seed(page.request, a.baseURL, ['a'], 'source-menu-redraw', { uncropped })
  await page.goto(`${a.baseURL}/${data.query}`)
  const host = object(page, 'a')
  await expect(host).toBeVisible({ timeout: 60_000 })
  await paintedOriginal(page, 'a', source.png)
  await host.click({ button: 'right' })
  await (await only(page.locator('[data-quick-item="rebuild"]'))).click()
  const review = page.locator('[data-source-review="adopt"]')
  await expect(review).toBeVisible({ timeout: 90_000 })
  expect(await data.savedPanel('a')).toEqual(data.objects[0])
  return { a, source, data, review }
}

test('source-backed PNG: keeping the original survives adding EPS to a PNG export',
  { tag: '@feature:assets.source-backed-adoption' }, async ({ app, page }, testInfo) => {
  test.setTimeout(240_000)
  const { a, source, data, review } = await reviewMenuRedraw(app, page, testInfo.outputPath('source'), true)
  await (await only(page.locator('[data-source-review-keep]'))).click()
  await expect(review).toHaveCount(0)
  await paintedOriginal(page, 'a', source.png)
  // A second view can have a live Figure for the same script. It must not
  // replace this panel's explicit choice when only the format list changes.
  const live = await page.request.post(`${a.baseURL}/api/engine/render${data.query}`, {
    data: { id: FILE, patches: [], inline_svg: true },
  })
  expect(live.ok()).toBe(true)
  const dialog = await openOriginalExport(page, 'a')
  await dialog.locator('[data-export-format="eps"]').click()
  await expect(dialog.locator('[data-export-preview-stage] [data-export-thumb="file"]')).toBeVisible()
  const started = page.waitForResponse(r => endpoint(r, '/api/export/start'))
  await dialog.locator('[data-export-start]').click()
  const start = await started
  expect(start.ok()).toBe(true)
  expect(start.request().postDataJSON().formats.sort()).toEqual(['eps', 'png'])
  const job = await start.json()
  const state = async () => {
    const result = await page.request.get(`${a.baseURL}/api/export/state${data.query}&job_id=${job.job_id}`)
    expect(result.ok()).toBe(true)
    return result.json()
  }
  await expect.poll(async () => (await state()).status, { timeout: 60_000 }).toMatch(/^(partial|failed|done)$/)
  const { outputs, status } = await state()
  expect(status).toBe('partial')
  expect(outputs).toContainEqual(expect.objectContaining({
    format: 'eps', status: 'failed', error: expect.objectContaining({ code: 'eps_source_unverified' }),
  }))
  const png = outputs.find((file: { format: string }) => file.format === 'png')
  expect(png.status).toBe('done')
  expect(readFileSync(path.join(job.export_dir, png.name))).toEqual(source.png)
  expect(await data.savedPanel('a')).toEqual(data.objects[0])
})

test('source-backed PNG: menu redraw of a cropped original is reviewed, exported and undone as one change',
  { tag: '@feature:assets.source-backed-adoption' }, async ({ app, page }, testInfo) => {
  test.setTimeout(240_000)
  const { a, source, data } = await reviewMenuRedraw(app, page, testInfo.outputPath('source'), false)
  await (await only(page.locator('[data-source-review-confirm]'))).click()
  const saved = async () => await data.savedPanel('a') as Panel & {
    showsRedraw?: true; sourceBackedFigure?: SourceBackedGuard; figureSnapshot?: { snapshotId: string }
  }
  await expect.poll(async () => (await saved()).figureSnapshot?.snapshotId, { timeout: 60_000 }).toMatch(/^[0-9a-f]{64}$/)
  const panel = await saved()
  expect(panel.showsRedraw).toBe(true)
  expect(placement(panel)).toEqual(placement(data.objects[0]))
  expect(panel.sourceBackedFigure?.status).toBe('reconstructed')
  const dialog = await openOriginalExport(page, 'a', true)
  const started = page.waitForResponse(r => endpoint(r, '/api/export/start'))
  await dialog.locator('[data-export-start]').click()
  const start = await started
  expect(start.ok()).toBe(true)
  expect(start.request().postDataJSON().original).toMatchObject({
    figure_id: FILE, overrides: [FRAME], source_policy: SB_POLICY, crop: expect.any(Object),
    figure_snapshot: panel.figureSnapshot,
    confirmed_reconstruction_sha256: panel.sourceBackedFigure!.reconstructionSha256,
  })
  const job = await start.json()
  await expect.poll(async () => {
    const result = await page.request.get(`${a.baseURL}/api/export/state${data.query}&job_id=${job.job_id}`)
    return (await result.json()).status
  }, { timeout: 60_000 }).toBe('done')
  await expect(dialog.locator('[data-export-result]')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await (await only(page.locator('[data-canvas-stage]'))).focus()
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(saved, { timeout: 30_000 }).toEqual(data.objects[0])
  await paintedOriginal(page, 'a', source.png)
  expect(readFileSync(path.join(source.figures, FILE))).toEqual(source.png)
})

test('source-backed PNG: legend + pixel difference → compare dialog → confirm → edit shows the engine redraw with no old legend → undo returns the disk pixels',
  { tag: '@feature:assets.source-backed-adoption' }, async ({ app, page }, testInfo) => {
  test.setTimeout(420_000)
  const source = sourceProject(testInfo.outputPath('source'), false, true, true)
  const config = testInfo.outputPath('config')
  mkdirSync(config, { recursive: true })
  // 应急开关默认开；这里仍显式写 true，让用例不依赖默认值
  writeFileSync(path.join(config, 'config.json'), JSON.stringify({ experiments: { script_backed_figure: true } }))
  // 这条用例要走「对照确认弹窗 → 确认 → 重画 → 撤销」整条流程，靠的是「存后改图」造出的像素差。保存瞬间快照
  // （ADR 0139 §九）会把重画还原成保存那一刻，像素差就没了、弹窗不再出现——所以这里显式关掉快照，保住原流程；
  // 快照开启时的行为由下面 "saved-moment snapshot" 那条用例单独钉住。环境变量由同一个父进程传给 worker。
  const a = await app({
    figures: source.figures,
    env: { TAVOTTO_CONFIG_DIR: config, TAVOTTO_SAVE_MOMENT_SNAPSHOT: '0' },
  })
  const data = await seed(page.request, a.baseURL, ['a'], 'source-backed-png')
  const traffic = watchRenders(page)
  await page.goto(`${a.baseURL}/${data.query}`)
  await expect(await only(object(page, 'a'))).toBeVisible({ timeout: 60_000 })
  await paintedOriginal(page, 'a', source.png)
  expect(traffic.requests).toEqual([])
  // 整份相等（不用 toMatchObject）：多出 / 少了任何一项都该红；结构块开关（ADR 0245）在没写配置时是关的
  expect(await (await page.request.get(`${a.baseURL}/api/experiments${data.query}`)).json()).toEqual({ script_backed_figure: true, answer_blocks: true, origin_projects: true })

  // 1. Entering edit: the strict policy refuses (legend), the source-backed one finds a visible difference → the compare dialog.
  await (await only(object(page, 'a'))).click({ button: 'right' })
  await (await only(page.locator('[data-quick-item="edit-elements"]'))).click()
  const review = page.locator('[data-source-review="adopt"]')
  await expect(review).toHaveCount(1, { timeout: 120_000 })
  await expect(review).toBeVisible()
  const policies = traffic.requests.filter(r => r.request.patches.length === 0).map(r => r.request.source_policy)
  expect(policies.slice(0, 2)).toEqual([POLICY, SB_POLICY])
  await expect(page.getByRole('dialog')).toContainText(/\d% of pixels/)
  await expect(page.getByRole('dialog')).toContainText('editing is based on the redraw')
  const left = await only(review.locator('[data-source-review-pane="original"] img'))
  const right = await only(review.locator('[data-source-review-pane="redrawn"] img'))
  expect(new URL((await left.getAttribute('src'))!, page.url()).pathname).toBe('/api/file')
  expect(await right.getAttribute('src')).toMatch(/^data:image\/png;base64,/)
  await expect(page.locator('[data-source-review-diff="original"]')).toHaveCount(1)
  // Nothing is written until the user confirms.
  expect(await data.savedPanel('a')).toEqual(data.objects[0])
  const confirm = await only(page.locator('[data-source-review-confirm]'))
  await confirm.click()

  // 2. One commit: figure.frame + guard; page geometry untouched; the original is still the displayed pixels.
  await expect.poll(async () => (await data.savedPanel('a') as unknown as { sourceBackedFigure?: SourceBackedGuard }).sourceBackedFigure?.status).toBe('reconstructed')
  const adopted = await data.savedPanel('a') as unknown as Panel & { sourceBackedFigure: SourceBackedGuard }
  expect(adopted.artifactValidation).toBeUndefined()
  expect(adopted.overrides).toEqual([FRAME])
  expect(adopted.sourceBackedFigure).toMatchObject({
    version: 1, policy: SB_POLICY, sourceId: FILE, bytesSha256: sha256(source.png), sizeBytes: source.png.length, status: 'reconstructed',
  })
  expect(adopted.sourceBackedFigure.reconstructionSha256).toMatch(/^[0-9a-f]{64}$/)
  expect(adopted.sourceBackedFigure.confirmedAt).toBeTruthy()
  expect(placement(adopted)).toEqual(placement(data.objects[0]))
  const host = await only(object(page, 'a'))
  // Entering edit shows the editable basis (the redraw's SVG + hit layer) BEFORE any drag, so a first drag preview is visible.
  await expect(host.locator('[data-element-svg="a"] > svg')).toBeVisible({ timeout: 120_000 })
  await expect(host.locator('[data-element-svg="a"]')).not.toHaveCSS('visibility', 'hidden')
  await expect(host.locator('img[data-original-pixels]')).toHaveCount(0)
  await expect(host.locator('[data-display] img:not([aria-hidden="true"])')).toHaveCount(0)

  // 3. A real edit (legend moved with Shift+arrows): whole-figure redraw, carrying the confirmed digest.
  const legend = host.locator(`[data-element-svg="a"] [id="axes_0.legend"]`)
  const stageBox = async () => (await only(host.locator('[data-element-svg="a"] > svg'))).boundingBox()
  const svgBox = (await stageBox())!
  const legendBefore = (await (await only(legend)).boundingBox())!
  const rel = {
    x: (legendBefore.x - svgBox.x) / svgBox.width, y: (legendBefore.y - svgBox.y) / svgBox.height,
    w: legendBefore.width / svgBox.width, h: legendBefore.height / svgBox.height,
  }
  await openElementsTab(page)
  const row = page.locator('[data-el="axes_0.legend"]')
  await expect(row).toHaveCount(1, { timeout: 30_000 })
  await row.click()
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur())
  // Hold the real save until the live PNG has been measured. When it completes,
  // the same edit must survive the switch to the archived PDF/SVG pair.
  let resumeSave!: () => void
  const ready = new Promise<void>(resolve => { resumeSave = resolve })
  await page.route(/\/api\/autosave\//, async route => {
    if (route.request().method() === 'PUT') await ready
    await route.continue()
  })
  for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowRight')
  for (let i = 0; i < 2; i++) await page.keyboard.press('Shift+ArrowDown')
  // The engine redraw is on screen (visible SVG, no original on top), and the legend really moved.
  await expect(host.locator('img[data-original-pixels]')).toHaveCount(0, { timeout: 60_000 })
  await expect(host.locator(`[data-element-svg="a"]`)).not.toHaveCSS('visibility', 'hidden')
  await expect(host.locator(`[data-element-svg="a"] [id="axes_0.legend"]`)).toHaveCount(1)
  await expect.poll(async () => Math.abs((await (await only(legend)).boundingBox())!.x - legendBefore.x), { timeout: 60_000 }).toBeGreaterThan(5)

  // 4. Outside edit mode the engine PNG is shown; the old legend spot is empty (no ghost of the original legend).
  await exitEdit(page)
  const img = await only(currentImage(page, 'a'))
  await expect.poll(async () => (await img.getAttribute('src')) ?? '', { timeout: 120_000 }).toMatch(/^data:image\/png;base64,/)
  const engineSrc = (await img.getAttribute('src'))!
  const originalSrc = `${a.baseURL}/api/file?id=${encodeURIComponent(FILE)}&pj=${encodeURIComponent(data.pj)}`
  const originalInk = await inkIn(page, originalSrc, rel)
  const engineInk = await inkIn(page, engineSrc, rel)
  expect(originalInk, 'the original has the legend at its old spot').toBeGreaterThan(0.08)
  expect(engineInk, 'the redraw has no ghost of the old legend').toBeLessThan(originalInk * 0.5)
  resumeSave()
  const savedEdit = async () => await data.savedPanel('a') as Panel & {
    sourceBackedFigure: SourceBackedGuard; figureSnapshot?: { snapshotId: string }
  }
  await expect.poll(async () => (await savedEdit()).figureSnapshot?.snapshotId, { timeout: 60_000 }).toMatch(/^[0-9a-f]{64}$/)
  const edited = await savedEdit()
  expect(edited.overrides.length).toBeGreaterThan(1)
  expect(edited.sourceBackedFigure).toEqual(adopted.sourceBackedFigure) // 编辑不换基
  await expect.poll(() => traffic.records.some(r => r.endpoint === '/api/engine/render' && r.status === 200 &&
    JSON.stringify(r.request.patches) === JSON.stringify(edited.overrides)), { timeout: 120_000 }).toBe(true)
  const editRequest = traffic.records.filter(r => r.endpoint === '/api/engine/render' && r.status === 200 &&
    JSON.stringify(r.request.patches) === JSON.stringify(edited.overrides)).at(-1)!.request as RenderRequest & { confirmed_reconstruction_sha256?: string }
  expect(editRequest).toMatchObject({
    source_policy: SB_POLICY, expected_source: { bytes_sha256: sha256(source.png), size_bytes: source.png.length },
    confirmed_reconstruction_sha256: adopted.sourceBackedFigure.reconstructionSha256,
  })
  await expect(img).toHaveAttribute('src', /^blob:/, { timeout: 60_000 })
  const archivedInk = await inkIn(page, (await img.getAttribute('src'))!, rel)
  expect(archivedInk, 'the saved redraw has no ghost of the old legend').toBeLessThan(originalInk * 0.5)

  // 5. Undo back to zero edits → the disk pixels again, and the file was never touched.
  await (await only(object(page, 'a'))).click()
  await (await only(page.locator('[data-canvas-stage]'))).focus()
  // One undo at a time, waiting for the autosave to show it: never run past the adoption commit itself.
  for (let i = 0; i < 12; i++) {
    const now = JSON.stringify((await data.savedPanel('a')).overrides)
    if (now === JSON.stringify([FRAME])) break
    await page.keyboard.press('ControlOrMeta+z')
    await expect.poll(async () => JSON.stringify((await data.savedPanel('a')).overrides), { timeout: 20_000 }).not.toBe(now)
  }
  await expect.poll(async () => (await data.savedPanel('a')).overrides, { timeout: 60_000 }).toEqual([FRAME])
  expect((await data.savedPanel('a') as unknown as { sourceBackedFigure?: SourceBackedGuard }).sourceBackedFigure).toEqual(adopted.sourceBackedFigure)
  // Leaving edit while still unedited → the disk pixels again.
  if (await page.locator('[data-exit-element-edit]').count()) await exitEdit(page)
  await paintedOriginal(page, 'a', source.png)
  // The original PNG (and the script) are byte-identical to what the user had: adoption and editing never write the source.
  expect(readFileSync(path.join(source.figures, FILE))).toEqual(source.png)
  expect(readFileSync(path.join(source.figures, 'figure.py'), 'utf8')).toContain('Edited after save')
})

test('source-backed PNG: saved-moment snapshot → edits the figure as it was saved and says so (no compare dialog when the fixture and the engine share one interpreter)',
  { tag: '@feature:assets.source-backed-adoption' }, async ({ app, page }, testInfo) => {
  test.setTimeout(300_000)
  // 同一份「存后改图」夹具（保存后标题被改成 "Edited after save"），快照开启（默认，ADR 0139 §九）。
  // 要钉死的是快照本身的事实：可编辑基础的标题是保存时的 "Guarded source"、界面说「按存盘时的样子编辑」、原件与脚本字节不变。
  // 「有没有对照弹窗」则取决于运行环境：夹具用 figurePython() 生成原图，引擎用自己的解释器重画；两者是同一个解释器
  // （同一份 matplotlib / 字体）时重画与原件逐像素相同、不出弹窗；打包产物（Windows smoke）的内置 runtime 与夹具解释器不同，
  // 像素会有环境差异、弹窗照常出现——那种情况点确认继续，不当作失败。
  const source = sourceProject(testInfo.outputPath('source'), false, true, true)
  const config = testInfo.outputPath('config')
  mkdirSync(config, { recursive: true })
  writeFileSync(path.join(config, 'config.json'), JSON.stringify({ experiments: { script_backed_figure: true } }))
  const a = await app({ figures: source.figures, env: { TAVOTTO_CONFIG_DIR: config } })
  const data = await seed(page.request, a.baseURL, ['a'], 'source-backed-png-snapshot')
  const traffic = watchRenders(page)
  await page.goto(`${a.baseURL}/${data.query}`)
  await expect(await only(object(page, 'a'))).toBeVisible({ timeout: 60_000 })
  await paintedOriginal(page, 'a', source.png)

  // 夹具解释器与引擎解释器是不是同一个（路径与 matplotlib 版本都相同才算）
  const [fixturePython, fixtureMpl] = execFileSync(
    workerPython(), ['-c', 'import os, sys, matplotlib; print(os.path.realpath(sys.executable)); print(matplotlib.__version__)'],
    { encoding: 'utf-8' },
  ).trim().split(/\r?\n/)
  const env = await (await page.request.get(`${a.baseURL}/api/engine/environment${data.query}`)).json() as
    { matplotlib?: string; project?: { python?: string } }
  const realpath = (p: string) => { try { return realpathSync(p).toLowerCase() } catch { return p.toLowerCase() } }
  const sameInterpreter = !!env.project?.python && realpath(env.project.python) === fixturePython.toLowerCase() && env.matplotlib === fixtureMpl

  await (await only(object(page, 'a'))).click({ button: 'right' })
  await (await only(page.locator('[data-quick-item="edit-elements"]'))).click()
  const host = await only(object(page, 'a'))
  const review = page.locator('[data-source-review="adopt"]')
  const svg = host.locator('[data-element-svg="a"] > svg')
  await expect(review.or(svg)).toBeVisible({ timeout: 120_000 })
  if (await review.count()) {
    expect(sameInterpreter, '同一个解释器画出来的重画不该与原件有像素差（快照应还原保存瞬间）').toBe(false)
    await (await only(page.locator('[data-source-review-confirm]'))).click()
  }
  await expect(svg).toBeVisible({ timeout: 120_000 })
  await openElementsTab(page)
  const pill = page.locator('[data-modified-after-save][data-save-moment="restored"]')
  await expect(pill).toHaveCount(1, { timeout: 60_000 })
  await expect(pill).toContainText('Edited as saved')

  // 引擎侧：可编辑基础的标题是保存时的 "Guarded source"，不是脚本后来改的 "Edited after save"
  const manifests = traffic.records.filter(r => r.endpoint === '/api/engine/render' && r.status === 200 && r.body.manifest)
  expect(manifests.length).toBeGreaterThan(0)
  const titleValues = manifests.flatMap(r => r.body.manifest!.elements.filter(e => e.gid === TITLE)
    .flatMap(e => e.editable.filter(f => f.prop === 'text').map(f => f.value)))
  expect(titleValues.length).toBeGreaterThan(0)
  expect(new Set(titleValues)).toEqual(new Set(['Guarded source']))
  // 原件与脚本都没被碰
  expect(readFileSync(path.join(source.figures, FILE))).toEqual(source.png)
  expect(readFileSync(path.join(source.figures, 'figure.py'), 'utf8')).toContain('Edited after save')
})
