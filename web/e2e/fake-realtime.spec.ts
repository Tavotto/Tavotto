import { execFileSync } from 'node:child_process'
import { cpSync, mkdtempSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import type { Locator, Page, Route } from '@playwright/test'
import { expect, freePort, test } from './fixtures'
import { reopenSavedFigure, saveFigureAfter } from './reopenSavedFigure'

// 这里量的是「位移严格等于鼠标位移 Δs」（独立模型）。图内拖动吸附（#575）会有意把落点
// 拽到别的元素的对齐线上，与这把尺子正交——吸附自己的行为由 #575 的用例看护。所以本文件
// 一律在关掉吸附的画布上量（与用户在画布设置里关掉「吸附」同一个偏好键）。
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    try {
      const key = 'tavotto.ui'
      const saved = JSON.parse(localStorage.getItem(key) || '{}')
      localStorage.setItem(key, JSON.stringify({ ...saved, prefsVersion: 2, snapEnabled: false }))
    } catch {
      /* 存储不可用时照常跑：吸附只在碰到对齐线时才介入 */
    }
  })
})

const REPO_ROOT = path.resolve(import.meta.dirname, '..', '..')

/**
 * 假实时交互：**真浏览器里**跑一遍，量的是真实帧代价与真实等待。
 *
 * jsdom 测得到「拖动期间发了几次请求」「历史压了几条」，但量不到浏览器里
 * 一帧要多久——jsdom 没有布局也没有渲染。这条用例做两件 jsdom 做不到的事：
 *
 *   1. 用真实指针事件拖一个图内元素，确认拖动期间 `/api/engine/render`
 *      **一次都没发**，而 SVG 已经跟着手动了；
 *   2. 从 `window.__MM_PREVIEW_TIMINGS__`（预览计时环）读出首帧耗时与
 *      commit→权威 的真实毫秒数，打进日志——性能声明必须有出处。
 */
test('拖图内元素：预览跟手、拖动期间零后端、松手一次定稿', async ({ app, page }) => {
  const a = await app()
  // 用 request 事件而不是 route 匹配：glob 漏掉查询串会让「零请求」白白通过
  const renders: string[] = []
  page.on('request', (req) => {
    if (req.url().includes('/api/engine/render')) renders.push(req.url())
  })

  await page.goto(a.baseURL)
  // Prompt 09 起，双击素材卡 = 打开这张图（快速编辑工作区），**当场就在图内
  // 编辑态**——不再需要先「加入画布」再点一次「编辑图内元素」。
  // 进图内编辑态 → 画布上换成内联 SVG
  await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
  const svgWrap = page.locator('[data-element-svg]').first()
  await expect(svgWrap.locator('svg')).toBeVisible({ timeout: 60_000 })

  // 等首次渲染安顿下来，再开始数请求
  await page.waitForTimeout(1500)
  renders.length = 0

  // 找一个可拖的图内元素（manifest 里 draggable + anchor 的那类：标题/轴标签/图例）
  const target = await page.evaluate(() => {
    const svg = document.querySelector('[data-element-svg] svg')
    if (!svg) return null
    for (const id of ['axes_0.title', 'axes_0.xlabel', 'axes_0.ylabel']) {
      const n = svg.querySelector(`[id="${id}"]`)
      if (n) {
        const r = (n as SVGGraphicsElement).getBoundingClientRect()
        if (r.width > 2 && r.height > 2) {
          return { id, x: r.x + r.width / 2, y: r.y + r.height / 2, transform: n.getAttribute('transform') }
        }
      }
    }
    return null
  })
  expect(target, '图里应当至少有一个可拖的文字元素').not.toBeNull()

  // 真实指针拖动：一步步走，模拟用户的一串 pointermove
  await page.mouse.move(target!.x, target!.y)
  await page.mouse.down()
  for (let i = 1; i <= 40; i++) {
    await page.mouse.move(target!.x + i * 1.5, target!.y + i * 0.8)
  }

  // 拖动期间：SVG 已经跟着动了，后端一次都没被惊动
  const during = await page.evaluate((id) => {
    const n = document.querySelector(`[data-element-svg] [id="${id}"]`)
    return n?.getAttribute('transform') ?? null
  }, target!.id)
  expect(during, '拖动中 SVG 上应当挂着预览位移').toMatch(/^translate\(/)
  // 原有 transform 不能被盖掉
  if (target!.transform) expect(during).toContain(target!.transform)
  expect(renders, `拖动期间不该有任何 /api/engine/render，实际 ${renders.length} 次`).toHaveLength(0)

  await page.mouse.up()

  // 松手：正好一次权威渲染。两半分开量（issue #321 B 表）：
  //   * 「至少一次」交给轮询——它等的是 pointerup → commit → 请求发出这一段，
  //     原先的固定 3000ms 是零余量判据（同机冷启动引擎往返实测过 10 071ms），
  //     方向是假红；
  //   * 「不多于一次」仍用固定窗，但它不再承担首次到达：首个请求到了之后再
  //     等 1000ms，这个窗抓的是「同一次松手发了两次」，两次会是紧挨着的。
  await expect
    .poll(() => renders.length, { timeout: 30_000, message: '松手后应当发出定稿渲染' })
    .toBeGreaterThanOrEqual(1)
  await page.waitForTimeout(1000)
  expect(renders.length, `松手后应当只有一次定稿渲染，实际 ${renders.length} 次`).toBe(1)

  // 真实计时（预览计时环由 lib/previewTrace.ts 维护）。计时环那一条是权威 SVG
  // **换上画布之后**才写的（svgPreviewStore.reattachPreview → traceAuthority），
  // 请求发出 ≠ 响应到达，所以这里也轮询，不拿上面那 1000ms 顺带赌响应时间。
  const readTimings = () =>
    page.evaluate(() => {
      const w = window as unknown as { __MM_PREVIEW_TIMINGS__?: Record<string, number>[] }
      return w.__MM_PREVIEW_TIMINGS__ ?? []
    })
  await expect
    .poll(async () => (await readTimings()).length, {
      timeout: 60_000,
      message: '权威 SVG 换上画布后应当留下一条预览计时',
    })
    .toBeGreaterThan(0)
  const timings = await readTimings()
  const last = timings.at(-1)
  expect(last, '应当留下一条预览计时').toBeTruthy()
  // 权威渲染到了之后仍然只有那一次：定稿渲染的回包不许再触发第二次渲染
  expect(renders.length, `权威渲染到达后仍应只有一次定稿渲染，实际 ${renders.length} 次`).toBe(1)
  console.log(
    `[e2e 假实时] 首帧 ${last!.preview_first_frame}ms · ` +
      `${last!.preview_frame_count}/${last!.preview_move_count} 帧（rAF 合并）· ` +
      `commit→权威 ${last!.commit_to_authority_ms}ms`,
  )
  expect(last!.preview_frame_count as number).toBeGreaterThan(0)
  // 落地帧数永远不多于 pointermove 次数。**这里不断言「一定合并了」**：
  // Playwright 的 mouse.move 是一次一等，每一步都赶得上自己那一帧，合并率
  // 天然是 0。合并机制本身由 svgPreviewStore.test 的「100 次 move → 1 帧」看护，
  // 真实用户的连续拖动才会出现一帧内多个 move
  expect(last!.preview_move_count as number).toBeGreaterThanOrEqual(
    last!.preview_frame_count as number,
  )
})

/* -------------------------------------------------------------------------- */
/*  QA 2026-09-24 §2（STATE-01 / 02 / 05）：逐帧、取消入口、乱序回包              */
/* -------------------------------------------------------------------------- */
//
// 下面三条补的是上一条量不到的维度：
//   * 逐帧：不是「拖完看一眼」，而是每一帧的 transform 与元素屏幕位置（rAF 采样），
//     一直采到权威 SVG 换上来之后——「松手先弹回原位」只活在那几帧里；
//   * 几何真值由测试侧独立算：预览期间屏幕位置 = 起点 + 鼠标位移（视口 CSS 像素），
//     不调任何生产坐标换算；
//   * 文档一侧从网络上看：拖动中 0 次 `/api/engine/render`、0 次自动保存 PUT；
//     松手后那次渲染与随后的自动保存里恰好一条该元素的 override，且没有预览 transform。

type QaTarget = { id: string; x: number; y: number; transform: string | null }

/**
 * 打开样例图进快速编辑。素材卡认稳定锚点 `data-card`（文件名文案可能同时出现在别处）；快速编辑里
 * 图内编辑宿主 `[data-element-svg]` 是单例——先断言恰好一个再用，不取「第一个匹配」。
 */
async function openKineticsTitle(page: Page, baseURL: string): Promise<QaTarget> {
  await page.goto(baseURL)
  await page.locator('[data-card="Fig1_kinetics.pdf"]').dblclick({ timeout: 30_000 })
  await expectSingleElementSvg(page)
  // 首次渲染与打开文档那次自动保存（1s 防抖）都安顿下来，再开始数
  await page.waitForTimeout(2500)
  const t = await locateGid(page, 'axes_0.title')
  expect(t, '样例图应当有标题').not.toBeNull()
  return t!
}

/** 图内编辑宿主恰好一个，且它的 SVG 已经画出来 */
async function expectSingleElementSvg(page: Page) {
  await expect(page.locator('[data-element-svg]')).toHaveCount(1, { timeout: 60_000 })
  await expect(page.locator('[data-element-svg] > svg')).toBeVisible({ timeout: 60_000 })
}

const locateGid = (page: Page, id: string) =>
  page.evaluate((gid) => {
    const hosts = document.querySelectorAll('[data-element-svg]')
    if (hosts.length !== 1) throw new Error(`图内编辑宿主应恰有一个，实际 ${hosts.length}`)
    const n = hosts[0].querySelector(`[id="${gid}"]`) as SVGGraphicsElement | null
    if (!n) return null
    const r = n.getBoundingClientRect()
    return { id: gid, x: r.x + r.width / 2, y: r.y + r.height / 2, transform: n.getAttribute('transform') }
  }, id)

/** 请求计数：渲染与自动保存各一份（带 body），`reset()` 之后重新数 */
function netLog(page: Page) {
  const log = { renders: [] as string[], autosaves: [] as string[] }
  page.on('request', (req) => {
    const u = req.url()
    if (u.includes('/api/engine/render')) log.renders.push(req.postData() ?? '')
    if (u.includes('/api/autosave/') && req.method() === 'PUT') log.autosaves.push(req.postData() ?? '')
  })
  return {
    log,
    reset: () => {
      log.renders.length = 0
      log.autosaves.length = 0
    },
  }
}

/** 某元素 override 在一份 JSON 文本里出现了几条（渲染请求体 / 自动保存体通用） */
/** 提交体里有没有任何一条改到这个 gid 的 override（不限属性） */
function touchesGid(json: string, gid: string): boolean {
  let hit = false
  const walk = (v: unknown) => {
    if (hit) return
    if (Array.isArray(v)) v.forEach(walk)
    else if (v && typeof v === 'object') {
      const o = v as Record<string, unknown>
      if (o.gid === gid && 'prop' in o) hit = true
      else Object.values(o).forEach(walk)
    }
  }
  walk(JSON.parse(json))
  return hit
}

function overridesOf(json: string, gid: string, prop: string): unknown[] {
  const found: unknown[] = []
  const walk = (v: unknown) => {
    if (Array.isArray(v)) v.forEach(walk)
    else if (v && typeof v === 'object') {
      const o = v as Record<string, unknown>
      if (o.gid === gid && o.prop === prop && 'value' in o) found.push(o.value)
      Object.values(o).forEach(walk)
    }
  }
  walk(JSON.parse(json))
  return found
}

test('STATE-01 逐帧：预览从 base 现算、拖动中零渲染零保存、松手到权威全程不弹回', async ({
  app,
  page,
}) => {
  const a = await app()
  const net = netLog(page)
  const t = await openKineticsTitle(page, a.baseURL)
  net.reset()

  // rAF 采样器：每一帧记下 transform 与屏幕中心；`mark` 记松手那一刻的帧号
  await page.evaluate((gid) => {
    const w = window as unknown as Record<string, unknown>
    const frames: { tf: string | null; x: number | null; y: number | null }[] = []
    w.__qaFrames = frames
    w.__qaStop = false
    const loop = () => {
      const n = document.querySelector(`[data-element-svg] [id="${gid}"]`) as SVGGraphicsElement | null
      const r = n?.getBoundingClientRect()
      frames.push({
        tf: n?.getAttribute('transform') ?? null,
        x: r ? r.x + r.width / 2 : null,
        y: r ? r.y + r.height / 2 : null,
      })
      if (!w.__qaStop) requestAnimationFrame(loop)
    }
    requestAnimationFrame(loop)
  }, t.id)

  const STEP: [number, number] = [1.5, 0.8]
  const N = 40
  await page.mouse.move(t.x, t.y)
  await page.mouse.down()
  for (let i = 1; i <= N; i++) await page.mouse.move(t.x + i * STEP[0], t.y + i * STEP[1])
  await page.waitForTimeout(200) // 让最后一个 move 落到一帧上
  expect(net.log.renders, '拖动中不该有 /api/engine/render').toHaveLength(0)
  expect(net.log.autosaves, '拖动中文档不该被提交（自动保存 PUT 为 0）').toHaveLength(0)
  const mark = await page.evaluate(() => (window as unknown as { __qaFrames: unknown[] }).__qaFrames.length)
  await page.mouse.up()

  await expect.poll(() => net.log.renders.length, { timeout: 30_000 }).toBeGreaterThanOrEqual(1)
  await expect
    .poll(
      () =>
        page.evaluate(
          () => ((window as unknown as { __MM_PREVIEW_TIMINGS__?: unknown[] }).__MM_PREVIEW_TIMINGS__ ?? []).length,
        ),
      { timeout: 60_000, message: '权威 SVG 应当换上画布' },
    )
    .toBeGreaterThan(0)
  await page.waitForTimeout(1500) // 权威上屏之后再多采一秒半，同时等自动保存防抖
  const frames = await page.evaluate(() => {
    const w = window as unknown as { __qaFrames: { tf: string | null; x: number | null; y: number | null }[]; __qaStop: boolean }
    w.__qaStop = true
    return w.__qaFrames
  })

  // ---- 拖动段：格式与「从 base 现算」 ----
  const suffix = t.transform ? ` ${t.transform}` : ''
  const re = /^translate\(([-\d.e]+),([-\d.e]+)\)(.*)$/
  const dragFrames = frames.slice(0, mark).filter((f) => f.tf !== t.transform)
  expect(dragFrames.length, '拖动中应当采到带预览位移的帧').toBeGreaterThan(5)
  const ratios: number[] = []
  for (const f of dragFrames) {
    const m = re.exec(f.tf ?? '')
    expect(m, `预览帧必须是 translate(…) <原始>：${f.tf}`).not.toBeNull()
    expect(m![3], '原始 transform 必须原样保留在 translate 之后').toBe(suffix)
    // 屏幕位移与 SVG 单位位移之比恒定 = 从 base 现算（字符串累加会让这个比值一路涨）
    const dxScreen = f.x! - t.x
    if (Math.abs(dxScreen) > 3) ratios.push(Number(m![1]) / dxScreen)
    // 屏幕上始终沿着鼠标那条直线走（独立模型：屏幕位移 ∥ 鼠标位移）
    expect(Math.abs((f.y! - t.y) * STEP[0] - (f.x! - t.x) * STEP[1])).toBeLessThan(0.75)
  }
  expect(Math.max(...ratios) - Math.min(...ratios)).toBeLessThan(1e-3 * Math.abs(ratios[0]))
  const release = { x: t.x + N * STEP[0], y: t.y + N * STEP[1] }
  const lastDrag = frames[mark - 1]
  expect(Math.abs(lastDrag.x! - release.x), '松手前一帧：元素应当正好跟到鼠标位移').toBeLessThan(0.5)
  expect(Math.abs(lastDrag.y! - release.y)).toBeLessThan(0.5)

  // ---- 松手段：从松手到权威换上之后一秒半，每一帧都停在松手的位置 ----
  const after = frames.slice(mark).filter((f) => f.x != null)
  expect(after.length).toBeGreaterThan(10)
  const worst = Math.max(...after.map((f) => Math.hypot(f.x! - release.x, f.y! - release.y)))
  console.log(`[QA STATE-01] 拖动帧 ${dragFrames.length} · 松手后帧 ${after.length} · 松手后最大偏离 ${worst.toFixed(3)} CSS px`)
  // 弹回原位的幅度是整段位移（~68px）；2px 是「不是弹回」的判据，不是精度预算（精度预算未校准，只记录）
  expect(worst, '松手后某一帧离开了松手位置（弹回 / 跳位）').toBeLessThan(2)
  expect(after.some((f) => f.tf === t.transform), '权威 SVG 应当已经换上（预览 transform 收工）').toBe(true)

  // ---- 文档一侧：一次定稿、一条 override、预览不进持久化 ----
  expect(net.log.renders).toHaveLength(1)
  expect(overridesOf(net.log.renders[0], t.id, 'pos_frac')).toHaveLength(1)
  expect(net.log.autosaves.length, '松手后应当自动保存一次').toBeGreaterThanOrEqual(1)
  const saved = net.log.autosaves.at(-1)!
  expect(overridesOf(saved, t.id, 'pos_frac')).toEqual(overridesOf(net.log.renders[0], t.id, 'pos_frac'))
  expect(saved.includes('translate('), '预览 transform 进了持久化文档').toBe(false)
})

test('STATE-02 取消入口：pointercancel / lostpointercapture 还原 DOM 且零提交；画布外松手照常定稿、不再跟指针', async ({
  app,
  page,
}) => {
  const a = await app()
  const net = netLog(page)
  const t = await openKineticsTitle(page, a.baseURL)

  for (const kind of ['pointercancel', 'lostpointercapture'] as const) {
    net.reset()
    await page.mouse.move(t.x, t.y)
    await page.mouse.down()
    for (let i = 1; i <= 20; i++) await page.mouse.move(t.x + i * 2.5, t.y + i * 1.25)
    await expect.poll(() => locateGid(page, t.id).then((g) => g?.transform)).toMatch(/^translate\(/)
    await page.evaluate((k) => window.dispatchEvent(new PointerEvent(k, { bubbles: true })), kind)
    // 系统作废之后手还在动、然后才松开：两者都不许让这次拖动复活
    await page.mouse.move(t.x + 80, t.y + 40)
    await page.mouse.up()
    await page.waitForTimeout(1800) // 覆盖自动保存的 1s 防抖
    const g = await locateGid(page, t.id)
    expect(g!.transform, `${kind}：DOM 必须还原到 matplotlib 的原样`).toBe(t.transform)
    expect(Math.hypot(g!.x - t.x, g!.y - t.y), `${kind}：元素应当回到原位`).toBeLessThan(0.5)
    expect(net.log.renders, `${kind}：不该发渲染`).toHaveLength(0)
    // 排版始终自动存进项目（ADR 0211 第二期）：空闲 5 s 的项目写入可能恰在这段等待里落下，
    // 但它存的是没动过的文档——取消的拖动不许进任何一次提交
    expect(
      net.log.autosaves.filter((body) => touchesGid(body, t.id)),
      `${kind}：不该提交文档（取消的拖动不许落进任何一次保存）`,
    ).toHaveLength(0)
  }

  // 取消之后紧接着正常拖一次：一次定稿、一条 override
  net.reset()
  await page.mouse.move(t.x, t.y)
  await page.mouse.down()
  for (let i = 1; i <= 20; i++) await page.mouse.move(t.x + i * 2, t.y)
  await page.mouse.up()
  await expect.poll(() => net.log.renders.length, { timeout: 30_000 }).toBeGreaterThanOrEqual(1)
  await page.waitForTimeout(1500)
  expect(net.log.renders).toHaveLength(1)
  expect(overridesOf(net.log.renders[0], t.id, 'pos_frac')).toHaveLength(1)

  // 移出画布（视口内、左侧栏上方）松开：按结束合同定稿，松开之后不再跟着指针走
  const t2 = (await locateGid(page, t.id))!
  net.reset()
  await page.mouse.move(t2.x, t2.y)
  await page.mouse.down()
  for (let i = 1; i <= 20; i++) await page.mouse.move(t2.x + ((8 - t2.x) * i) / 20, t2.y)
  await page.mouse.up()
  await expect.poll(() => net.log.renders.length, { timeout: 30_000 }).toBeGreaterThanOrEqual(1)
  await page.waitForTimeout(1500)
  const settled = await locateGid(page, t.id)
  await page.mouse.move(t2.x + 150, t2.y + 60)
  await page.mouse.move(t2.x + 200, t2.y + 90)
  await page.waitForTimeout(500)
  const later = await locateGid(page, t.id)
  expect(later?.transform ?? null, '松开之后元素不许继续跟着指针').toBe(settled?.transform ?? null)
  expect(net.log.renders, '松开之后的移动不许再触发渲染').toHaveLength(1)
})

/** 数据键只允许从正在显示的版本切换到终值，连一帧内的瞬间覆盖也记录。 */
async function observeDisplayKey(display: Locator) {
  const changes = await display.evaluateHandle(node => {
    const keys: (string | null)[] = []
    const observer = new MutationObserver(records => {
      for (const record of records) keys.push(record.oldValue)
    })
    observer.observe(node, { attributes: true, attributeFilter: ['data-display-key'], attributeOldValue: true })
    return { keys, observer, node }
  })
  return async (initial: string | null, final: string | null) => {
    expect(final).toBeTruthy()
    expect(final).not.toBe(initial)
    const observed = await changes.evaluate(({ keys, observer, node }) => {
      observer.disconnect()
      return { keys, mounted: node.isConnected, final: node.getAttribute('data-display-key') }
    })
    await changes.dispose()
    expect(observed).toEqual({ keys: [initial], mounted: true, final })
  }
}

// 同一文件只发送一个预览。普通编辑在队列中等 V1 收尾；源文件变化会作废整代，
// V2 可以立即开始。两种顺序都让真实 worker 画出 V1，在 HTTP 回包处设屏障。
async function verifySupersededRender(page: Page, baseURL: string, sourceChanged: boolean) {
  if (sourceChanged) {
    await page.addInitScript(() => {
      // 走实际的文件变更监听器，无需依赖文件系统 watcher 的合并窗口。
      window.EventSource = class extends EventSource {
        constructor(url: string | URL, init?: EventSourceInit) {
          super(url, init)
          window.addEventListener('test-source-changed', () => {
            if (this.readyState === EventSource.CLOSED) return
            this.dispatchEvent(new MessageEvent('panel.file_changed', {
              data: JSON.stringify({ stems: ['Fig1_kinetics'], reason: 'watcher' }),
            }))
          })
        }
      }
    })
  }
  const net = netLog(page)
  const t = await openKineticsTitle(page, baseURL)
  const display = page.locator('[data-display-key]:has([data-element-svg])')
  const initialKey = await display.getAttribute('data-display-key')
  expect(initialKey).toBeTruthy()
  if (sourceChanged) {
    await page.evaluate(() => {
      // 只让 V1 的传输不理会 abort，确保它在 V2 上屏之后仍真正到达浏览器。
      const send = window.fetch
      window.fetch = (input, init) => {
        const url = input instanceof Request ? input.url : String(input)
        if (new URL(url, location.href).pathname !== '/api/engine/render') return send(input, init)
        window.fetch = send
        return send(input, { ...init, signal: null })
      }
    })
  }
  const held: Route[] = []
  await page.route('**/api/engine/render**', (route) => { held.push(route) })
  net.reset()
  await page.mouse.move(t.x, t.y)
  await page.mouse.down()
  for (let i = 1; i <= 20; i++) await page.mouse.move(t.x + i * 3, t.y)
  await page.mouse.up()
  await expect.poll(() => held.length, { timeout: 15_000 }).toBe(1)
  expect(overridesOf(net.log.renders[0], t.id, 'pos_frac')).toHaveLength(1)
  const v1 = await held[0].fetch()
  expect(v1.ok()).toBe(true)
  expect((await v1.json()).svg).toContain(`id="${t.id}"`)

  // 等持久化的 V2 提交作为屏障，不能把“按过 Delete”当作“已提交隐藏”。
  await page.keyboard.press('Delete')
  await expect.poll(() => net.log.autosaves.some(body =>
    overridesOf(body, t.id, 'visible').includes(false),
  )).toBe(true)
  expect(net.log.renders).toHaveLength(1)
  const assertSwap = await observeDisplayKey(display)
  if (sourceChanged) {
    await page.evaluate(() => window.dispatchEvent(new Event('test-source-changed')))
  } else {
    await held[0].fulfill({ response: v1 })
  }
  await expect.poll(() => held.length, { timeout: 15_000 }).toBe(2)
  expect(overridesOf(net.log.renders[1], t.id, 'visible')).toEqual([false])
  expect(overridesOf(net.log.renders[1], t.id, 'pos_frac')).toEqual(overridesOf(net.log.renders[0], t.id, 'pos_frac'))
  await expect(display).toHaveAttribute('data-display-key', initialKey!)
  await held[1].continue()
  await expect(display).toHaveAttribute('data-display', 'exact', { timeout: 60_000 })
  await expect.poll(() => locateGid(page, t.id), { message: 'V2 上屏后标题应当不再画出' }).toBeNull()
  const latestKey = await display.getAttribute('data-display-key')
  expect(latestKey).not.toBe(initialKey)
  if (sourceChanged) {
    const late = page.waitForResponse(r => r.request() === held[0].request())
    await held[0].fulfill({ response: v1 })
    expect(await (await late).finished()).toBeNull()
  }
  await page.waitForTimeout(3000)
  expect(await locateGid(page, t.id), '晚到的 V1 把画布拽回了旧变体').toBeNull()
  expect(net.log.renders, 'V1 到达不应再引出新的渲染').toHaveLength(2)
  // MutationObserver 同时捕捉一帧内的短暂回退。唯一的换图应当是 V0 → V2。
  await assertSwap(initialKey, latestKey)
}

test('STATE-05 乱序回包：旧变体晚于新变体返回，不把画布拽回旧版', async ({ app, page }) => {
  await verifySupersededRender(page, (await app()).baseURL, true)
})

test('STATE-05 同一文件串行：旧变体先回，画布只换到最新变体', async ({ app, page }) => {
  await verifySupersededRender(page, (await app()).baseURL, false)
})

/** 标题中心在整张图 SVG 里的相对位置（与视口 / 缩放无关，重开前后可比） */
const relTitle = (page: Page) =>
  page.evaluate(() => {
    const hosts = document.querySelectorAll('[data-element-svg]')
    if (hosts.length !== 1) throw new Error(`图内编辑宿主应恰有一个，实际 ${hosts.length}`)
    const n = hosts[0].querySelector('[id="axes_0.title"]') as SVGGraphicsElement | null
    const svg = hosts[0].querySelector(':scope > svg') as SVGGraphicsElement | null
    if (!n || !svg) return null
    const r = n.getBoundingClientRect()
    const s = svg.getBoundingClientRect()
    return { rx: (r.x + r.width / 2 - s.x) / s.width, ry: (r.y + r.height / 2 - s.y) / s.height }
  })

test('STATE-08 保存重开：提交→撤销→重做→自动保存→整个后端（含 worker）退出→同端口同数据目录重开，文档与画面都是最后提交那一版', async ({
  app,
  page,
}) => {
  test.setTimeout(420_000)
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-state08-'))
  const figures = path.join(root, 'figures')
  cpSync(path.join(REPO_ROOT, 'examples', 'figures'), figures, { recursive: true })
  const env = { TAVOTTO_DATA_DIR: path.join(root, 'data'), TAVOTTO_CONFIG_DIR: path.join(root, 'config') }
  const port = await freePort()
  const net = netLog(page)
  const a1 = await app({ figures, port, env })
  const t = await openKineticsTitle(page, a1.baseURL)
  const rel0 = await relTitle(page)
  await page.mouse.move(t.x, t.y)
  await page.mouse.down()
  for (let i = 1; i <= 20; i++) await page.mouse.move(t.x + i * 2.5, t.y + i)
  await page.mouse.up()
  await expect.poll(() => relTitle(page).then((r) => r && r.rx - rel0!.rx), { timeout: 60_000 }).toBeGreaterThan(0.05)
  await page.waitForTimeout(1500)
  const relCommitted = (await relTitle(page))!
  await page.keyboard.press('Control+z')
  await expect.poll(() => relTitle(page).then((r) => r && Math.abs(r.rx - rel0!.rx)), { timeout: 60_000 }).toBeLessThan(1e-3)
  const ack = await saveFigureAfter(page, 'Fig1_kinetics.pdf', () => page.keyboard.press('Control+Shift+z'))
  await expect.poll(() => relTitle(page).then((r) => r && Math.abs(r.rx - relCommitted.rx)), { timeout: 60_000 }).toBeLessThan(1e-3)
  const saved = ack.request.postData()!
  expect(saved).toBe(net.log.autosaves.at(-1))
  const committed = overridesOf(saved, t.id, 'pos_frac')
  expect(committed, '最后一次自动保存里恰好一条标题位置 override').toHaveLength(1)
  expect(saved.includes('translate('), '预览 transform 进了持久化文档').toBe(false)
  const docId = decodeURIComponent(new URL(ack.request.url()).pathname.split('/api/autosave/')[1])

  // 保存请求里可以还没有快照。服务端在落盘时补齐它，其余字段必须逐项保持。
  const requested = JSON.parse(saved).canvases[0].objects
  expect(requested).toHaveLength(1)
  const response = await page.request.get(ack.request.url())
  expect(response.ok()).toBe(true)
  const persisted = (await response.json()).canvases[0].objects
  expect(persisted).toEqual([{ ...requested[0], figureSnapshot: ack.ref }])

  // 整个后端退出（worker 是它的子进程）
  await fetch(`${a1.baseURL}/api/shutdown`, { method: 'POST' }).catch(() => {})
  for (let i = 0; i < 60 && a1.proc.exitCode === null; i++) await new Promise((r) => setTimeout(r, 250))
  expect(a1.proc.exitCode, '后端应当已经退出').not.toBeNull()
  // 产品判「端口空闲」用的是不带 SO_REUSEADDR 的 bind：上一个实例的 TIME_WAIT 没过完就会顺延到
  // 下一个端口（换了源 = 本机记的「上次文档」读不到）。同一种 bind 等到它真空出来再重开。
  // Node 的 net.listen 在 POSIX 上自带 SO_REUSEADDR，量的不是同一件事，所以借 Python 的 socket；
  // 解释器名按平台取（Windows 的 setup-python 只有 `python`，同 large-figure.spec.ts），
  // 起不来（ENOENT 等，没有退出码）直接抛——不许当成「端口还忙」一直等到超时。
  const py = process.env.TAVOTTO_WORKER_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
  const t0 = Date.now()
  for (;;) {
    try {
      execFileSync(py, ['-c', `import socket;s=socket.socket();s.bind(('127.0.0.1',${port}))`], {
        stdio: 'ignore',
      })
      break
    } catch (e) {
      if ((e as { status?: number | null }).status == null) throw e
      expect(Date.now() - t0, '端口 150s 内都没空出来').toBeLessThan(150_000)
      await new Promise((r) => setTimeout(r, 1000))
    }
  }

  net.reset()
  const a2 = await app({ figures, port, env })
  expect(a2.baseURL).toBe(a1.baseURL)
  const { panel, input } = await reopenSavedFigure(page, ack, () => page.goto(a2.baseURL))
  expect(overridesOf(JSON.stringify(input), t.id, 'pos_frac')).toEqual(committed)
  // 重开后与关停前落盘的面板逐字段一致，包括身份、绑定和 override 顺序。
  const reread = await (await page.request.get(`${a2.baseURL}/api/autosave/${encodeURIComponent(docId)}`)).json()
  const panels = (reread.canvases as { objects: { type: string }[] }[]).flatMap((c) => c.objects).filter((o) => o.type === 'panel')
  expect(panels).toHaveLength(1)
  expect(persisted).toEqual(reread.canvases[0].objects)

  // 画面：重开后进图内编辑，标题停在最后提交的位置（相对整张图，独立于视口）
  // 画布上恰好这一个面板（上面已从磁盘文档核过 panels 只有一个），单例先断言
  expect(panels[0]).toMatchObject({ figureSnapshot: input.figure_snapshot })
  await panel.click()
  await page.keyboard.press('Enter')
  // Only explicit entry may start the worker. Verify its first request and the resulting geometry.
  await expect.poll(() => net.log.renders.length, { timeout: 60_000 }).toBeGreaterThanOrEqual(1)
  expect(overridesOf(net.log.renders[0], t.id, 'pos_frac')).toEqual(committed)
  await expectSingleElementSvg(page)
  await expect
    .poll(() => relTitle(page).then((r) => r && Math.hypot(r.rx - relCommitted.rx, r.ry - relCommitted.ry)), {
      timeout: 60_000,
      message: '重开后标题应当停在最后提交的位置',
    })
    .toBeLessThan(1e-3)
  // 清理数据目录之前先让第二个实例整个退出：它还握着 data/cache/app.log。POSIX 上 unlink 打开着的
  // 文件照样成功，所以本机看不出来；Windows 上是 EBUSY（CI windows-exe-smoke 实测）。fixture 的收尾
  // 在用例体**之后**才停它，来不及。退出后句柄释放可能滞后一拍，删目录带有界重试。
  await a2.stop()
  for (let i = 0; i < 60 && a2.proc.exitCode === null && a2.proc.signalCode === null; i++) {
    await new Promise((r) => setTimeout(r, 250))
  }
  expect(a2.proc.exitCode !== null || a2.proc.signalCode !== null, '第二个实例应当已经退出').toBe(true)
  rmSync(root, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
})

/** 核对浏览器真正挂载的每个字形。消掉视口和缩放，只比较 SVG 内的落笔坐标。 */
async function titleOrigins(node: Locator) {
  return node.evaluate(root => Array.from(root.querySelectorAll('use'), glyph => {
    const frame = glyph.ownerSVGElement!.getScreenCTM()!
    const matrix = frame.inverse().multiply(glyph.getScreenCTM()!)
    const p = new DOMPoint(glyph.x.baseVal.value, glyph.y.baseVal.value).matrixTransform(matrix)
    return [p.x, p.y]
  }))
}

// 缩放属性已经写入也可能仍显示旧几何。屏住真实响应，在第一次变更回调里读画布。
// 不能用重试断言等到 CSS 过渡走完，否则又会把后端返回的结果当作首个反馈。
test('减少动态效果时标题缩放在首次变更就可见', async ({ app, page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  const title = await openKineticsTitle(page, (await app()).baseURL)
  await page.mouse.click(title.x, title.y)
  const input = page.locator('[data-inspector-prop="fontsize"]')
  await expect(input).toBeVisible()
  const before = Number(await input.inputValue())
  const size = 13.4
  expect(before).toBeGreaterThan(0)
  expect(before).toBeLessThan(size)
  const node = page.locator('[data-element-svg] [id="axes_0.title"]')
  const held: Route[] = []
  await page.route('**/api/engine/render**', route => { held.push(route) })
  await input.fill(String(size))
  const first = await node.evaluateHandle(el => {
    const width = el.getBoundingClientRect().width
    if (width <= 0 || !matchMedia('(prefers-reduced-motion: reduce)').matches)
      throw new Error('预览测量前提不成立')
    const state = { ratio: 0, connected: false }
    const observer = new MutationObserver(() => {
      observer.disconnect()
      state.connected = el.isConnected
      state.ratio = el.getBoundingClientRect().width / width
    })
    observer.observe(el, { attributes: true, attributeFilter: ['transform'] })
    return state
  })
  await input.press('Enter')
  await expect.poll(() => held.length).toBe(1)
  const sample = await first.jsonValue()
  expect(sample.connected).toBe(true)
  expect(sample.ratio).toBeCloseTo(size / before, 3)
  const preview = await titleOrigins(node)
  expect(preview.length).toBeGreaterThan(1)
  await held[0].continue()
  await expect(page.locator('[data-authority="ready"]')).toBeVisible()
  await expect(node.locator(':scope > g')).toHaveAttribute('transform', /scale\(0\.134 -0\.134\)/)
  const actual = await titleOrigins(node)
  expect(actual).toHaveLength(preview.length)
  // 浏览器用单精度矩阵。根据真实 DOM 量，逐字比较初次反馈与正式替换。
  for (const [i, point] of actual.entries()) {
    expect(Math.abs(point[0] - preview[i][0])).toBeLessThan(0.0001)
    expect(Math.abs(point[1] - preview[i][1])).toBeLessThan(0.0001)
  }
})

// 新项目第一次由引擎重画时才展开居中设置（ADR 0241）。以下直接断言线上载荷与顺序。
const projectCentering = { gid: 'figure', prop: 'text_box_centering', value: 'glyph' }
const redrawPatches = [{ gid: 'figure', prop: 'frame', value: 'savefig' }, projectCentering]

test('首图渲染与 PDF 缺字试画不会在同一会话顶掉彼此', async ({ app, page }) => {
  const a = await app()
  const id = 'Fig1_kinetics.pdf'
  const calls: { patches: unknown[], proof: boolean, status?: number }[] = []
  let active = 0
  let peak = 0
  let admit!: () => void
  let delivered!: () => void
  const firstStarted = new Promise<void>(resolve => { admit = resolve })
  const factsSent = new Promise<void>(resolve => { delivered = resolve })
  let releaseRedraw!: () => void
  const responseForUserAction = new Promise<void>(resolve => { releaseRedraw = resolve })
  const net = netLog(page)
  // 只控制字体事实与交错次序，首图和重画都来自真实引擎。
  await page.route('**/api/panel-font-facts**', async route => {
    if (new URL(route.request().url()).searchParams.get('id') !== id) return route.continue()
    await firstStarted
    await route.fulfill({ json: { id, readable: true, type3: true, missing_glyphs: false } })
    delivered()
  })
  await page.route('**/api/engine/render**', async route => {
    const body = route.request().postDataJSON()
    if (body.id !== id) return route.continue()
    const call: typeof calls[number] = { patches: body.patches, proof: body.include_figure_execution === true }
    calls.push(call)
    peak = Math.max(peak, ++active)
    if (calls.length === 1) {
      admit()
      await factsSent
    }
    const ordinal = calls.length
    const response = await route.fetch()
    if (ordinal === 2) await responseForUserAction
    call.status = response.status()
    active--
    await route.fulfill({ response })
  })
  await page.goto(a.baseURL)
  await page.locator(`[data-card="${id}"]`).dblclick({ timeout: 30_000 })
  await expectSingleElementSvg(page)
  await expect(page.locator('[data-authority="ready"]')).toBeVisible()
  const samples = await page.evaluateHandle(() => {
    let total = 0, lost = 0, handle = 0
    const read = () => {
      total++
      const axes = document.querySelectorAll('[data-element-svg] [id="axes_0"]')
      if (axes.length !== 1 || axes[0].getBoundingClientRect().width <= 0 ||
          document.querySelectorAll('[data-authority="ready"]').length !== 1) lost++
      handle = requestAnimationFrame(read)
    }
    read()
    return () => { cancelAnimationFrame(handle); return { total, lost } }
  })
  try {
    await expect.poll(() => calls.length, { timeout: 60_000 }).toBe(2)
    // 故意让重画回包悬着：用户刚看到首图就要能操作。
    const xLabel = await locateGid(page, 'axes_0.xlabel')
    expect(xLabel).not.toBeNull()
    await page.mouse.click(xLabel!.x, xLabel!.y, { button: 'right' })
    await expect(page.locator('[data-quick-item="select-same-kind"]')).toContainText('2')
    await page.keyboard.press('Escape')
  } finally {
    releaseRedraw()
  }
  // 自动保存带上记号才算真正转换，防止只看请求数而没发现转换被跳过。
  await expect.poll(() => net.log.autosaves.some(body =>
    overridesOf(body, 'figure', 'frame').includes('savefig'),
  ), { timeout: 60_000 }).toBe(true)
  const { total, lost } = await samples.evaluate(stop => stop())
  expect(total).toBeGreaterThan(1)
  expect(lost).toBe(0)
  expect(peak).toBe(1)
  expect(calls).toEqual([
    { patches: [], proof: true, status: 200 },
    { patches: redrawPatches, proof: true, status: 200 },
  ])
  await expect(page.locator('[data-authority="ready"]')).toBeVisible()
  const display = page.locator('[data-element-svg]')
  await expect(display.locator('[id="axes_0.title"]')).toHaveCount(1)
  for (const i of [0, 1]) await expect(display.locator(`[id="axes_0.lines_${i}"] > path`)).toHaveCount(1)
})

// 让 V1 真实发出再屏住响应。随后连续提交，最后一次自动保存是释放屏障。
// 共享 CI 的墙钟只作记录；按请求、保存内容和实际换图序列判定，慢机器也能复现竞争。
test('STATE-09 连续 20 次字号提交只呈现最后一次，等价于直接渲染终值', async ({ app, page }, testInfo) => {
  const net = netLog(page)
  const title = await openKineticsTitle(page, (await app()).baseURL)
  await page.mouse.click(title.x, title.y)
  const size = page.locator('[data-inspector-prop="fontsize"]')
  await expect(size).toBeVisible()
  const display = page.locator('[data-display-key]:has([data-element-svg])')
  const initial = await display.getAttribute('data-display-key')
  expect(initial).toBeTruthy()
  const assertSwap = await observeDisplayKey(display)
  const held: Route[] = []
  await page.route('**/api/engine/render**', route => { held.push(route) })
  // 在第一笔输入之前核定原图是否已经按 ADR 0139 用脚本重画。
  const redrawn = net.log.renders.some(body => overridesOf(body, 'figure', 'frame').includes('savefig'))
  net.reset()
  const amounts = Array.from({ length: 20 }, (_, i) => (101 + i) / 10)
  const final = amounts.at(-1)!
  await size.focus()
  const start = await page.evaluate(() => performance.now())
  await size.fill(String(amounts[0]))
  // 第一笔已发出再压入后 19 笔。直接等请求事件，避免把轮询间隔计入输入序列。
  await Promise.all([
    page.waitForRequest('**/api/engine/render**', { timeout: 15_000 }),
    size.press('Enter'),
  ])
  const end = await page.evaluate(async values => {
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    const epoch = performance.now()
    for (const [index, value] of values.entries()) {
      const wait = epoch + index * 16 - performance.now()
      if (wait > 0) await new Promise(resolve => setTimeout(resolve, wait))
      const nodes = document.querySelectorAll<HTMLInputElement>('[data-inspector-prop="fontsize"]')
      if (nodes.length !== 1) throw new Error('字号控件不唯一或在等待渲染时消失')
      // 回车会触发 blur。下一次输入必须先重新聚焦，否则 React 可能把未聚焦控件的
      // 文本同步回旧值，把连续两个同一任务内的输入合成一次。
      nodes[0].focus()
      if (document.activeElement !== nodes[0]) throw new Error('字号控件未获得焦点')
      set.call(nodes[0], String(value))
      nodes[0].dispatchEvent(new InputEvent('input', { bubbles: true, data: String(value), inputType: 'insertText' }))
      nodes[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true, cancelable: true }))
      if (Number(nodes[0].value) !== value || document.activeElement === nodes[0]) {
        throw new Error(`字号提交异常，输入 ${value}，控件显示 ${nodes[0].value}`)
      }
    }
    return performance.now()
  }, amounts.slice(1))
  const elapsed = end - start
  await testInfo.attach('font-burst.json', {
    body: JSON.stringify({ values: amounts, elapsed_ms: elapsed, within_500ms: elapsed <= 500 }),
    contentType: 'application/json',
  })
  await expect.poll(() => net.log.autosaves.some(body =>
    overridesOf(body, title.id, 'fontsize').includes(final),
  )).toBe(true)
  expect(held).toHaveLength(1)
  expect(overridesOf(net.log.renders[0], title.id, 'fontsize')).toEqual([amounts[0]])
  // 已重画的保留原图幅与居中标记。原件第一次编辑时，居中标记跟在用户编辑后面。
  const first = held[0].request().postDataJSON().patches
  const edits = (value: number) => {
    const sizePatch = { gid: title.id, prop: 'fontsize', value }
    return redrawn ? [...redrawPatches, sizePatch] : [sizePatch, projectCentering]
  }
  expect(first).toEqual(edits(amounts[0]))
  await held[0].continue()
  await expect.poll(() => held.length).toBe(2)
  await expect(display).toHaveAttribute('data-display-key', initial!)
  const last = held[1].request().postDataJSON()
  const patches = edits(final)
  expect(last.patches).toEqual(patches)
  const queued = await held[1].fetch()
  expect(queued.ok()).toBe(true)
  await held[1].fulfill({ response: queued })
  await expect(display).toHaveAttribute('data-display', 'exact', { timeout: 60_000 })
  await expect(display).not.toHaveAttribute('data-display-key', initial!)
  const direct = await page.request.fetch(held[1].request(), { data: { ...last, patches } })
  expect(direct.ok()).toBe(true)
  const [shown, expected] = await Promise.all([queued.json(), direct.json()])
  expect(shown.manifest.elements.length).toBeGreaterThan(0)
  expect(shown.manifest).toEqual(expected.manifest)
  const sameTitle = await page.evaluate(({ svg, response, gid }) => {
    const shape = (root: ParentNode) => {
      const titles = root.querySelectorAll(`[id="${gid}"]`)
      if (titles.length !== 1) throw new Error(`渲染结果应恰有一个标题，实际 ${titles.length}`)
      return titles[0]
    }
    // XML 会把属性换行读成空格，画布按 HTML 挂载会保留。分别要求两条路径逐节点完全相同。
    const xml = (value: string) => new DOMParser().parseFromString(value, 'image/svg+xml')
    const direct = shape(xml(svg))
    const figures = document.querySelectorAll('[data-element-svg] > svg')
    if (figures.length !== 1) throw new Error(`画布应恰有一张矢量图，实际 ${figures.length}`)
    const display = figures[0]
    const template = document.createElement('template')
    template.innerHTML = svg
    return {
      response: shape(xml(response)).isEqualNode(direct),
      canvas: shape(xml(display.outerHTML)).isEqualNode(direct),
      mounted: shape(display).isEqualNode(shape(template.content)),
    }
  }, { svg: expected.svg as string, response: shown.svg as string, gid: title.id })
  expect(sameTitle).toEqual({ response: true, canvas: true, mounted: true })
  await assertSwap(initial, await display.getAttribute('data-display-key'))
  expect(net.log.renders).toHaveLength(2)
})

test('渲染和写盘都在途时关闭页面，重开保留主版本并允许恢复本机编辑', async ({ app, page }) => {
  const { baseURL } = await app()
  const title = await openKineticsTitle(page, baseURL)
  await page.mouse.click(title.x, title.y)
  const size = page.locator('[data-inspector-prop="fontsize"]')
  const hasSize = (json: string | null, value: number) =>
    !!json && overridesOf(json, title.id, 'fontsize').includes(value)
  const setSize = async (value: number) => {
    await size.fill(String(value))
    await size.press('Enter')
  }
  const saved = page.waitForResponse(r => r.url().includes('/api/autosave/') &&
    r.request().method() === 'PUT' && hasSize(r.request().postData(), 12.7))
  await setSize(12.7)
  const durable = await saved
  expect(durable.ok()).toBe(true)
  const slot = new URL(durable.url()).pathname
  const docId = decodeURIComponent(slot.split('/').at(-1)!)
  const readSizes = async (p: Page) => {
    const result = await p.request.get(baseURL + slot)
    expect(result.ok()).toBe(true)
    return overridesOf(await result.text(), title.id, 'fontsize')
  }
  await expect(page.locator('[data-authority="ready"]')).toBeVisible()
  expect(await readSizes(page)).toEqual([12.7])

  // 关页时 Chromium 可以把 page.route 暂停的请求放行，导致 PUT 已经成功，
  // 重开当然没有恢复提示。把屏障放在本页 fetch 交给网络之前，两个调用一直在等，
  // 关掉这页就连同它们一起销毁。下次打开仍走真实网络。
  const held: string[] = []
  await page.exposeFunction('holdTitleEdit', (method: string, body: string) => {
    if (!hasSize(body, 13.4)) return false
    held.push(method)
    return true
  })
  await page.evaluate((slot) => {
    const { holdTitleEdit } = window as typeof window & {
      holdTitleEdit: (method: string, body: string) => Promise<boolean>
    }
    const send = window.fetch
    window.fetch = async (input, init) => {
      const url = input instanceof Request ? input.url : String(input)
      const path = new URL(url, location.href).pathname
      if (((path === slot && init?.method === 'PUT') ||
        (path === '/api/engine/render' && init?.method === 'POST')) &&
        typeof init.body === 'string' && await holdTitleEdit(init.method, init.body)) {
        return new Promise<Response>(() => {})
      }
      return send(input, init)
    }
  }, slot)
  await setSize(13.4)
  await expect.poll(() => [...held].sort()).toEqual(['POST', 'PUT'])
  const copy = await page.evaluate(id => localStorage.getItem('tavotto.autosave.' + id), docId)
  expect(hasSize(copy, 13.4)).toBe(true)
  const context = page.context()
  await page.close({ runBeforeUnload: false })
  expect(await readSizes(page)).toEqual([12.7])

  // 第一次只恢复到内存，模拟确认保存前再次退出。第二次仍须有同一份可恢复的编辑。
  for (const confirm of [false, true]) {
    const reopened = await context.newPage()
    try {
      await reopened.goto(baseURL)
      const notice = reopened.locator('[data-doc-status-pill="recovery"]')
      await expect(notice).toBeVisible({ timeout: 30_000 })
      expect(await readSizes(reopened)).toEqual([12.7])
      const recover = reopened.locator('[data-recovery-action="recover"]')
      if (!(await recover.isVisible())) await notice.click()
      await recover.click()
      await expect(notice).toHaveCount(0)
      expect(await readSizes(reopened)).toEqual([12.7])
      if (!confirm) continue

      const persisted = reopened.waitForResponse(r => new URL(r.url()).pathname === slot &&
        r.request().method() === 'PUT' && hasSize(r.request().postData(), 13.4), { timeout: 15_000 })
      await reopened.keyboard.press('ControlOrMeta+s')
      expect((await persisted).ok()).toBe(true)
      await expect(reopened.locator('[data-timeline-quick-name-input]')).toBeFocused()
      await reopened.keyboard.press('Escape')
      expect(await readSizes(reopened)).toEqual([13.4])
      // 在命名框关闭时就点图。退场后若焦点还给顶栏，Enter 会再次打开命名框。
      const stage = reopened.locator('[data-canvas-stage]')
      await stage.locator('[data-object-id]').click()
      await expect(reopened.locator('[data-timeline-quick-name]')).toHaveCount(0)
      await expect(stage).toBeFocused()
      await reopened.keyboard.press('Enter')
      await expectSingleElementSvg(reopened)
      await expect(reopened.locator('[data-element-svg] [id="axes_0.title"] > g'))
        .toHaveAttribute('transform', /scale\(0\.134 -0\.134\)/, { timeout: 60_000 })
    } finally {
      await reopened.close({ runBeforeUnload: false })
    }
  }
})
