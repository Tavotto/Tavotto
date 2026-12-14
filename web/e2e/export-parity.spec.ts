import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

const python = process.env.TAVOTTO_WORKER_PYTHON || process.env.TAVOTTO_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
// At 127 dpi this width falls on a half pixel. The dialog must show the actual output dimensions.
const pageWidth = 150.5
const pageHeight = 112.5

// The four corners are distinct. The black surround must disappear when cropped.
// Use a real PNG with no associated script, generated in the test browser.
async function makeImage(page: Page, fileId: string, storedXDpi = 300) {
  const data = await page.evaluate(() => {
    const image = document.createElement('canvas')
    image.width = 360
    image.height = 240
    const ctx = image.getContext('2d')!
    ctx.fillRect(0, 0, image.width, image.height)
    for (const [i, color] of ['#ff0000', '#00ff00', '#0000ff', '#ffff00'].entries()) {
      ctx.fillStyle = color
      ctx.fillRect(60 + (i % 2) * 120, 20 + Math.floor(i / 2) * 80, 120, 80)
    }
    return image.toDataURL()
  })
  const pixels = Buffer.from(data.split(',')[1], 'base64')
  if (fileId === 'lab.png') return pixels
  // Store the inverse of the display transform. Browsers orient JPEG and
  // pre-IDAT eXIf PNG directly. TIFF goes through the server's preview path.
  return execFileSync(python, ['-c', [
    'import io, sys',
    'from pathlib import Path',
    'from PIL import Image',
    'image = Image.open(io.BytesIO(sys.stdin.buffer.read())).convert("RGB")',
    'if sys.argv[1] == "scan.tiff":',
    '    image = image.convert("RGBA")',
    '    image.paste((0, 0, 0, 0), (220, 30, 280, 70))',
    'mirrored = sys.argv[1] == "mirrored.png"',
    'image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT if mirrored else Image.Transpose.ROTATE_90)',
    'exif = Image.Exif()',
    'exif[274] = 2 if mirrored else 6',
    'fmt = {".jpg":"JPEG", ".png":"PNG", ".tiff":"TIFF"}[Path(sys.argv[1]).suffix]',
    'options = {"quality":99, "subsampling":0} if fmt == "JPEG" else {}',
    // Swap the stored red and green samples and their ICC primaries together.
    // A reader that loses the profile swaps the visible red and green corners.
    'if sys.argv[1] == "profiled.jpg":',
    '    from PIL import ImageCms',
    '    r, g, b = image.split()',
    '    image = Image.merge("RGB", (g, r, b))',
    '    icc = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())',
    '    red, green = icc.index(b"rXYZ"), icc.index(b"gXYZ")',
    '    icc[red:red+4], icc[green:green+4] = b"gXYZ", b"rXYZ"',
    '    options["icc_profile"] = bytes(icc)',
    'output = io.BytesIO()',
    'image.save(output, format=fmt, exif=exif, dpi=(int(sys.argv[2]), 300), **options)',
    'sys.stdout.buffer.write(output.getvalue())',
  ].join('\n'), fileId, String(storedXDpi)], { input: pixels })
}

// The saved line is red and low. The live edit is cyan and mirrored to the top.
// A stale file, a wrong copy, or a dropped flip each gives a different result.
function makePlot(figures: string) {
  writeFileSync(path.join(figures, 'plot.py'), [
    'import matplotlib.pyplot as plt',
    'def main():',
    '    fig = plt.figure(figsize=(3, 2))',
    '    ax = fig.add_axes([0, 0, 1, 1])',
    '    ax.set(xlim=(0, 1), ylim=(0, 1))',
    '    ax.set_axis_off()',
    '    ax.plot([.1, .9], [.25, .25], color="red", linewidth=16)',
    '    fig.savefig("trace.pdf")',
  ].join('\n'))
  writeFileSync(path.join(figures, 'tavotto_registry.json'), JSON.stringify({
    version: 1, scripts: { 'plot.py': { entry: 'main', cost: 'light', stems: ['trace'] } },
  }))
  execFileSync(python, ['-c', "import runpy; runpy.run_path('plot.py')['main']()"], {
    cwd: figures, timeout: 120_000, env: { ...process.env, MPLBACKEND: 'Agg' },
  })
}

// Read the rendered pixels, independent of the editor's transform and export payload.
// The probes are well inside solid shapes, away from anti-aliased edges and text.
async function sample(page: Page, bytes: Buffer, points: number[][], mime = 'image/png', checkWrap = false) {
  return page.evaluate(async ({ url, points, checkWrap, pageWidth, pageHeight }) => {
    const img = new Image()
    img.src = url
    await img.decode()
    const canvas = document.createElement('canvas')
    // The SVG's physical width can be just a few mm. Rasterize it at inspection
    // scale so a rotated label still has a solid interior to probe.
    const scale = url.startsWith('data:image/svg+xml') ? Math.ceil(900 / img.naturalWidth) : 1
    canvas.width = img.naturalWidth * scale
    canvas.height = img.naturalHeight * scale
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = 'white'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
    const colors = points.map(([x, y]) => {
      const [r, g, b] = ctx.getImageData(x * canvas.width, y * canvas.height, 1, 1).data
      return [r, g, b].map(v => v > 245 ? 1 : v < 10 ? 0 : -1)
    })
    // Count separate bands of dark ink in the annotation box. An unwrapped
    // label has one band, even when its overflow is cut off by the page.
    let lines = 0
    const capitals: number[] = []
    if (checkWrap) {
      const x = Math.floor(canvas.width * 90 / pageWidth)
      const w = Math.floor(canvas.width * 26 / pageWidth)
      let inLine = false
      for (let y = Math.floor(canvas.height * 90 / pageHeight); y < canvas.height * 106 / pageHeight; y++) {
        const row = ctx.getImageData(x, y, w, 1).data
        const ink = row.some((v, i) => i % 4 === 0 && v < 120)
        if (ink && !inLine) lines++
        inLine = ink
      }
      // The neighbouring single-line label must sit in the middle of its box.
      // WebKit used to put its baseline there, shifting the ink up by ~2 mm.
      for (let y = Math.floor(canvas.height * 87 / pageHeight); y < canvas.height * 101 / pageHeight; y++) {
        const row = ctx.getImageData(Math.floor(canvas.width * 120 / pageWidth), y, w, 1).data
        if (row.some((v, i) => i % 4 === 0 && v < 120)) capitals.push((y + 0.5) * pageHeight / canvas.height)
      }
    }
    return { colors, lines, center: capitals.length ? (capitals[0] + capitals[capitals.length - 1]) / 2 : null }
  }, { url: `data:${mime};base64,${bytes.toString('base64')}`, points, checkWrap, pageWidth, pageHeight })
}

async function dragCrop(page: Page, corner: 'e' | 'se' | 'nw', dx: number, dy: number) {
  const handle = page.locator('[data-crop-handle="' + corner + '"]')
  await expect(handle).toBeVisible()
  const b = (await handle.boundingBox())!
  const x = b.x + b.width / 2, y = b.y + b.height / 2
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x + dx, y + dy, { steps: 8 })
  await page.mouse.up()
}

async function editSecondCopy(page: Page) {
  const copy = page.locator('[data-object-id="copy"]')
  await copy.click()
  const more = page.locator('[data-panel-more]')
  if ((await more.getAttribute('aria-expanded')) !== 'true') await more.click()
  await page.locator('[data-panel-flip="h"]').click()
  // Crop the visible right edge of an already mirrored photo.
  await copy.click({ button: 'right' })
  await page.locator('[data-quick-item="crop"]').click()
  const before = (await copy.boundingBox())!
  await dragCrop(page, 'e', -before.width / 4, 0)
  await page.locator('[data-crop-action="done"]').click()
  const width = async () => (await copy.boundingBox())!.width
  await expect.poll(width).toBeLessThan(before.width * 0.8)
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(width).toBeCloseTo(before.width, 0)
  await page.keyboard.press('ControlOrMeta+Shift+z')
  await expect.poll(width).toBeLessThan(before.width * 0.8)
  await page.locator('[data-page-sheet]').click({ position: { x: 8, y: 8 } })
}

for (const [scope, fileId] of [
  ['original', 'lab.png'],
  ['original', 'mirrored.png'],
  ['original', 'portrait.png'],
  ['original', 'scan.tiff'],
  ['original', 'camera.jpg'],
  ['original', 'profiled.jpg'],
  ['original', 'plain.jpg'],
  ['original', 'uncut.jpg'],
  ['canvas', 'lab.png'],
] as const) {
  // An unedited photo uses a plain img. The transformed one uses LookFrame.
  const uncut = fileId === 'uncut.jpg'
  const plain = uncut || fileId === 'plain.jpg'
  // At 300 dpi each 1.27 mm is 15 pixels. Trim left and bottom, add space above and right.
  const framePad = fileId === 'camera.jpg' ? { l: -1.27, t: 1.27, r: 2.54, b: -1.27 } : undefined
  const content = uncut ? 'physical proportions' : plain ? 'crop and transforms' : 'crop and transforms, mask and annotation'
  test(`${scope} ${fileId} keeps ${content} on canvas, preview and disk`, async ({ app, page }, testInfo) => {
    const figures = testInfo.outputPath('figures')
    mkdirSync(figures, { recursive: true })
    writeFileSync(path.join(figures, fileId), await makeImage(page, fileId, uncut ? 150 : 300))
    if (scope === 'canvas') makePlot(figures)
    const { baseURL } = await app({ figures })
    const pj = (await (await page.request.get(`${baseURL}/api/projects`)).json()).default
    const query = `?pj=${encodeURIComponent(pj)}`
    const panels = await (await page.request.get(`${baseURL}/api/panels${query}`)).json()
    const info = panels.panels.find((p: { id: string }) => p.id === fileId)
    expect(info).toMatchObject({ id: fileId, px_w: 360, px_h: 240 })
    const photo = {
      id: 'lab', type: 'panel', fileId, fileKind: 'raster', nativeW: info.native_w_mm, nativeH: info.native_h_mm,
      pxW: 360, pxH: 240, overrides: [], figureFrame: 1, x: 15, y: 11.25, w: 60, h: 90,
      // Both edges are fractional. Rounding the span would produce 241 × 161.
      crop: { x: 59.7 / 360, y: 19.7 / 240, w: 240.6 / 360, h: 160.6 / 240 }, flipH: true, rotation: 90, groupId: 'clip',
    }
    // Upright pixels are 360 × 240 at 300 × 150 dpi. The physical photo is portrait.
    if (uncut) expect(info).toMatchObject({ native_w_mm: 30.48, native_h_mm: 40.64 })
    const objects = uncut
      ? [{ ...photo, h: 80, crop: undefined, flipH: false, rotation: 0, groupId: undefined }]
      : plain ? [{ ...photo, flipH: false, flipV: true, groupId: undefined }] : [
      // A cyan annotation behind the rotated TIFF is visible through its
      // transparent cutout. A preview flattened onto white would hide it.
      ...(fileId === 'scan.tiff' ? [{
        id: 'underlay', type: 'shape', shape: 'rect', x: 55, y: 16, w: 18, h: 32,
        strokePt: 0.5, color: '#00ffff', fill: '#00ffff',
      }] : []),
      photo,
      { id: 'mask', type: 'shape', shape: 'rect', x: 24, y: 11.25, w: 51, h: 90, strokePt: 0.5,
        color: '#000000', fill: null, groupId: 'clip', hidden: true, clipMask: true },
      { id: 'tag', type: 'text', x: 33, y: 52.25, w: 24, h: 8, sizePt: 9, bold: false, color: '#000000',
        text: 'A', bg: '#ff00ff', align: 'center', rotationDeg: 90 },
      ...(scope === 'canvas' ? [
        { ...photo, id: 'copy', groupId: undefined, crop: undefined, x: 90, w: 45, h: 30, flipH: false, rotation: 0 },
        // Without the border the text fits in one line. Its red border is
        // excluded by the dark-ink probe, which counts only the black letters.
        { id: 'label', type: 'text', x: 90, y: 90, w: 29.8, h: 14.88, sizePt: 14,
          bold: false, color: '#000000', text: 'MMM MMM', align: 'left', padding: 1, borderColor: '#ff0000' },
        { id: 'capitals', type: 'text', x: 120, y: 90, w: 26, h: 7.9375, sizePt: 18,
          bold: false, color: '#000000', text: 'HH', align: 'center' },
        { id: 'plot', type: 'panel', fileId: 'trace.pdf', fileKind: 'pdf', script: 'plot.py', cost: 'light',
          x: 90, y: 56.25, w: 45, h: 30, nativeW: 76.2, nativeH: 50.8, flipV: true,
          overrides: [{ gid: 'axes_0.lines_0', prop: 'color', value: '#00ffff' }] },
        ...['#00ff00', '#ff00ff'].map((value, i) => ({
          id: 'variant-' + i, type: 'panel', fileId: 'trace.pdf', fileKind: 'pdf', script: 'plot.py', cost: 'light',
          x: 90 + i * 23, y: 43, w: 18, h: 12, nativeW: 76.2, nativeH: 50.8, flipV: i === 1,
          overrides: [{ gid: 'axes_0.lines_0', prop: 'color', value }],
        })),
      ] : []),
    ]
    const id = 'image-parity'
    const doc = {
      schema: 3, project: { id, name: 'Lab' }, activeCanvasId: 'c1', createdAt: 1756800000000, updatedAt: 1756800000000,
      canvases: [{ id: 'c1', name: 'Lab', page: { w: pageWidth, h: pageHeight }, objects, guides: [], framePad }],
    }
    const put = async (url: string, data: object) => expect((await page.request.put(baseURL + url, { data })).ok()).toBe(true)
    await put(`/api/autosave/${id}${query}`, doc)
    await put(`/api/layout-session/last${query}`, { doc_id: id, name: 'Lab' })
    await put('/api/preferences/export-defaults', { formats: ['png', 'svg'], dpi: '127', withProof: false, strictInspection: false })
    // A bitmap can look right even if the request for its editable SVG and geometry failed.
    const renders: { color: string; status: number }[] = []
    page.on('response', res => {
      if (new URL(res.url()).pathname !== '/api/engine/render') return
      const body = res.request().postDataJSON()
      if (body?.id === 'trace.pdf') {
        const color = body.patches.find((p: { prop: string }) => p.prop === 'color')?.value
        renders.push({ color, status: res.status() })
      }
    })
    await page.goto(`${baseURL}/${query}`)
    const paper = page.locator(scope === 'original' ? '[data-fast-edit-paper]' : '[data-page-sheet]')
    await expect(paper).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-view-tweening]')).toHaveCount(0)
    // Mirror left/right, then rotate clockwise. The left strip is clipped to white.
    // The pink label is vertical, so a point above its centre must still be pink.
    const local = uncut
      ? [[0.3, 0.2], [0.7, 0.2], [0.3, 0.65], [0.7, 0.65], [0.5, 0.91]]
      : plain
      ? [[0.04, 0.04], [0.96, 0.04], [0.04, 0.96], [0.96, 0.96]]
      : [[0.3, 0.2], [0.8, 0.2], [0.3, 0.8], [0.8, 0.8], [framePad ? 0.12 : 0.08, 0.3],
         [0.5, 0.4], [0.97, 0.025], [0.3, framePad ? 0.88 : 0.975]]
    const points = local.map(([x, y]) => {
      if (scope === 'canvas') return [(15 + 60 * x) / pageWidth, (11.25 + 90 * y) / pageHeight]
      if (framePad) return [(160 * x - 15) / 175, (240 * y + 15) / 240]
      return [x, y]
    })
    const expected = uncut
      ? [[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [0, 0, 0]]
      : plain
      ? [[1, 0, 0], [0, 0, 1], [0, 1, 0], [1, 1, 0]]
      : [[1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 0], [1, 1, 1], [1, 0, 1], [0, 1, 0], [0, 0, 1]]
    if (fileId === 'scan.tiff') expected[1] = [0, 1, 1]
    if (framePad) {
      points.push([0.96, 0.4], [0.5, 0.025])
      expected.push([1, 1, 1], [1, 1, 1])
    }
    if (scope === 'canvas') {
      // The flipped copy still has its black left edge. The right edge is gone.
      points.push([0.69, 0.16], [0.79, 0.26], [0.62, 0.26], [0.86, 0.26])
      expected.push([0, 1, 0], [0, 0, 1], [0, 0, 0], [1, 1, 1])
      points.push([0.75, 63.75 / pageHeight], [0.75, 78.75 / pageHeight])
      expected.push([0, 1, 1], [1, 1, 1])
      points.push([99 / pageWidth, 52 / pageHeight], [122 / pageWidth, 46 / pageHeight])
      expected.push([0, 1, 0], [1, 0, 1])
    }
    const check = async (name: string, image: Buffer, mime = 'image/png') => {
      const output = testInfo.outputPath(name + (mime === 'image/png' ? '.png' : '.svg'))
      writeFileSync(output, image)
      await testInfo.attach(name, { path: output, contentType: mime })
      const actual = await sample(page, image, points, mime, scope === 'canvas')
      expect(actual.colors, name).toEqual(expected)
      if (uncut && name !== 'export') {
        expect(image.readUInt32BE(16) / image.readUInt32BE(20), name).toBeCloseTo(0.75, 1)
      }
      if (scope === 'canvas') {
        expect(actual.lines, name + ' wrapped label').toBe(2)
        expect(Math.abs((actual.center ?? 0) - 94), name + ' capital letters').toBeLessThan(0.8)
      }
    }
    await expect.poll(() => page.locator('[data-object-id="lab"] img').evaluateAll(
      images => images.some(img => (img as HTMLImageElement).naturalWidth > 0),
    )).toBe(true)
    if (scope === 'canvas') {
      // The canvas can use an inline vector or a high-resolution engine bitmap.
      await expect.poll(() => renders.map(r => r.color), { timeout: 60_000 })
        .toEqual(expect.arrayContaining(['#00ffff', '#00ff00', '#ff00ff']))
      expect(renders.filter(r => r.status !== 200)).toEqual([])
      await expect.poll(async () => (await sample(page, await paper.screenshot({ animations: 'disabled' }), points.slice(-4))).colors, {
        timeout: 60_000,
      }).toEqual(expected.slice(-4))
      await editSecondCopy(page)
    } else {
      // In fast edit the source status bar can cover the top edge of a fitted
      // photo. Zoom out one step before sampling all four corners of the paper.
      const before = (await paper.boundingBox())!.height
      await page.keyboard.press('ControlOrMeta+-')
      await expect.poll(async () => (await paper.boundingBox())!.height).toBeLessThan(before)
      await expect(page.locator('[data-view-tweening]')).toHaveCount(0)
    }
    await check('canvas', await paper.screenshot({ animations: 'disabled' }))
    await page.keyboard.press('ControlOrMeta+e')
    const dialog = page.locator('[data-dialog="export"]')
    const stage = dialog.locator('[data-export-preview-stage]')
    const preview = uncut ? stage.locator('img[data-export-thumb="file"]') : plain ? stage : stage.locator('[data-canvas-thumb]')
    if (plain) {
      const image = stage.locator('img[data-export-thumb="file"]')
      await expect(image).toBeVisible()
      await image.evaluate(el => (el as HTMLImageElement).decode())
    } else {
      await expect(preview.locator(`[data-thumb-panel="${fileId}"]`)).toHaveCount(scope === 'original' ? 1 : 2)
    }
    if (scope === 'canvas') {
      await expect(preview.locator('[data-thumb-panel="trace.pdf"]')).toHaveCount(3, { timeout: 60_000 })
      await expect(preview.locator('[data-thumb-outlined="text"]')).toHaveCount(1)
    }
    await preview.locator('[data-thumb-panel]').evaluateAll(images => Promise.all(images.map(async image => {
      const img = new Image()
      img.src = image.getAttribute('href')!
      await img.decode()
    })))
    await expect(dialog.locator('[data-export-preview-status]')).toHaveCount(0)
    await check('preview', await preview.screenshot({ animations: 'disabled' }))
    const dimensions = await dialog.locator('#export-pixel-preview').textContent()
    const started = page.waitForResponse(r => new URL(r.url()).pathname === '/api/export/start' && r.request().method() === 'POST')
    await dialog.locator('[data-export-start]').click()
    const response = await started
    const payload = response.request().postDataJSON()
    expect(payload.scope).toBe(scope)
    const source = scope === 'original' ? payload.original : payload.canvas.objects[0]
    if (uncut) expect(source.crop).toBeUndefined()
    else expect(source).toMatchObject({
      crop: { x: 60 / 360, y: 20 / 240, w: 240 / 360, h: 160 / 240 }, rotation: 90,
      ...(plain ? { flip_v: true } : { flip_h: true }),
      ...(framePad ? { pad_mm: [-1.27, 1.27, 2.54, -1.27] } : {}),
    })
    if (scope === 'canvas') {
      const copy = payload.canvas.objects.find((p: { id: string; x_mm: number }) => p.id === fileId && p.x_mm > 80)
      expect(copy.flip_h).toBe(true)
      expect(copy.crop.x).toBeCloseTo(0.25, 1)
      expect(copy.crop.x + copy.crop.w).toBeCloseTo(1, 8)
    }
    const job = await response.json()
    await expect(dialog.locator('[data-export-result]')).toBeVisible({ timeout: 120_000 })
    const result = await (await page.request.get(`${baseURL}/api/export/state${query}&job_id=${encodeURIComponent(job.job_id)}`)).json()
    expect(result.status).toBe('done')
    for (const format of ['png', 'svg']) {
      const out = result.outputs.find((o: { format: string }) => o.format === format)
      expect(out?.status).toBe('done')
      const file = readFileSync(path.join(job.export_dir, out.name))
      if (format === 'png') {
        const width = file.readUInt32BE(16), height = file.readUInt32BE(20)
        expect([width, height]).toEqual(scope === 'original' ? [uncut ? 360 : framePad ? 175 : 160, 240] : [752, 563])
        if (uncut) expect(out.manifest.checks.dpi_tag).toBe('verified')
        expect(dimensions).toContain(`${width} × ${height}`)
      }
      await check('export', file, format === 'png' ? 'image/png' : 'image/svg+xml')
    }
  })
}

test('transparent PNG preview reveals annotations below both the saved plot and its edited copy', async ({ app, page }, testInfo) => {
  const figures = testInfo.outputPath('figures')
  mkdirSync(figures, { recursive: true })
  makePlot(figures)
  const { baseURL } = await app({ figures })
  const pj = (await (await page.request.get(`${baseURL}/api/projects`)).json()).default
  const query = `?pj=${encodeURIComponent(pj)}`
  const id = 'transparent-parity'
  const plot = {
    type: 'panel', fileId: 'trace.pdf', fileKind: 'pdf', script: 'plot.py', cost: 'light',
    y: pageHeight / 2 - 20, w: 60, h: 40, nativeW: 76.2, nativeH: 50.8, flipV: true,
  }
  const objects = [
    { id: 'below', type: 'shape', shape: 'rect', x: 5, y: 30, w: 140, h: 55, strokePt: 0.5, color: '#ffff00', fill: '#ffff00' },
    { ...plot, id: 'disk', x: pageWidth / 4 - 30, overrides: [] },
    { ...plot, id: 'edited', x: 3 * pageWidth / 4 - 30, overrides: [{ gid: 'axes_0.lines_0', prop: 'color', value: '#00ffff' }] },
  ]
  const put = async (url: string, data: object) => expect((await page.request.put(baseURL + url, { data })).ok()).toBe(true)
  await put(`/api/autosave/${id}${query}`, {
    schema: 3, project: { id, name: 'Lab' }, activeCanvasId: 'c1', createdAt: 1756800000000, updatedAt: 1756800000000,
    canvases: [{ id: 'c1', name: 'Lab', page: { w: pageWidth, h: pageHeight }, objects, guides: [] }],
  })
  await put(`/api/layout-session/last${query}`, { doc_id: id, name: 'Lab' })
  await put('/api/preferences/export-defaults', { formats: ['png'], dpi: '127', withProof: false, strictInspection: false })
  await page.goto(`${baseURL}/${query}`)
  const paper = page.locator('[data-page-sheet]')
  await expect(paper).toBeVisible({ timeout: 30_000 })
  const points = [0.25, 0.75].flatMap(x => [[x, 0.5 - 10 / pageHeight], [x, 0.5]])
  const expected = (background: number[]) => [[1, 0, 0], background, [0, 1, 1], background]
  const white = expected([1, 1, 1])
  const yellow = expected([1, 1, 0])
  const colors = async (bytes: Buffer) => (await sample(page, bytes, points)).colors
  await expect.poll(async () => colors(await paper.screenshot({ animations: 'disabled' })), { timeout: 60_000 }).toEqual(white)
  await page.keyboard.press('ControlOrMeta+e')
  const dialog = page.locator('[data-dialog="export"]')
  const preview = dialog.locator('[data-export-preview-stage] [data-canvas-thumb]')
  const readPreview = async () => colors(await preview.screenshot({ animations: 'disabled' }))
  const toggle = dialog.getByRole('switch', { name: /透明背景|transparent/i })
  await expect.poll(readPreview, { timeout: 30_000 }).toEqual(white)
  // The yellow layer remains visible when the plots are absent. Do not present that as the finished preview.
  const status = dialog.locator('[data-export-preview-status]')
  const previewRoute = (url: URL) => url.pathname === '/api/change-plans/layout-preview'
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  let waiting = 0
  let submitted = 0
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/export/start' && request.method() === 'POST') submitted++
  })
  await page.route(previewRoute, async route => {
    waiting++
    await gate
    await route.fulfill({ status: 503, json: { error: 'render busy' } })
  })
  try {
    await toggle.click()
    await expect.poll(() => waiting).toBeGreaterThanOrEqual(2)
    await expect(status).toHaveAttribute('data-export-preview-status', 'loading')
  } finally {
    release()
  }
  await expect(status).toHaveAttribute('data-export-preview-status', 'incomplete')
  await page.unroute(previewRoute)
  await dialog.locator('[data-export-preview-retry]').click()
  await expect.poll(readPreview, { timeout: 60_000 }).toEqual(yellow)
  await expect(status).toHaveCount(0)
  expect(submitted).toBe(0)
  const started = page.waitForResponse(r => new URL(r.url()).pathname === '/api/export/start' && r.request().method() === 'POST')
  await dialog.locator('[data-export-start]').click()
  const job = await (await started).json()
  await expect(dialog.locator('[data-export-result]')).toBeVisible({ timeout: 120_000 })
  const result = await (await page.request.get(`${baseURL}/api/export/state${query}&job_id=${encodeURIComponent(job.job_id)}`)).json()
  expect(result.status).toBe('done')
  const out = result.outputs.find((o: { format: string }) => o.format === 'png')
  expect(out?.status).toBe('done')
  expect(await colors(readFileSync(path.join(job.export_dir, out.name)))).toEqual(yellow)
})

test('a camera photo cropped on all four sides after flipping and rotating survives redo and reopen', async ({ app, page }, testInfo) => {
  const figures = testInfo.outputPath('figures')
  mkdirSync(figures, { recursive: true })
  const fileId = 'camera.jpg'
  writeFileSync(path.join(figures, fileId), await makeImage(page, fileId))
  const { baseURL } = await app({ figures })
  const pj = (await (await page.request.get(baseURL + '/api/projects')).json()).default
  const query = '?pj=' + encodeURIComponent(pj)
  const panels = (await (await page.request.get(baseURL + '/api/panels' + query)).json()).panels
  const info = panels.find((p: { id: string }) => p.id === fileId)
  expect(info).toMatchObject({ px_w: 360, px_h: 240 })
  // Start with an untouched photo and a smaller copy. All edits below are real UI gestures.
  const photo = {
    id: 'lab', type: 'panel', fileKind: 'raster', fileId, x: 36, y: 30, w: 90, h: 60,
    nativeW: info.native_w_mm, nativeH: info.native_h_mm, pxW: 360, pxH: 240, overrides: [], figureFrame: 1,
  }
  const objects = [photo, { ...photo, id: 'copy', x: 6, y: 6, w: 27, h: 18 }]
  const id = 'crop-reopen'
  const saved = '/api/autosave/' + id + query
  const put = async (url: string, data: object) => expect((await page.request.put(baseURL + url, { data })).ok()).toBe(true)
  await put(saved, {
    schema: 3, project: { id, name: 'Lab' }, activeCanvasId: 'c1', createdAt: 1756800000000, updatedAt: 1756800000000,
    canvases: [{ id: 'c1', name: 'Lab', page: { w: pageWidth, h: pageHeight }, objects, guides: [] }],
  })
  await put('/api/layout-session/last' + query, { doc_id: id, name: 'Lab' })
  await put('/api/preferences/export-defaults', { formats: ['png'], dpi: '127', withProof: false, strictInspection: false })
  await page.setViewportSize({ width: 1500, height: 960 })
  await page.goto(baseURL + '/' + query)
  const paper = page.locator('[data-page-sheet]')
  const target = page.locator('[data-object-id="lab"]')
  const ready = async () => {
    await expect(paper).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-view-tweening]')).toHaveCount(0)
    for (const id of ['lab', 'copy']) {
      await expect.poll(() => page.locator('[data-object-id="' + id + '"] img')
        .evaluateAll(images => images.some(img => (img as HTMLImageElement).naturalWidth > 0))).toBe(true)
    }
  }
  await ready()
  await target.click()
  const more = page.locator('[data-panel-more]')
  if ((await more.getAttribute('aria-expanded')) !== 'true') await more.click()
  await page.locator('[data-panel-flip="h"]').click()
  const rotation = page.locator('[data-inspector-panel] input:is([aria-label="旋转"],[aria-label="Rotation"]):enabled')
  await rotation.fill('90')
  await rotation.press('Enter')
  await expect.poll(async () => {
    const box = (await target.boundingBox())!
    return box.height / box.width
  }).toBeCloseTo(1.5, 1)
  const before = (await target.boundingBox())!
  await page.locator('[data-crop-toggle]').click()
  await dragCrop(page, 'se', -before.width / 12, -before.height / 6)
  await dragCrop(page, 'nw', before.width / 4, before.height / 6)
  await page.locator('[data-crop-action="done"]').click()
  const width = async () => (await target.boundingBox())!.width / before.width
  await expect.poll(width).toBeCloseTo(2 / 3, 1)
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(width).toBeCloseTo(11 / 12, 1)
  await page.keyboard.press('ControlOrMeta+Shift+z')
  await expect.poll(width).toBeCloseTo(2 / 3, 1)
  await paper.click({ position: { x: 7, y: 7 } })

  // Remaining rectangle is x=66..106, y=30..90 mm. Probe all four corners, the four
  // removed strips and a red patch in the untouched copy, independently of the saved crop.
  const points = [[70, 36], [91, 48], [70, 84], [101, 84], [63, 55], [109, 65], [78, 26], [78, 94], [13, 11]]
    .map(([x, y]) => [x / pageWidth, y / pageHeight])
  const check = async (bytes: Buffer) => expect((await sample(page, bytes, points)).colors).toEqual([
    [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 0], [1, 1, 1], [1, 1, 1], [1, 1, 1], [1, 1, 1], [1, 0, 0],
  ])
  await check(await paper.screenshot({ animations: 'disabled' }))
  await expect.poll(async () => {
    const doc = await (await page.request.get(baseURL + saved)).json()
    const p = doc.canvases[0].objects.find((o: { id: string }) => o.id === 'lab')
    return p.rotation === 90 && p.flipH === true && p.crop?.w < 0.7 && p.crop?.h < 0.7
  }).toBe(true)
  await page.reload()
  await ready()
  await check(await paper.screenshot({ animations: 'disabled' }))
  await page.keyboard.press('ControlOrMeta+e')
  const dialog = page.locator('[data-dialog="export"]')
  const preview = dialog.locator('[data-export-preview-stage] [data-canvas-thumb]')
  await expect(preview.locator('[data-thumb-panel]')).toHaveCount(2)
  await expect(dialog.locator('[data-export-preview-status]')).toHaveCount(0)
  await check(await preview.screenshot({ animations: 'disabled' }))
  const started = page.waitForResponse(r => new URL(r.url()).pathname === '/api/export/start' && r.request().method() === 'POST')
  await dialog.locator('[data-export-start]').click()
  const job = await (await started).json()
  await expect(dialog.locator('[data-export-result]')).toBeVisible({ timeout: 120_000 })
  const result = await (await page.request.get(baseURL + '/api/export/state' + query + '&job_id=' + encodeURIComponent(job.job_id))).json()
  const out = result.outputs.find((o: { format: string }) => o.format === 'png')
  expect(out?.status).toBe('done')
  await check(readFileSync(path.join(job.export_dir, out.name)))
})
