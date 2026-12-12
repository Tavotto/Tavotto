import { writeFileSync, mkdirSync, mkdtempSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { addSecondFigure, expect, test, waitForFigureEdit, type RunningApp, type AppOptions } from './fixtures'
import { assertNoDeadClicks, enumerate, gotoFresh, probe, summarize, watchPage, type Control, type ProbeResult, type Skip } from './deadClicks'
import type { Page } from '@playwright/test'

/**
 * 「不许无声失败」的第 (b) 道门：**点了没反应**（规则：docs/rules/frontend/ui-visual-discipline.md）。
 *
 * 在几个有代表性的界面上，把此刻可见、可点、未置灰的控件逐个在「新鲜状态」下真点一次（点完有反应就重新载入页面再点下一个），
 * 一次点击后 DOM / 网络 / 焦点 / 对话框 / 下载 / 剪贴板都没有任何变化就红。探测器的判据与它不算数的信号见 `deadClicks.ts`；
 * 探测器本身的反证（植入一个死按钮必须红）在本文件最后一条用例。
 *
 * 有界且确定：每个界面一条用例、各起一个全新实例；每个界面最多点 `MAX_PROBES` 个（按 DOM 顺序取前 N 个，不随机）；
 * 控件枚举的下限 `min` 防「什么都没枚举到也算绿」。
 * 不探的控件只经下面的 `SKIPS` 表，每条写明理由——不是 `test.skip`（`web/scripts/e2e-skip-scan.mjs` 看护）。
 */

/** 每个界面最多真点多少个控件（本机慢、CI 要在 2 分钟内收工；超出的部分下一次改 / 加界面时再扩）。 */
const MAX_PROBES = 40

/**
 * 明确不点的控件：破坏性的、会离开 / 打扰外部的、或结构上「再点没变化」的。**键是控件身份（角色|名字|锚点）**，
 * 不是位置。写不出理由就不要加——应该去修控件。
 */
const SKIPS: Skip[] = [
  { match: /^button\|(退出|关闭窗口|退出 Tavotto)\b/, reason: '会关掉应用窗口，测试自己的页面就没了' },
  { match: /^menuitem\|(删除|移除|清空|清除)/, reason: '破坏性：真的会删项目文件 / 历史，e2e 实例里删了也无从判断「有无反应」' },
  { match: /^a\|/, reason: '外链：点了离开本机，e2e 不连外网（请求会被拦下，探测的是网络栈不是产品）' },
]

/**
 * 已知的「点了没反应」：真问题、修法在别的分支（不属于本分支的改动面）时登记在这里，**每条写清怎么复现与该怎么修**。
 * 登记的控件仍被探测：它哪天有反应了（被修好了），本条目就成了陈旧登记，用例会红，提醒删掉它——只许降不许升。
 * 键 = 界面名 + 控件身份（`deadClicks.ts` 的 key，带修饰键后缀）。
 */
const KNOWN_DEAD: { surface: string; key: RegExp; reason: string; unstable?: string }[] = [
  {
    surface: '数据页（项目里只有数据）',
    key: /^treeitem\|notes\.csv 读不了\|.* \+Shift$/,
    reason:
      'TODO(dead): 数据清单里对一份认不出表格的 CSV（行上写着「读不了」）按住 Shift 点选，什么都不发生：既不选中也不说原因。' +
      '修法：Shift+点选这类行时，要么照常加入选择、要么在状态栏说一句原因（建议：「这份文件的表格结构没能识别，暂时不能加入选择。」）；组件在 components/datastudio/，由数据页分支负责。',
    unstable:
      '有没有反应取决于前面点过什么：CI 没连 AI，数据页多一个「连接 AI」按钮，点过它之后这一下会有 DOM 变化；本机连着 AI 时没有这一步，这一下仍然没反应（12-12 两边各跑一次对照）。' +
      '所以它「有反应」不算修好，不按陈旧登记报红；修好后手动删掉本条。',
  },
]

interface Surface {
  name: string
  app: AppOptions
  /** 到达这个界面并等到它稳定。`first` = 这个实例上的第一次（可做一次性的搭建）；之后是「重载后回到同一个界面」 */
  prepare: (page: Page, a: RunningApp, first: boolean) => Promise<void>
  /** 只枚举这些容器里的控件（CSS 选择器，可逗号并列） */
  scope: string
  /** 枚举到的控件数下限：防「枚举器静默失效」 */
  min: number
  /** 各子区域各自的下限：总数够了不代表检查器（右侧面板）真被枚举到了，不能只靠上下文条凑够 `min` */
  minIn?: { scope: string; min: number }[]
  /** 最多真点多少个，默认 `MAX_PROBES` */
  max?: number
  /** 这些角色的控件再带 Shift 点一遍（数据清单里 Shift+点 = 多选，不许被吞掉） */
  shiftRoles?: string[]
}

/** 只有数据、没有图的项目：数据页 / 助手要的最小夹具（与 assistant-data-chat.spec.ts 同一份造法） */
function dataOnlyProject(): string {
  const root = mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-deadclicks-'))
  mkdirSync(path.join(root, 'data'))
  const rows = ['group,value_mV,cell']
  ;['ctrl', 'drugA', 'drugB'].forEach((g, gi) => {
    for (let k = 0; k < 8; k++) rows.push(`${g},${(-65 + gi * 4 + ((k * 7) % 5) * 0.6).toFixed(2)},c${k}`)
  })
  writeFileSync(path.join(root, 'data', 'patch_clamp.csv'), rows.join('\n') + '\n', 'utf8')
  // 一份认不出表格的 CSV（只有一段文字）：数据清单里对它 Shift+点，是维护者撞见过「一声不吭」的那个手势
  writeFileSync(path.join(root, 'data', 'notes.csv'), 'this is not a table, just a sentence about the experiment.\n', 'utf8')
  return root
}

const openProject = async (page: Page, a: RunningApp) => {
  await gotoFresh(page, a.baseURL)
  await expect(page.locator('[data-asset-list]')).toBeVisible({ timeout: 60_000 })
  await expect(page.locator('[data-card="Fig1_kinetics.pdf"]')).toBeVisible({ timeout: 60_000 })
  await page.waitForTimeout(600)
}

const SURFACES: Surface[] = [
  {
    name: '首页（没有项目的新用户）',
    app: { noProject: true },
    prepare: async (page, a) => {
      await gotoFresh(page, a.baseURL)
      await expect(page.locator('main[data-home-variant]')).toBeVisible({ timeout: 60_000 })
      await page.waitForTimeout(600)
    },
    scope: 'body',
    min: 3,
  },
  {
    name: '有图的项目（素材库、顶栏、工具条）',
    app: {},
    prepare: async (page, a) => openProject(page, a),
    scope: 'body',
    min: 15,
  },
  {
    name: '数据页（项目里只有数据）',
    app: { figures: dataOnlyProject() },
    prepare: async (page, a) => {
      await gotoFresh(page, a.baseURL)
      const rail = page.locator('[data-rail="data"]')
      await expect(rail).toBeVisible({ timeout: 60_000 })
      await expect(async () => {
        if ((await rail.getAttribute('aria-expanded')) !== 'true') await rail.click()
        await expect(rail).toHaveAttribute('aria-expanded', 'true', { timeout: 3_000 })
      }).toPass({ timeout: 30_000 })
      await expect(page.locator('[data-left-drawer]')).toBeVisible()
      await page.waitForTimeout(800)
    },
    scope: '[data-left-drawer]',
    min: 2,
    shiftRoles: ['treeitem'],
  },
  {
    name: '排版（画布上有两张图、选中一张）',
    app: {},
    prepare: async (page, a, first) => {
      if (first) {
        await openProject(page, a)
        await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
        await waitForFigureEdit(page)
        await addSecondFigure(page)
      } else {
        await gotoFresh(page, a.baseURL)
        await expect(page.locator('[data-page-sheet]')).toHaveCount(1, { timeout: 60_000 })
      }
      await expect(page.locator('[data-view-tweening]')).toHaveCount(0, { timeout: 30_000 })
      // 点画布上的某一张图（按它的 id 取，不取「第一个」）。要取中心点真正露在最上面的那张：上一轮的对齐 / 分布会存进项目，
      // 重载后可能把一张图挪到另一张底下（#2802 合并组：「右对齐」后第一张被第二张压住，点它中心永远被上面那张截走）
      await expect(page.locator('[data-canvas-stage] [data-object-id]')).not.toHaveCount(0, { timeout: 60_000 })
      const id = await page.locator('[data-canvas-stage] [data-object-id]').evaluateAll((els) => {
        const top = els.find((e) => {
          if (e.parentElement?.closest('[data-object-id]')) return false
          const r = e.getBoundingClientRect()
          if (r.width <= 0 || r.height <= 0) return false
          const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)
          return !!hit && hit.closest('[data-object-id]') === e
        })
        return (top ?? els[0])?.getAttribute('data-object-id') ?? ''
      })
      expect(id).not.toBe('')
      await page.locator(`[data-canvas-stage] [data-object-id="${id}"]`).click({ timeout: 30_000 })
      await page.waitForTimeout(600)
    },
    scope: '[data-workspace-context-bar], [data-inspector-panel]',
    min: 3,
    minIn: [{ scope: '[data-inspector-panel]', min: 3 }],
  },
  {
    name: '改图助手面板',
    app: {},
    prepare: async (page, a) => {
      await openProject(page, a)
      await page.locator('[data-asset-list]').getByText('Fig1_kinetics.pdf').dblclick({ timeout: 30_000 })
      await waitForFigureEdit(page)
      await page.locator('[data-inspector-tab="assistant"]').click()
      await expect(page.locator('[data-ai-composer]')).toBeVisible({ timeout: 30_000 })
      await page.waitForTimeout(600)
    },
    scope: '[data-inspector-panel]',
    min: 2,
  },
  {
    name: '设置',
    app: {},
    prepare: async (page, a) => {
      await openProject(page, a)
      await page.locator('[data-rail="settings"]').click()
      await expect(page.getByRole('dialog')).toBeVisible({ timeout: 30_000 })
      await page.waitForTimeout(600)
    },
    scope: '[role="dialog"]',
    min: 8,
  },
]

const skipOf = (c: Control): Skip | undefined => SKIPS.find((s) => s.match.test(c.key))

for (const s of SURFACES) {
  test(`没有点了没反应的控件：${s.name}`, async ({ app, page }) => {
    test.setTimeout(300_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    const a = await app(s.app)
    // e2e 不连外网：非本机请求一律拦下（请求本身仍会被探测器看到，所以外链点击不会被误判成「没反应」）
    await page.route((u) => !['127.0.0.1', 'localhost'].includes(u.hostname), (r) => r.abort())
    const w = watchPage(page)
    await s.prepare(page, a, true)
    const all = await enumerate(page, s.scope)
    expect(all.length, `「${s.name}」一个控件都没枚举到：枚举器或界面坏了`).toBeGreaterThanOrEqual(s.min)
    for (const sub of s.minIn ?? []) {
      const n = (await enumerate(page, sub.scope)).length
      expect(n, `「${s.name}」的 ${sub.scope} 里只枚举到 ${n} 个控件（下限 ${sub.min}）：这块区域没被覆盖到`).toBeGreaterThanOrEqual(sub.min)
    }
    const skipped = all.filter((c) => skipOf(c))
    const todo = all.filter((c) => !skipOf(c)).slice(0, s.max ?? MAX_PROBES)
    const results: ProbeResult[] = []
    let fresh = true
    let last = '（开头）'
    const reprepare = async () => {
      try {
        await s.prepare(page, a, false)
      } catch (e) {
        throw new Error(`上一个点击「${last}」之后回不到新鲜状态：${String(e)}`)
      }
    }
    for (const c of todo) {
      if (!fresh) await reprepare()
      last = c.key
      const r = await probe(page, w, c, { scope: s.scope })
      results.push(r)
      // 没反应的点击不改页面，下一个可以接着点；有反应的重载回到新鲜状态
      fresh = r.signals.length === 0 && !r.stale
    }
    for (const c of todo.filter((x) => s.shiftRoles?.some((r) => x.key.startsWith(`${r}|`)))) {
      if (!fresh) await reprepare()
      last = `${c.key} +Shift`
      const r = await probe(page, w, c, { scope: s.scope, modifier: 'Shift' })
      results.push(r)
      fresh = r.signals.length === 0 && !r.stale
    }
    const { stale } = summarize(results)
    // 个别控件因前面的点击改了持久化设置而不在了没关系；多了说明「新鲜状态」没做到，探测不可信
    expect(stale, `「${s.name}」有 ${stale} 个控件在新鲜状态下找不到：重置没做干净`).toBeLessThanOrEqual(Math.max(2, Math.floor(todo.length / 5)))
    console.log(
      `[dead-clicks] ${s.name}: 枚举 ${all.length}，探测 ${results.length}，登记跳过 ${skipped.length}，没反应 ${summarize(results).dead.length}，找不到 ${summarize(results).stale}\n` +
        results.map((r) => `  ${r.stale ? 'STALE' : r.signals.length ? 'ok  ' : 'DEAD'} ${r.key}${r.nth ? `#${r.nth}` : ''} ${r.signals.join(',')}`).join('\n'),
    )
    // 已知的没反应：按登记放行；登记了却已经有反应的 = 陈旧登记，要删
    const known = KNOWN_DEAD.filter((k) => k.surface === s.name)
    const dead = summarize(results).dead
    const stillDead = known.filter((k) => dead.some((d) => k.key.test(d.key)))
    // `unstable` 的条目有没有反应取决于前面的探测顺序，有反应也不算修好（理由写在条目里）
    const fixed = known.filter((k) => !k.unstable && !stillDead.includes(k) && results.some((r) => !r.stale && r.signals.length > 0 && k.key.test(r.key)))
    expect(fixed.map((k) => k.key.source), '这些已知没反应的控件现在有反应了（修好了）：删掉 KNOWN_DEAD 里对应条目').toEqual([])
    assertNoDeadClicks(s.name, results.filter((r) => !stillDead.some((k) => k.key.test(r.key))))
  })
}

/**
 * 探测器的反证：一页植入的控件，死的必须被抓出来、活的（DOM / 焦点 / 网络 / 对话框 / 剪贴板）必须放行；
 * 气泡、时钟这类「自己就在动」的噪声不能把死按钮洗成活的。不起应用，页面由 `page.route` 供给。
 */
test('探测器反证：植入的死按钮被抓到，会动的按钮放行，气泡与时钟噪声洗不白死按钮', async ({ page }) => {
  const html = `<!doctype html><html><head><meta charset="utf-8"></head><body>
    <p id="clock">0</p>
    <button id="dead">死按钮</button>
    <button id="tipdead" onmouseenter="const t=document.createElement('div');t.setAttribute('data-tooltip','');t.textContent='合并';document.body.appendChild(t)">带气泡的死按钮</button>
    <button id="icondead" aria-label="图标死按钮" onmouseenter="const t=document.createElement('div');t.setAttribute('data-tooltip','');t.textContent='重置';document.body.appendChild(t);this.setAttribute('aria-describedby','tip1');this.setAttribute('data-state','delayed-open')"><svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true"><path d="M2 2h16v16H2z"/></svg></button>
    <button id="live-dom" onclick="document.body.appendChild(Object.assign(document.createElement('p'),{textContent:'已处理'}))">改页面</button>
    <button id="live-focus" onclick="document.getElementById('field').focus()">只移焦点</button>
    <button id="live-net" onclick="fetch('/ping')">只发请求</button>
    <button id="live-dialog" onclick="alert('hi')">弹框</button>
    <button id="live-clip" onclick="navigator.clipboard.writeText('x').catch(()=>{})">只写剪贴板</button>
    <input id="field" aria-label="输入框" />
    <script>let n=0;setInterval(()=>{document.getElementById('clock').textContent=String(++n)},60)</script>
  </body></html>`
  await page.route('http://localhost:4747/**', (r) =>
    r.request().url().endsWith('/ping') ? r.fulfill({ status: 204 }) : r.fulfill({ contentType: 'text/html; charset=utf-8', body: html }),
  )
  const w = watchPage(page)
  const open = async () => {
    await page.goto('http://localhost:4747/')
    await page.waitForTimeout(100)
  }
  await open()
  const controls = await enumerate(page, 'body')
  expect(controls.map((c) => c.key).sort()).toEqual(
    ['button|只发请求|', 'button|图标死按钮|', 'button|只写剪贴板|', 'button|只移焦点|', 'button|带气泡的死按钮|', 'button|弹框|', 'button|改页面|', 'button|死按钮|'].sort(),
  )
  const results: ProbeResult[] = []
  for (const c of controls) {
    await open()
    results.push(await probe(page, w, c, { scope: 'body', observeMs: 700, quietMs: 300 }))
  }
  const verdict = Object.fromEntries(results.map((r) => [r.key.split('|')[1], r.signals.length > 0 ? r.signals.join('+') : 'DEAD']))
  expect(verdict['死按钮'], JSON.stringify(verdict)).toBe('DEAD')
  expect(verdict['带气泡的死按钮'], JSON.stringify(verdict)).toBe('DEAD')
  // 点在图标按钮里的 SVG 上：悬停气泡带来的 aria-describedby / data-state 落在外层按钮上，也要按「控件自己」排除
  expect(verdict['图标死按钮'], JSON.stringify(verdict)).toBe('DEAD')
  expect(verdict['改页面']).toContain('dom')
  expect(verdict['只移焦点']).toContain('focus')
  expect(verdict['只发请求']).toContain('net:')
  expect(verdict['弹框']).toContain('dialog')
  expect(verdict['只写剪贴板']).toContain('clipboard')
  // 把结果交给门禁断言：它必须红，并且点名三个死按钮
  let message = ''
  try {
    assertNoDeadClicks('植入页', results)
  } catch (e) {
    message = String(e)
  }
  expect(message).toContain('3/8')
  expect(message).toContain('死按钮')
  expect(message).toContain('带气泡的死按钮')
  expect(message).toContain('图标死按钮')
})
