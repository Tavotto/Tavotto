import { readdirSync, readFileSync } from 'node:fs'
import path from 'node:path'
import type { Locator, Page, Route } from '@playwright/test'
import { addSecondFigure, expect, test } from './fixtures'

const DIAGNOSTICS = /\/api\/diagnostics(?:\?|$)/
const developerButton = (page: Page) => page.locator('[data-diagnostics-dev] > div > button')

/** 回包夹在真实按下 / 松开之间；检查按钮几何与原生 click，不用等待 loaded 避开竞态。 */
async function clickAcrossUpdate(page: Page, button: Locator, update: () => Promise<void>) {
  await expect(button).toHaveCount(1)
  const wasOpen = await button.getAttribute('aria-expanded')
  expect(['true', 'false']).toContain(wasOpen)
  await button.click({ trial: true })
  await page.locator('[data-dialog]:has([data-settings-shell])').evaluate(async (root) => {
    const finite = root.getAnimations({ subtree: true }).filter((a) =>
      Number.isFinite(a.effect?.getComputedTiming().iterations ?? Infinity),
    )
    await Promise.all(finite.map((a) => a.finished.catch(() => undefined)))
  })
  const before = (await button.boundingBox())!
  await page.mouse.move(before.x + before.width / 2, before.y + before.height / 2)
  await page.mouse.down()
  let after: Awaited<ReturnType<Locator['boundingBox']>> = null
  try {
    await update()
    await page.evaluate(() => new Promise<void>((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
    ))
    after = await button.boundingBox()
  } finally {
    await page.mouse.up()
  }
  expect.soft(after, '异步诊断结果不应挪动正在按的入口').toEqual(before)
  await expect(button, '松手后的原生 click 必须切换开发者区').toHaveAttribute('aria-expanded', String(wasOpen !== 'true'))
}

/**
 * 性能探针（ADR 0075）：**真浏览器里**走一遍用户会走的整条路。
 *
 * jsdom 没有真实的帧：rAF 间隔、「渲染结束后的第一个任务」（MessageChannel）
 * 在那里都量不到，单测只能验记账逻辑。这条用例验的是 jsdom 验不了的三件事：
 *
 *   1. 帧行的「主线程渲染」列在真浏览器里**真的有值**（量渲染的那一招生效了）；
 *   2. 自动测试按两轮（m1 / m3）跑完，拖动期间与之后**一次后端渲染都不发**、
 *      被拖元素的 transform 原样复原——它跑在用户的真实文档上，不许留下改动；
 *   3. 「完成并保存」交出的文件是 `tavotto-perf-probe/1`、只有数字（不含文件名），
 *      并且经后端写进了数据目录（桌面壳里浏览器式下载会被取消）。
 */
test('性能探针：录制真实拖动 + 自动测试 + 保存报告', async ({ app, page }) => {
  test.setTimeout(180_000)
  const a = await app()
  const renders: string[] = []
  page.on('request', (req) => {
    if (req.url().includes('/api/engine/render')) renders.push(req.url())
  })

  await page.goto(a.baseURL)
  await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
  const svgWrap = page.locator('[data-element-svg]').first()
  await expect(svgWrap.locator('svg')).toBeVisible({ timeout: 60_000 })
  await page.waitForTimeout(1500)

  // 设置 → 帮助与诊断 → 开发者选项（折叠）→ 记录拖动性能 → 开始：设置关掉、探针面板挂出来
  const held: Route[] = []
  await page.route(DIAGNOSTICS, (route) => { held.push(route) })
  await page.locator('[data-rail="settings"]').click()
  await page.locator('[data-section="diagnostics"]').click()
  await expect.poll(() => held.length).toBe(1)
  await expect(page.locator('[data-diagnostics-loading]')).toBeVisible()
  await clickAcrossUpdate(page, developerButton(page), async () => {
    await held[0].continue()
    await expect(page.locator('[data-diagnostics-summary]')).toHaveCount(1)
  })
  await page.locator('[data-perf-probe-start]').click()
  const hud = page.locator('[data-perf-probe]')
  await expect(hud).toHaveAttribute('data-phase', 'recording')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  // 空闲基线：探针在第一次拖动之前采这台机器空转时的帧
  await page.waitForTimeout(1200)

  // 取 y 轴标签优先：单图编辑里图被选中、取景放大铺满舞台，标题 / x 轴标签正好落在选择框上下边中点的手柄旁，
  // 点下去命中手柄而不是元素（选点 → 自动测试起不来）。y 轴标签离左边中点手柄远
  const target = await page.evaluate(() => {
    const svg = document.querySelector('[data-element-svg] svg')
    for (const id of ['axes_0.ylabel', 'axes_0.xlabel', 'axes_0.title']) {
      const n = svg?.querySelector(`[id="${id}"]`)
      if (!n) continue
      const r = (n as SVGGraphicsElement).getBoundingClientRect()
      if (r.width > 2 && r.height > 2) {
        return { id, x: r.x + r.width / 2, y: r.y + r.height / 2, transform: n.getAttribute('transform') }
      }
    }
    return null
  })
  expect(target, '图里应当至少有一个可拖的文字元素').not.toBeNull()

  // 一次真实拖动并松手：会写 override、发一次定稿渲染——松手链路（ADR 0075）要量的就是它
  await page.mouse.move(target!.x, target!.y)
  await page.mouse.down()
  for (let i = 1; i <= 20; i++) await page.mouse.move(target!.x + i, target!.y + i * 0.5)
  await page.mouse.up()
  await expect.poll(() => renders.length, { timeout: 30_000 }).toBeGreaterThanOrEqual(1)
  // 等新 SVG 换进 DOM、再过两帧（swap_frames 要两帧才记满）
  await page.waitForTimeout(1500)
  const moved = await page.evaluate(() => {
    const svg = document.querySelector('[data-element-svg] svg')
    for (const id of ['axes_0.ylabel', 'axes_0.xlabel', 'axes_0.title']) {
      const n = svg?.querySelector(`[id="${id}"]`)
      if (!n) continue
      const r = (n as SVGGraphicsElement).getBoundingClientRect()
      if (r.width > 2 && r.height > 2) return { x: r.x + r.width / 2, y: r.y + r.height / 2, transform: n.getAttribute('transform') }
    }
    return null
  })
  // 挪过之后的位置与 transform 才是自动测试的起点
  target!.x = moved!.x
  target!.y = moved!.y
  target!.transform = moved!.transform

  // 自动测试：选点 → 两轮合成拖动 → 回到录制态
  renders.length = 0
  await hud.locator('[data-perf-action="runTest"]').click()
  await expect(hud).toHaveAttribute('data-phase', 'picking')
  await page.mouse.click(target!.x, target!.y)
  await expect(hud).toHaveAttribute('data-phase', 'running', { timeout: 5_000 })
  await expect(hud).toHaveAttribute('data-phase', 'recording', { timeout: 30_000 })
  await page.waitForTimeout(800)
  expect(renders, `自动测试不许惊动后端，实际 ${renders.length} 次`).toHaveLength(0)
  const after = await page.evaluate(
    (id) => document.querySelector(`[data-element-svg] [id="${id}"]`)?.getAttribute('transform') ?? null,
    target!.id,
  )
  expect(after, '自动测试结束后被拖元素的 transform 必须复原').toBe(target!.transform)

  // 普通点击动作：进多图排版（第二张图进来）后打开预设面板，真实插入科学符号。
  // 同一份探针报告必须同时含拖动片段与符号动作，互不污染；无须新增独立 App 启动。
  await addSecondFigure(page)
  await expect(page.locator('[data-canvas-toolbar]')).toBeVisible()
  await page.locator('[data-tool-menu="annotate"]').click()
  await page.getByRole('menuitem', { name: /科研预设与符号/ }).click()
  const beforeSymbol = await page.locator('[data-canvas-stage] [data-object-id]').count()
  await page.locator('[data-dialog="presets"]').getByRole('button', { name: /插入符号 μm/ }).click()
  await expect.poll(() => page.locator('[data-canvas-stage] [data-object-id]').count()).toBe(beforeSymbol + 1)
  // 真浏览器里需要让 perfAction 的双 rAF 回调真正完成，不能用 jsdom 假帧代表。
  await page.evaluate(() => new Promise<void>((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()))
  }))

  // 保存：浏览器模式另给一份下载
  const dl = page.waitForEvent('download')
  await hud.locator('[data-perf-action="finish"]').click()
  const file = await (await dl).path()
  await expect(hud).toHaveAttribute('data-phase', 'done')
  // 同一份也经后端写进了数据目录：桌面壳里 <a download> 会被取消，那才是用户拿得到的那份
  const saved = readdirSync(path.join(a.dataDir, 'perf-reports'))
  expect(saved).toHaveLength(1)
  expect(readFileSync(path.join(a.dataDir, 'perf-reports', saved[0]), 'utf8')).toBe(
    readFileSync(file!, 'utf8'),
  )
  const raw = readFileSync(file!, 'utf8')
  const report = JSON.parse(raw)
  expect(report.schema).toBe('tavotto-perf-probe/1')
  expect(raw).not.toContain('Fig1_kinetics')
  // 动作报告的隐私契约：symbol 本文、文件名、对象 id 均不得进入动作记录。
  const symbolActions = report.actions.filter((a: { kind: string }) => a.kind === 'symbol.insert')
  expect(symbolActions).toHaveLength(1)
  const sym = symbolActions[0] as {
    kind: string
    sync_ms: number
    two_raf_ms: number | null
    phases: Record<string, number>
    ok: boolean
  }
  expect(sym.ok).toBe(true)
  expect(sym.sync_ms).toBeGreaterThanOrEqual(0)
  expect(sym.two_raf_ms).not.toBeNull()
  expect(Object.keys(sym.phases).sort()).toEqual(['document.commit', 'selection.update', 'ui.status'])
  expect(JSON.stringify(symbolActions)).not.toContain('μm')

  const synth = report.segments.filter((s: { source: string }) => s.source === 'synthetic')
  const labels = synth.map((s: { label: string }) => s.label)
  expect(labels).toEqual(expect.arrayContaining(['m1', 'm3']))
  for (const s of synth) {
    expect(s.kind).toBe('element')
    // 判的是「这一段真的跑满了约 3 秒」：合成拖动按**时间**跑（synthetic.ts 的 durationMs），不按帧数。
    // 以前判帧数 > 60，等于判「这台机器每秒至少 20 帧」——CI 的 Windows WebKit 只有 17–20 fps，
    // 2026-09-24 在合并队列里以 58 / 50 帧连红两次（同一代码在 PR head 上 ≥ 61 帧过），量的是调度抖动
    const durMs = s.frames.reduce((sum: number, f: (number | null)[]) => sum + (f[0] ?? 0), 0)
    console.log(`[e2e 探针] ${s.label}: ${s.frames.length} 帧 / ${Math.round(durMs)}ms`)
    expect(durMs, `${s.label} 应当跑满约 3 秒`).toBeGreaterThan(2500)
    expect(s.frames.length, `${s.label} 至少要采到帧`).toBeGreaterThan(10)
    // 主线程渲染列：真浏览器里 MessageChannel 在渲染之后到达，绝大多数帧有值
    const withRender = s.frames.filter((f: (number | null)[]) => typeof f[1] === 'number').length
    expect(withRender / s.frames.length).toBeGreaterThan(0.8)
    expect(s.spans['raf.preview_write']?.count ?? 0).toBeGreaterThan(0)
  }
  // 松手链路：真实拖动松手后的那次渲染，四个时刻、后端的 server_ms、换图后两帧都在
  const r0 = report.renders.find((r: { ok: boolean | null; painted: number | null }) => r.ok && r.painted != null)
  expect(r0, '松手后的定稿渲染应当有完整时间线').toBeTruthy()
  expect(r0.request).toBeLessThan(r0.response)
  expect(r0.response).toBeLessThanOrEqual(r0.applied)
  expect(r0.applied).toBeLessThanOrEqual(r0.painted)
  expect(r0.timings.server_ms, '后端应当报 server_ms').toBeGreaterThan(0)
  expect(r0.swap_frames).toHaveLength(2)
  const m3 = synth.find((s: { label: string }) => s.label === 'm3')
  const mpf = m3.moves / m3.frames.length
  expect(mpf, 'm3 每帧应当约有 3 个 pointermove').toBeGreaterThan(2)
  console.log(`[e2e 性能探针] 报告 ${raw.length} 字节 · 片段 ${report.segments.length} · m3 每帧 ${mpf.toFixed(1)} 个 move`)
  if (process.env.TAVOTTO_PERF_REPORT_OUT) {
    const { writeFileSync } = await import('node:fs')
    writeFileSync(process.env.TAVOTTO_PERF_REPORT_OUT, raw)
  }
})

// 失败原因与晚到的环境恢复卡也会改变高度；中英文都用协议回包，不改前端 store。
for (const locale of ['zh-CN', 'en-US']) {
  test(`诊断入口在失败 / 环境回包 / 重新获取时不丢点击 (${locale})`, async ({ app, page }) => {
    await page.addInitScript((value) => localStorage.setItem('tavotto.locale', value), locale)
    const diagnostics: Route[] = []
    const environments: Route[] = []
    const missingEnvironment = {
      ok: false, python: null, source: 'unknown', matplotlib: null, managed: false,
      bundled: false, runtime: { expected: true }, state: 'idle', code: 'bundled_runtime_missing',
    }
    let releaseEnvironment = false
    await page.route(DIAGNOSTICS, (route) => { diagnostics.push(route) })
    await page.route(/\/api\/engine\/environment(?:\?|$)/, async (route) => {
      if (releaseEnvironment) await route.fulfill({ json: missingEnvironment })
      else environments.push(route)
    })
    const a = await app()
    await page.goto(a.baseURL)
    await page.locator('[data-rail="settings"]').click()
    await page.locator('[data-section="diagnostics"]').click()
    await expect.poll(() => diagnostics.length).toBe(1)
    await expect(page.locator('[data-diagnostics-loading]')).toBeVisible()
    const button = developerButton(page)
    const failures = page.locator('[data-diagnostics-failures]')
    await clickAcrossUpdate(page, button, async () => {
      await diagnostics[0].fulfill({ json: { checks: [
        { id: 'matplotlib', ok: false, label: 'matplotlib', detail: 'diagnostic-test-import-failed' },
        { id: 'registry_conflicts', ok: false, label: 'registry', detail: 'diagnostic-test-registry-conflict' },
      ] } })
      await expect(failures).toBeVisible()
      await expect(failures).toContainText('diagnostic-test-import-failed')
      await expect(failures).toContainText('diagnostic-test-registry-conflict')
    })
    await expect(page.locator('[data-perf-probe-start]')).toBeVisible()
    await button.click()
    await expect(button).toHaveAttribute('aria-expanded', 'false')
    await expect.poll(() => environments.length).toBeGreaterThan(0)
    await clickAcrossUpdate(page, button, async () => {
      releaseEnvironment = true
      await Promise.all(environments.map((route) => route.fulfill({ json: missingEnvironment })))
      await expect(page.locator('[data-diagnostics-page] [data-engine-env-card]')).toBeVisible()
    })
    await expect(failures).toBeVisible()
    await page.locator('[data-diagnostics-refetch]').click()
    await expect.poll(() => diagnostics.length).toBe(2)
    await clickAcrossUpdate(page, button, async () => {
      await diagnostics[1].fulfill({ json: { checks: [
        { id: 'matplotlib', ok: true, label: 'matplotlib', detail: 'diagnostic-test-import-ready' },
      ] } })
      await expect(failures).toHaveCount(0)
      await expect(page.locator('[data-diagnostics-refetch]')).toBeEnabled()
    })
    await expect(page.locator('[data-diagnostics-page] [data-engine-env-card]')).toBeVisible()
    await button.click()
    await expect(page.locator('[data-perf-probe-start]')).toBeVisible()
  })
}
