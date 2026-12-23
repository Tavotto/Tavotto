/**
 * 单图编辑里 Type 3 的 PDF 原件：进入后后台用脚本重画；引擎环境缺中文字体时保留原件（体验报告 v3.1 2A）。
 * 2026-12-11：画布上不再有「原文件使用 Type 3 字体」角标（Type 3 / 缺字 / 保留原件三种都没有），也不因选中去问字体事实；转换只在用户进图内编辑时静默发生。
 *
 * 夹具：脚本在「作者机器」（`TV_ORIGINAL_AUTHOR=1`，随包 Noto 中文字体）上存出 Type 3 的 PDF 原件，字形全对；
 * 被测应用里的引擎环境两种——正常（有中文回退链）与 `TAVOTTO_CJK_FALLBACK=0`（一张中文字体都没有）。
 * 真浏览器、真后端、真 matplotlib。截图存 TAVOTTO_E2E_SHOTS（给了才存）。
 */
import { expect, type Page, type Route } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { liveElementBox, startApp, test, waitForDocumentReady, type RunningApp } from './fixtures'

const REPO = path.resolve(import.meta.dirname, '..', '..')
const NOTO = path.join(REPO, 'src', 'tavotto', 'resources', 'fonts', 'noto', 'NotoSansSC-Regular.otf')
const SHOTS = process.env.TAVOTTO_E2E_SHOTS

const SCRIPT = `import os
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm


def main():
    if os.environ.get("TV_ORIGINAL_AUTHOR"):
        fm.fontManager.addfont(${JSON.stringify(NOTO)})
        plt.rcParams.update({"font.family": "Noto Sans SC"})
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [0, 1, 0])
    ax.set_xlabel("时间 (h)")
    ax.set_ylabel("浓度")
    ax.set_title("动力学")
    fig.savefig("Kin.pdf")
`

function library(): string {
  const dir = path.join(mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-font-')), 'figures')
  mkdirSync(dir, { recursive: true })
  writeFileSync(path.join(dir, 'kin.py'), SCRIPT, 'utf8')
  writeFileSync(
    path.join(dir, 'tavotto_registry.json'),
    JSON.stringify({ version: 1, scripts: { 'kin.py': { entry: 'main', cost: 'light', notes: '', stems: ['Kin'] } } }),
    'utf8',
  )
  const py = process.env.TAVOTTO_WORKER_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
  execFileSync(py, ['-c', 'import kin; kin.main()'], {
    cwd: dir,
    env: { ...process.env, MPLBACKEND: 'Agg', TV_ORIGINAL_AUTHOR: '1' },
    timeout: 120_000,
  })
  return dir
}

const CARD = '[data-card^="Kin."]'
const OBJECT = '[data-canvas-stage] [data-object-id]'
const REDRAWN = '已使用脚本重新生成此图，字体已符合出版要求。'
/** 状态行（可见的那一份；屏幕阅读器的 sr-only 播报是另一个节点） */

async function shot(page: Page, name: string) {
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true })
    await page.screenshot({ path: path.join(SHOTS, `${name}.png`) })
  }
}

interface Trial { frame: boolean; missing: string[]; cjk: string[] }

/** 记下每一次 /api/engine/render 的回答：是不是那条「按脚本图幅重画」的试画、manifest 里的缺字与汉字由谁画 */
function watchRenders(page: Page): Trial[] {
  const seen: Trial[] = []
  page.on('response', async (res) => {
    if (!res.url().includes('/api/engine/render')) return
    const body = (res.request().postData() ?? '')
    const json = await res.json().catch(() => null)
    const els: Array<{ glyphs_missing?: string[]; cjk_family?: string }> = json?.manifest?.elements ?? []
    seen.push({
      frame: body.includes('savefig'),
      missing: els.flatMap((e) => e.glyphs_missing ?? []),
      cjk: [...new Set(els.map((e) => e.cjk_family).filter((f): f is string => !!f))],
    })
  })
  return seen
}

/** 面板此刻在画布上用什么显示：磁盘原件（/api/render 的 <img>）还是引擎产物（内联 SVG / blob 位图） */
async function displaySource(page: Page) {
  return page.evaluate(() => {
    const host = document.querySelector('[data-canvas-stage] [data-object-id]')
    const img = host?.querySelector('img')
    return {
      img: img ? (img.getAttribute('src') ?? '').replace(/\?.*$/, '').replace(/^blob:.*/, 'blob:') : null,
      svg: !!host?.querySelector('svg'),
    }
  })
}

async function openProject(app: RunningApp, page: Page) {
  await page.goto(app.baseURL)
  await waitForDocumentReady(page)
  await expect(page.locator(CARD)).toHaveCount(1, { timeout: 30_000 })
}

test.describe('正常环境（有中文回退链）', () => {
  let app: RunningApp
  test.beforeAll(async () => {
    app = await startApp({ figures: library() })
  })
  test.afterAll(async () => app?.stop())

  test('打开项目不重画；双击进单图编辑后自动重画，⌘Z 撤掉加图、重做一起回来', async ({ page }) => {
    const trials = watchRenders(page)
    const renders: string[] = []
    const factsRequests: string[] = []
    page.on('request', (r) => {
      if (r.url().includes('/api/engine/render')) renders.push(r.postData() ?? '')
      if (r.url().includes('/api/panel-font-facts')) factsRequests.push(r.url())
    })
    await openProject(app, page)
    expect(renders, '打开项目零执行').toHaveLength(0)
    expect(factsRequests, '打开项目不问字体事实').toHaveLength(0)
    await page.locator(CARD).dblclick()
    await expect(page.locator(OBJECT)).toBeAttached({ timeout: 30_000 })
    await expect(page.getByText(REDRAWN).last()).toBeVisible({ timeout: 90_000 })
    await shot(page, 'normal-redrawn')
    const trial = trials.find((t) => t.frame)
    console.log('[2a] normal trial', JSON.stringify(trial), 'display', JSON.stringify(await displaySource(page)))
    expect(trial?.missing, '正常环境：重画的 manifest 不缺字').toEqual([])
    // 重画的那一次试画带着 figure.frame = savefig
    expect(renders.some((b) => b.includes('"prop":"frame"') && b.includes('savefig'))).toBe(true)
    // 重画那条 figure.frame 覆盖不是用户改的：属性页不出现「N 项已修改」，也没有恢复胶囊（否则「改图里的内容」那一行被挤窄、
    // 用户什么都没动却看到「已修改」；layout-timeline 里「控件不挪动」的两条用例原先就是这样红的）
    await expect(page.locator('[data-inspector-panel] [data-override-badge], [data-inspector-panel] [data-restore-menu]')).toHaveCount(0)
    // 退出图内编辑：已经是脚本重画的图，角标消失、没有重画按钮
    await page.keyboard.press('Escape')
    await page.locator(OBJECT).click()
    await expect(page.locator('[data-inspector-panel] [data-override-badge], [data-inspector-panel] [data-restore-menu]')).toHaveCount(0)
    await expect(page.locator('[data-panel-badge]')).toHaveCount(0)
    await expect(page.locator('[data-badge-redraw]')).toHaveCount(0)
    await shot(page, 'normal-after-exit')
    // 重画并在「双击加图」那一步里（#2736，维护者 2026-12-10 选 A）：⌘Z 一次撤掉的是加图（连重画一起），不是先撤重画
    await page.keyboard.press('ControlOrMeta+z')
    await expect(page.locator(OBJECT)).toHaveCount(0, { timeout: 30_000 })
    // 重做：图和重画一起回来，仍是脚本重画的图（没有原件角标）
    await page.keyboard.press('ControlOrMeta+Shift+z')
    await expect(page.locator(OBJECT)).toHaveCount(1, { timeout: 30_000 })
    await page.locator(OBJECT).click()
    await expect(page.locator('[data-panel-badge]')).toHaveCount(0)
    await expect(page.locator('[data-badge-redraw]')).toHaveCount(0)
    await shot(page, 'normal-undo-redo')
  })

  test('状态行「撤销」回原件：只去掉重画，图留在画布上', async ({ page }) => {
    await openProject(app, page)
    await page.locator(CARD).dblclick()
    await expect(page.locator(OBJECT)).toBeAttached({ timeout: 30_000 })
    await expect(page.getByText(REDRAWN).last()).toBeVisible({ timeout: 90_000 })
    await page.getByRole('button', { name: '撤销', exact: true }).last().click()
    await page.keyboard.press('Escape')
    await page.locator(OBJECT).click()
    await expect(page.locator(OBJECT)).toHaveCount(1)
    // 回到原件之后也没有角标（不再提示 Type 3，也不给重画按钮）
    await expect(page.locator('[data-panel-badge]')).toHaveCount(0)
    await expect(page.locator('[data-badge-redraw]')).toHaveCount(0)
  })
})

test.describe('自动重画落地前后的点击（#2736）', () => {
  let app: RunningApp
  test.beforeAll(async () => {
    app = await startApp({ figures: library() })
  })
  test.afterAll(async () => app?.stop())

  test('自动重画前后都可立即点曲线，字号定稿期间的点击也不落空', async ({ page }) => {
    const held: Route[] = []
    await page.route('**/api/engine/render*', async (route) => {
      const { patches } = route.request().postDataJSON()
      if (patches?.some((p: { prop: string }) => p.prop === 'frame')) held.push(route)
      else await route.fallback()
    })
    const midpoint = () => page.evaluate(() => {
      const svg = document.querySelector('[data-element-svg] svg')
      const lines = [...(svg?.querySelectorAll('g[id]') ?? [])].filter((n) => /\.lines_\d+$/.test(n.id))
      if (lines.length !== 1) return null
      const [g] = lines
      const path = g?.querySelector('path') as SVGPathElement | null
      const ctm = path?.getScreenCTM()
      if (!g || !path || !ctm) return null
      const p = path.getPointAtLength(path.getTotalLength() / 2)
      return { gid: g.id, x: p.x * ctm.a + p.y * ctm.c + ctm.e, y: p.x * ctm.b + p.y * ctm.d + ctm.f }
    })
    const selected = async (gid: string, prop: 'linewidth' | 'text') => {
      const field = page.locator(`[data-inspector-panel] [data-prop="${prop}"][data-gid="${gid}"]`)
      await expect(field).toHaveCount(1, { timeout: 15_000 })
      await expect(field).toBeVisible({ timeout: 15_000 })
    }
    const ready = page.locator('[data-authority="ready"]')
    await openProject(app, page)
    await page.locator(CARD).dblclick()
    await expect(page.locator(OBJECT)).toBeAttached({ timeout: 30_000 })
    // 阻塞后台转换，直接点击首图。回包前就应有属性，提交后选区不变。
    await expect.poll(() => held.length, { timeout: 90_000 }).toBe(1)
    expect(held[0].request().postDataJSON().include_figure_execution).toBe(true)
    await expect(ready).toHaveCount(1)
    const first = await midpoint()
    expect(first).not.toBeNull()
    await page.mouse.click(first!.x, first!.y)
    await selected(first!.gid, 'linewidth')
    await held.shift()!.continue()
    await expect(page.getByText(REDRAWN).last()).toBeVisible({ timeout: 90_000 })
    await expect(ready).toHaveCount(1)
    await selected(first!.gid, 'linewidth')
    expect(held).toHaveLength(0)

    // #2736 的补选仍要覆盖。用户确实改变字号时，新几何尚未到达。
    const title = await liveElementBox(page, 'axes_0.title')
    await page.mouse.click(title.x + title.width / 2, title.y + title.height / 2)
    await selected('axes_0.title', 'text')
    const input = page.locator('[data-inspector-prop="fontsize"]')
    await input.fill('16')
    await input.press('Enter')
    await expect.poll(() => held.length, { timeout: 30_000 }).toBe(1)
    expect(held[0].request().postDataJSON().patches).toContainEqual(
      expect.objectContaining({ gid: 'axes_0.title', prop: 'fontsize', value: 16 }),
    )
    await expect(page.locator('[data-authority="syncing"]')).toHaveCount(1)
    const hit = await midpoint()
    expect(hit, '等待新图时仍应能从画布算出曲线上的点').not.toBeNull()
    await page.mouse.click(hit!.x, hit!.y)
    await held.shift()!.continue()
    await expect(ready).toHaveCount(1, { timeout: 30_000 })
    await selected(hit!.gid, 'linewidth')
    expect(held).toHaveLength(0)
  })
})

test.describe('缺中文字体的环境（TAVOTTO_CJK_FALLBACK=0）', () => {
  let app: RunningApp
  test.beforeAll(async () => {
    app = await startApp({ figures: library(), env: { TAVOTTO_CJK_FALLBACK: '0' } })
  })
  test.afterAll(async () => app?.stop())

  test('进单图编辑不提交重画，保留原件；退出后画布仍是原件、没有任何角标', async ({ page }) => {
    const trials = watchRenders(page)
    await openProject(app, page)
    await page.locator(CARD).dblclick()
    await expect(page.locator(OBJECT)).toBeAttached({ timeout: 30_000 })
    // 试画是后台跑的：等到它的回答（manifest 报缺字）再下结论
    await expect.poll(() => trials.find((t) => t.frame), { timeout: 120_000 }).toBeTruthy()
    const trial = trials.find((t) => t.frame)!
    console.log('[2a] missing trial', JSON.stringify(trial))
    expect(trial.missing.length, '缺字环境：重画的 manifest 报缺字').toBeGreaterThan(0)
    await page.waitForTimeout(1_500)
    await expect(page.getByText(REDRAWN)).toHaveCount(0)
    await shot(page, 'missing-editing')
    // 退出图内编辑：画布显示的是磁盘原件，静默保留——没有角标、没有重画按钮
    await page.keyboard.press('Escape')
    await page.locator(OBJECT).click()
    console.log('[2a] missing display', JSON.stringify(await displaySource(page)))
    await expect(page.locator('[data-panel-badge]')).toHaveCount(0)
    await expect(page.locator('[data-badge-redraw]')).toHaveCount(0)
    // 再进一次编辑也不重跑那段必败的重画（同一份文件同一项目代际只试一次）
    const before = trials.filter((t) => t.frame).length
    await page.locator(OBJECT).dblclick()
    await page.waitForTimeout(1_500)
    expect(trials.filter((t) => t.frame).length, '缺字有定论后不重复试画').toBe(before)
    await shot(page, 'missing-no-badge')
  })
})
