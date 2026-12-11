// 交付前走查的界面驱动（Playwright）。由 scripts/beta_walkthrough.py 起；不单独用。
//
//   node scripts/beta_walkthrough_ui.mjs <driver-config.json>
//
// 配置由 Python 侧写：后端地址、样例项目目录、输出目录、授权码（可无）、要跑的步骤。
// 产出：<outDir>/driver-results.json（每步 {id,status:pass|fail|skip,detail,shots,seconds}）与每步浅 / 深各一张截图。
//
// 规矩：
//   * 结论只有 pass / fail / skip，skip 一定带原因；**走不到的界面不是通过**；
//   * 一步里所有判据都量一遍再下结论（不是第一条不过就停），detail 把每条没过的写全；
//   * 选择器只放在下面的 SEL 里，界面改版（多选后的小清单、缺包卡片……）只改这一处；
//   * 不点任何会真联网 / 真登录 / 真退出的东西；订阅那一步靠 Python 侧准备的假命令行。
import { createRequire } from 'node:module'
import fs from 'node:fs'
import path from 'node:path'

const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))
const WEB = path.resolve(import.meta.dirname, '..', 'web')
const { chromium } = createRequire(path.join(WEB, 'package.json'))('@playwright/test')

// ---------------------------------------------------------------- 选择器（唯一一处）
const SEL = {
  rail: (name) => `[data-rail=${name}]`,
  assetList: '[data-asset-list]',
  card: (file, stem) => `[data-card="runtime:${file}#${stem}"]`,
  cardRun: 'svg.icon-play', // 卡片中央的「运行」图标
  cardAdd: /添加到画布/,
  // 准备卡（右下角「准备」浮卡）：初始的「找到 N 个绘图脚本」与缺包后的「确认包名」是同一张卡
  prepCard: '[data-prep-primary]',
  prepClose: '[data-prep-close]',
  inspector: '[data-inspector]',
  figureSvg: '[data-element-svg] svg',
  quickLock: '[data-premium-lock="quick-layout"]',
  quickButton: '[data-quick-layout] button',
  canvasObject: '[data-object-id]',
  // 数据页
  dataRow: '[data-studio-file]',
  dataFolder: '[data-studio-folder]',
  dataTree: '[role=tree]',
  // 多选之后出现的小清单（另一条分支正在改它：改版后只改这里）
  // fix/data-multiselect-menu 起，这两项在紧挨最后点的那一行的小清单里（role=menuitem）；旧界面里是抽屉里的按钮。属性名两边相同，所以不带容器也认得
  batchMenu: '[data-studio-batch-menu]',
  batchEach: '[data-studio-batch-run]', // 分别作图
  batchMerge: '[data-studio-batch-merge]', // 合并作图
  candidateOk: '[data-candidate-image=ok]',
  groupProblem: '[data-studio-group-problem]',
  aiPill: '[data-data-connect], [data-data-ai-choice]', // 数据抽屉左下角那颗「用 Claude 分析数据」
  // 缺包修复入口：卡片（现在是准备卡的「确认包名」；另一条分支改成专门的缺包卡后加在这里）
  repairEntries: ['[data-prep-primary]', '[data-dep-repair]', '[data-missing-package-card] button'],
  repairWords: /包名|安装|修复|依赖|缺/,
  repairConfirmOrigins: '[data-prep-primary=confirm_origins]', // 「确认包名」
  originVerify: /核对包名/, // 确认包名窗里的按钮
  originInstall: '[data-origin-primary=confirm]', // 核对完之后的「确认并安装」
  prepRunWhenReady: '[data-prep-primary=run_when_ready]', // 装好之后的「打开并运行」
  prepLater: '[data-prep-later]', // 准备卡上的「稍后」
  scriptPrepStatus: '[data-script-prep-status]', // 脚本清单里那一行的「待确认包名」状态
  // 样式 / 配色
  styleScope: (v) => `[data-style-scope-switch] [data-value="${v}"]`,
  paletteSection: '[data-palette-section]',
  paletteTrigger: '[data-palette-section] [data-palette-scheme] [data-select-trigger]',
  paletteOption: (id) => `[data-select-option="${id}"]`,
  // 设置 / AI 连接
  settingsSection: (s) => `[data-section=${s}]`,
  vendorRow: (id) => `[data-connect-vendor="${id}"]`,
  vendorExpand: (id) => `[data-connect-vendor="${id}"] [data-connect-action=methods]`, // 带多种连接方式的厂商，点右侧的箭头展开（更换账号 / 断开在里面）
  vendorReady: '[data-connect-state="ready"]',
  disconnect: '[data-connect-disconnect]',
  confirmDialog: '[role=alertdialog], [role=dialog]',
}

// 设置里 Claude 那一行的厂商 id（界面里叫 Claude，id 是 anthropic）
const VENDOR_CLAUDE = 'anthropic'
const VIEWPORT = { width: 1440, height: 900 }
// 与 web/e2e/fixtures.ts 的 COMPLETED_ONBOARDING 同一格（教程纪元 ONBOARDING_FLOW_VERSION = 5）：走查测的是用户路径，不是新手引导
const HINTS = ['fit_canvas', 'edge_crop', 'ruler_guides', 'shift_axis', 'no_snap', 'arrow_nudge', 'shift_rotate', 'dblclick_text', 'shift_draw', 'space_pan', 'shift_multi', 'shortcut_help', 'quick_layout']
const ONBOARDING_DONE = JSON.stringify({
  schemaVersion: 1, flowVersion: 5, status: 'completed', currentStep: null, completedSteps: [], skippedSteps: [], hintSeen: {},
  hintStats: Object.fromEntries(HINTS.map((k) => [k, { shows: 0, lastAt: 0, done: true }])), startedAt: 1, completedAt: 2,
  tutorialProjectId: null, tutorialDocumentId: null, pausedBy: null, welcomeSeenAt: 1,
})

const OUT = cfg.outDir
const RESULTS = path.join(OUT, 'driver-results.json')
const results = []
const save = () => fs.writeFileSync(RESULTS, JSON.stringify({ steps: results }, null, 2))

class Skip extends Error {}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const short = (e) => String(e?.message ?? e).split('\n')[0].slice(0, 300)

/** 一步里的判据：全量得出、一起报。 */
function checks() {
  const bad = []
  const notes = []
  return {
    ok: (cond, msg) => { if (!cond) bad.push(msg); return !!cond },
    note: (msg) => notes.push(msg),
    verdict: (okMsg) => (bad.length ? { status: 'fail', detail: [...bad, ...notes].join('；') } : { status: 'pass', detail: [okMsg, ...notes].filter(Boolean).join('；') }),
  }
}

/** 项目绑在标签页上：要切项目就先登记到「最近」，再在项目列表里点它（光 /api/projects/open 之后刷新不会切过去） */
async function switchProject(page, dir) {
  const name = path.basename(dir)
  const label = async () => (await page.locator('[data-project-switcher]').getAttribute('aria-label').catch(() => '')) || ''
  if ((await label()).includes(name)) return true
  await api(page, 'POST', '/api/projects/open', { path: dir, default: false })
  await page.locator(SEL.rail('workspace')).click()
  await page.getByText(name, { exact: false }).first().click()
  for (let i = 0; i < 20; i++) { await sleep(500); if ((await label()).includes(name)) return true }
  return false
}

async function home(page, dir = cfg.projectDir) {
  await page.goto(cfg.baseURL)
  await page.locator(SEL.rail('assets')).waitFor({ timeout: 60_000 })
  await sleep(1500)
  if (!(await switchProject(page, dir))) throw new Skip(`没能把当前项目切到 ${path.basename(dir)}（登记到「最近」后在项目列表里点它，界面仍停在别的项目）`)
  await sleep(1500)
  if (!(await page.locator(SEL.assetList).count())) await page.locator(SEL.rail('assets')).click()
  await sleep(1000)
}

async function openRail(page, name, waitFor) {
  await page.locator(SEL.rail(name)).click()
  if (waitFor) await page.locator(waitFor).first().waitFor({ timeout: 60_000 })
}

async function ensureAssets(page) {
  if (!(await page.locator(SEL.assetList).count())) await page.locator(SEL.rail('assets')).click()
  await page.locator(SEL.assetList).waitFor({ timeout: 30_000 })
}

async function dismissPrepCard(page) {
  const close = page.locator(SEL.prepClose)
  if (await close.count()) await close.first().click().catch(() => {})
}

async function runScriptCard(page, file) {
  await ensureAssets(page)
  const card = page.locator(SEL.card(file, file.replace(/\.py$/, '')))
  await card.scrollIntoViewIfNeeded()
  await card.locator(SEL.cardRun).first().click()
}

async function api(page, method, url, body) {
  return page.evaluate(async ([m, u, b]) => {
    const r = await fetch(u, { method: m, headers: { 'content-type': 'application/json' }, body: b ? JSON.stringify(b) : undefined })
    let j = null
    try { j = await r.json() } catch { /* 没有正文 */ }
    return { status: r.status, body: j }
  }, [method, url, body ?? null])
}

const BAR_SCRIPTS = ['bars_stacked_pct.py', 'bars_grouped_long_titles.py', 'bars_value_labels_edge.py', 'bars_rotated_annot_log.py']

// ---------------------------------------------------------------- W1 一键排版（Pro）
async function quickLayout(page) {
  await home(page)
  const locked = (await page.locator(SEL.quickLock).count()) > 0
  if (locked && !cfg.licenseCode) {
    throw new Skip('「一键排版」是 Pro 功能（工具条上带锁），没有用 --license-code 给授权码；没有授权码就不执行这一步。柱状图脚本本身能不能出图见 W4')
  }
  let activated = false
  try {
    if (locked) {
      const r = await api(page, 'POST', '/api/license/activate', { code: cfg.licenseCode })
      activated = r.status < 400
      if (!activated) throw new Skip(`授权码激活没成功（HTTP ${r.status}）；没有 Pro 就不执行这一步`)
      await page.reload()
      await page.locator(SEL.rail('assets')).waitFor({ timeout: 60_000 })
      await sleep(1500)
      if (await page.locator(SEL.quickLock).count()) throw new Skip('激活之后「一键排版」仍然带锁（Pro 组件没装上？）；不执行这一步')
    }
    return await quickLayoutSteps(page)
  } finally {
    // 激活会占一个设备名额：走完立刻释放，别把付费授权的席位留在已经删掉的隔离目录里
    if (activated) await api(page, 'POST', '/api/license/release', {}).catch(() => {})
  }
}

async function quickLayoutSteps(page) {
  const c = checks()
  await dismissPrepCard(page)
  // 四张柱状图各跑一次、都放上同一张画布：运行 → 退出图内编辑 → 添加到画布
  for (const file of BAR_SCRIPTS) {
    await runScriptCard(page, file)
    await page.locator(SEL.figureSvg).first().waitFor({ timeout: 120_000 })
    await page.keyboard.press('Escape')
    await ensureAssets(page)
    const card = page.locator(SEL.card(file, file.replace(/\.py$/, '')))
    await card.hover()
    await card.getByRole('button', { name: SEL.cardAdd }).first().click({ force: true })
    await sleep(1500)
  }
  const boxes = async () =>
    page.locator(SEL.canvasObject).evaluateAll((els) => els.map((e) => { const r = e.getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height } }))
  const before = await boxes()
  c.ok(before.length >= 4, `画布上只有 ${before.length} 个对象，不足 4 张图`)
  const quick = page.locator(SEL.quickButton).first()
  await quick.click()
  await sleep(4000)
  const once = await boxes()
  const overlap = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y))
  let bad = 0
  for (let i = 0; i < once.length; i++) for (let j = i + 1; j < once.length; j++) if (overlap(once[i], once[j]) > 4) bad++
  c.ok(bad === 0, `一键排版之后有 ${bad} 对图互相重叠`)
  await quick.click()
  await sleep(4000)
  const twice = await boxes()
  const drift = once.length === twice.length ? Math.max(0, ...once.map((a, i) => Math.max(Math.abs(a.x - twice[i].x), Math.abs(a.y - twice[i].y), Math.abs(a.w - twice[i].w), Math.abs(a.h - twice[i].h)))) : Infinity
  c.ok(drift <= 1, `再点一次「一键排版」，图又动了 ${drift === Infinity ? '（对象个数变了）' : drift.toFixed(1) + ' px'}：没有收敛`)
  return c.verdict(`4 张柱状图排版后无重叠，再排一次不再移动（${once.length} 个对象）`)
}

// ---------------------------------------------------------------- W2 多选数据文件、合并
async function mergeData(page) {
  await home(page)
  await dismissPrepCard(page)
  await openRail(page, 'data', SEL.dataRow)
  const c = checks()
  const series = page.locator(`${SEL.dataRow}[title^="merge_"]`)
  await series.first().waitFor({ timeout: 30_000 })
  const n = await series.count()
  if (!c.ok(n === 4, `数据清单里 merge_ 开头的文件有 ${n} 份，应是 4 份（a 好认、b 第二行是单位、c 是 GBK、d 好认）`)) return c.verdict()
  const state = () =>
    page.evaluate((s) => [...document.querySelectorAll(s)].map((e) => ({ name: (e.getAttribute('title') || '').split(' · ')[0], kind: e.dataset.kind, sel: e.getAttribute('aria-selected') === 'true' })).filter((r) => r.name.startsWith('merge_')), SEL.dataRow)
  const label = (r) => `${r.name}（界面标成 ${r.kind}）`
  const frame = async (from, to) => {
    await page.keyboard.press('Escape') // 每条判据从干净的选区开始（Esc 清掉多选）
    await sleep(500)
    await series.nth(from).click()
    await sleep(1200)
    await series.nth(to).click({ modifiers: ['Shift'] })
    await sleep(1500)
    return state()
  }
  // 判据一：选区**当中**有认不出的文件（b）——Shift 框住 a–d，四份都该进选区，不许无声略过
  let rows = await frame(0, 3)
  const dropped = rows.filter((r) => !r.sel)
  c.ok(dropped.length === 0, `Shift 从 a 框到 d，选区当中这几份没有被选上：${dropped.map(label).join('、')}；界面没有任何说明`)
  // 判据二：Shift 直接点在认不出的文件（b）上——a、b 都该选上
  const onUnsure = await frame(0, 1)
  const picked = onUnsure.filter((r) => r.sel).map((r) => r.name)
  c.ok(picked.length === 2, `Shift 点在 ${label(onUnsure[1])} 上后，选区是 [${picked.join('、') || '无'}]，应是 a、b 两份（现在只是把它当单击打开，前面的选区丢了）`)
  // 合并本身：回到 a–d，按此刻选上的合并
  rows = await frame(0, 3)
  const chosen = rows.filter((r) => r.sel)
  const merge = page.locator(SEL.batchMerge)
  if (!c.ok((await merge.count()) > 0, '多选之后没有出现「合并作图」')) return c.verdict()
  c.ok((await page.locator(SEL.batchEach).count()) > 0, '多选之后没有出现「分别作图」')
  await merge.first().click()
  const outcome = await Promise.race([
    page.locator(SEL.candidateOk).first().waitFor({ timeout: 90_000 }).then(() => 'drawn'),
    page.locator(SEL.groupProblem).first().waitFor({ timeout: 90_000 }).then(() => 'problem'),
  ]).catch(() => 'timeout')
  if (outcome === 'drawn') c.note(`合并作图本身：选上的 ${chosen.length} 份合并后画出了图`)
  if (outcome === 'problem') c.ok(false, `合并作图没画出来：${(await page.locator(SEL.groupProblem).first().innerText()).replace(/\s+/g, ' ')}`)
  else c.ok(outcome === 'drawn', '合并作图 90 s 内既没画出图也没说原因')
  return c.verdict('四份数据（含 GBK、含单位行）都被 Shift 选上，并合并画出了一张图')
}

// ---------------------------------------------------------------- W3 缺包：不开检查器就能到修复入口
async function missingPackage(page) {
  await home(page)
  await dismissPrepCard(page)
  const c = checks()
  await runScriptCard(page, 'missing_pkg_invented.py')
  // 等一个可见的、检查器之外的修复入口
  const find = () =>
    page.evaluate(([sels, words, insp]) => {
      for (const s of sels) {
        for (const el of document.querySelectorAll(s)) {
          const r = el.getBoundingClientRect()
          if (!r.width || !r.height) continue
          if (el.closest(insp)) continue
          const text = (el.innerText || el.getAttribute('aria-label') || '').trim()
          const card = el.closest('[data-prep-card], [role=dialog], section, div')
          const blob = text + ' ' + (card?.innerText || '').slice(0, 300)
          if (new RegExp(words).test(blob)) return { sel: s, text }
        }
      }
      return null
    }, [SEL.repairEntries, SEL.repairWords.source, SEL.inspector])
  let hit = null
  for (let i = 0; i < 180 && !hit; i++) { hit = await find(); if (!hit) await sleep(500) }
  c.ok(!!hit, '运行缺包脚本 90 s 内，检查器之外没有出现任何带「包名 / 安装 / 修复 / 依赖」字样的可点入口')
  // 点了「稍后」把卡收起来之后，入口不能就此消失：脚本清单里该有一行状态（或卡片仍在），仍在检查器之外
  if (hit) {
    await page.locator(SEL.prepLater).first().click().catch(() => {})
    await sleep(1200)
    const still = (await page.locator(SEL.scriptPrepStatus).count()) + (await find() ? 1 : 0)
    c.ok(still > 0, '点「稍后」收起准备卡之后，检查器之外再也找不到缺包的任何入口或状态')
  }
  return c.verdict(hit ? `检查器之外出现了入口「${hit.text}」（${hit.sel}），全程没点过检查器；点「稍后」后脚本清单里仍有「待确认包名」状态` : '')
}

// ---------------------------------------------------------------- W3b 缺包：完整修复（要联网）
async function repairPackage(page) {
  // 联网是前置条件：没网就是未执行，绝不当通过
  try {
    const r = await fetch('https://pypi.org/simple/humanize/', { method: 'HEAD', signal: AbortSignal.timeout(10_000) })
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
  } catch (e) {
    throw new Skip(`连不上 PyPI（${short(e)}）：缺包的一键修复要联网安装，没有网络就不执行这一步`)
  }
  await home(page)
  await dismissPrepCard(page)
  const c = checks()
  await runScriptCard(page, 'missing_pkg_repairable.py')
  // 前置：这个包在隔离环境里确实缺——第一次运行不能直接画出图
  let first = null
  for (let i = 0; i < 180 && !first; i++) {
    if (await page.locator(SEL.figureSvg).count()) first = 'rendered'
    else if (await page.locator(SEL.repairConfirmOrigins).count()) first = 'missing'
    else await sleep(500)
  }
  if (first === 'rendered') throw new Skip('前置条件不成立：脚本第一次运行就画出了图，说明隔离环境里已经有 humanize（被测应用找到了别的 Python？），不能证明修复')
  if (!first) throw new Skip('前置条件无法确认：90 s 内既没画出图，也没出现缺包的入口')
  // 用户看到的入口（准备卡的「确认包名」）：必须在检查器之外
  const entry = page.locator(SEL.repairConfirmOrigins).first()
  c.ok(await entry.evaluate((el, insp) => !el.closest(insp), SEL.inspector), '缺包入口在检查器里面')
  await entry.click()
  await page.getByRole('button', { name: SEL.originVerify }).click()
  await page.locator(SEL.originInstall).waitFor({ timeout: 90_000 })
  await page.locator(SEL.originInstall).click()
  const ready = page.locator(SEL.prepRunWhenReady)
  if (!c.ok(await ready.waitFor({ timeout: 240_000 }).then(() => true, () => false), '确认并安装之后 240 s 内没有走到「可以运行」（安装没完成或失败）')) return c.verdict()
  await ready.click()
  const drawn = await page.locator(SEL.figureSvg).first().waitFor({ timeout: 180_000 }).then(() => true, () => false)
  c.ok(drawn, '安装完成、点「打开并运行」之后 180 s 内没有画出图')
  if (drawn) {
    // 图里的字是矢量路径、没有文字节点：认图内元素面板里「标题 5.6 million」那一行
    const text = await page.evaluate(() => document.body.innerText)
    c.ok(text.includes('5.6 million'), '图画出来了，但看不到 humanize 算出来的标题「5.6 million」（脚本没有真的用上装好的包？）')
  }
  return c.verdict('缺包 → 确认包名 → 核对 → 确认并安装 → 打开并运行，图里有 humanize 算出的「5.6 million」；是否装进隔离的数据目录由 Python 侧再核')
}

// ---------------------------------------------------------------- W4 柱状图改配色
const OKABE = ['#e69f00', '#56b4e9', '#009e73', '#f0e442']
async function paletteBars(page) {
  await home(page)
  await dismissPrepCard(page)
  const c = checks()
  await runScriptCard(page, 'bars_value_labels_edge.py')
  await page.locator(SEL.figureSvg).first().waitFor({ timeout: 120_000 })
  await sleep(1500)
  const fills = () =>
    page.evaluate((sel) => {
      const o = {}
      const hex = (v) => { const m = /rgb\((\d+),\s*(\d+),\s*(\d+)\)/.exec(v); return m ? '#' + [m[1], m[2], m[3]].map((x) => Number(x).toString(16).padStart(2, '0')).join('') : v }
      document.querySelectorAll(sel + ' path, ' + sel + ' rect').forEach((e) => { const f = hex(getComputedStyle(e).fill); o[f] = (o[f] || 0) + 1 })
      return o
    }, SEL.figureSvg)
  const before = await fills()
  const ORIGINAL = ['#888888', '#0b6bb0', '#0a9444', '#a51c5b']
  c.ok(ORIGINAL.every((k) => before[k]), `改配色前，图里没有脚本里写的四种柱子颜色（量到：${Object.keys(before).join(' ')}）`)
  await openRail(page, 'style')
  await page.locator(SEL.styleScope('canvas')).click()
  await page.locator(SEL.paletteSection).waitFor({ timeout: 30_000 })
  await page.locator(SEL.paletteTrigger).click()
  await page.locator(SEL.paletteOption('okabe-ito')).click()
  let after = before
  for (let i = 0; i < 40; i++) { await sleep(500); after = await fills(); if (OKABE.every((k) => after[k])) break }
  const left = ORIGINAL.filter((k) => after[k])
  c.ok(OKABE.every((k) => after[k]), `选了 Okabe–Ito 之后，柱子没有换成方案的四种颜色（量到：${Object.keys(after).join(' ')}）`)
  c.ok(left.length === 0, `选了方案之后，原来的颜色 ${left.join(' ')} 还留在图里`)
  return c.verdict('柱子的填充色由脚本里的四种换成了 Okabe–Ito 的四种，原色一个不剩')
}

// ---------------------------------------------------------------- W5 断开订阅（假命令行）
async function aiDisconnect(page) {
  await home(page)
  await dismissPrepCard(page)
  await page.locator(SEL.rail('settings')).click()
  await page.locator(SEL.settingsSection('ai')).click()
  const row = page.locator(SEL.vendorRow(VENDOR_CLAUDE))
  await row.waitFor({ timeout: 30_000 })
  let ready = await row.locator(SEL.vendorReady).count()
  for (let i = 0; i < 20 && !ready; i++) { await sleep(500); ready = await row.locator(SEL.vendorReady).count() }
  if (!ready) throw new Skip('前置条件不成立：假的 claude 命令行没有被识别成「已连接」，没有可断开的订阅')
  const c = checks()
  await page.locator(SEL.vendorExpand(VENDOR_CLAUDE)).click()
  await page.locator(SEL.disconnect).first().click()
  const dialog = page.locator(SEL.confirmDialog).last()
  await dialog.waitFor({ timeout: 15_000 })
  c.ok(/断开/.test(await dialog.innerText()), '点「断开」后没有出现确认窗')
  await dialog.getByRole('button', { name: '断开' }).click()
  let still = 1
  for (let i = 0; i < 30 && still; i++) { await sleep(500); still = await row.locator(SEL.vendorReady).count() }
  c.ok(still === 0, '确认断开 15 s 后，Claude 那一行仍是「已连接」')
  return c.verdict('订阅断开，Claude 那一行不再是「已连接」（命令行是否被调用由 Python 侧再核）')
}

// ---------------------------------------------------------------- W6 64 个文件的文件夹，清单滚到底
async function manyFiles(page) {
  await home(page, cfg.manyDir)
  const c = checks()
  await dismissPrepCard(page)
  await openRail(page, 'data', SEL.dataRow)
  await sleep(3000)
  // 展开所有收着的文件夹
  for (let i = 0; i < 10; i++) {
    const closed = page.locator(`${SEL.dataFolder}[data-studio-expanded="false"]`)
    if (!(await closed.count())) break
    await closed.first().click()
    await sleep(300)
  }
  const total = await page.locator(SEL.dataRow).count()
  c.ok(total >= 50, `清单里只有 ${total} 个数据文件，生成的文件夹有 60 个`)
  const tree = page.locator(SEL.dataTree).filter({ has: page.locator(SEL.dataRow) }).first()
  await tree.evaluate((el) => { el.scrollTop = el.scrollHeight })
  await sleep(1000)
  const m = await page.evaluate(([treeSel, rowSel, pillSel]) => {
    const tr = [...document.querySelectorAll(treeSel)].find((t) => t.querySelector(rowSel))
    const rows = [...tr.querySelectorAll(rowSel)]
    const last = rows[rows.length - 1].getBoundingClientRect()
    const t = tr.getBoundingClientRect()
    const pill = [...document.querySelectorAll(pillSel)].map((e) => e.getBoundingClientRect()).find((r) => r.width && r.height) || null
    const hit = document.elementFromPoint(last.x + last.width / 2, last.y + last.height / 2)
    return { scrollable: tr.scrollHeight > tr.clientHeight, atEnd: Math.abs(tr.scrollTop + tr.clientHeight - tr.scrollHeight) <= 2, last: { top: last.top, bottom: last.bottom, x: last.x, w: last.width }, tree: { top: t.top, bottom: t.bottom }, pill, hitIsPill: !!hit?.closest(pillSel), hitIsLastRow: !!hit?.closest(rowSel) }
  }, [SEL.dataTree, SEL.dataRow, SEL.aiPill])
  c.ok(m.scrollable && m.atEnd, `清单没能滚到底（scrollable=${m.scrollable} atEnd=${m.atEnd}）`)
  c.ok(m.last.top >= m.tree.top - 1 && m.last.bottom <= m.tree.bottom + 1, `最后一行没有完整落在清单可视范围内（行 ${m.last.top.toFixed(0)}–${m.last.bottom.toFixed(0)}，清单 ${m.tree.top.toFixed(0)}–${m.tree.bottom.toFixed(0)}）`)
  if (m.pill) {
    const hitsPill = !(m.last.bottom <= m.pill.top || m.last.top >= m.pill.bottom || m.last.x + m.last.w <= m.pill.left || m.last.x >= m.pill.right)
    c.ok(!hitsPill && !m.hitIsPill, `滚到底后，最后一行被左下角「用 AI 分析数据」的胶囊压住（行 ${m.last.top.toFixed(0)}–${m.last.bottom.toFixed(0)}，胶囊 ${m.pill.top.toFixed(0)}–${m.pill.bottom.toFixed(0)}）`)
  } else c.note('这一刻页面上没有 AI 胶囊（没有连接 AI 时不出现），遮挡一项未量')
  return c.verdict(`清单共 ${total} 个数据文件，滚到底最后一行完整可见、没被压住`)
}

// ---------------------------------------------------------------- 主流程
const STEP_FUNCS = {
  'quick-layout': quickLayout,
  'merge-data': mergeData,
  'missing-package': missingPackage,
  'repair-package': repairPackage,
  'palette-bars': paletteBars,
  'ai-disconnect': aiDisconnect,
  'many-files': manyFiles,
}

async function shootBoth(page, id) {
  const shots = []
  for (const scheme of ['light', 'dark']) {
    try {
      await page.emulateMedia({ colorScheme: scheme })
      await sleep(900)
      const name = `${id}-${scheme}.png`
      await page.screenshot({ path: path.join(OUT, name) })
      shots.push(name)
    } catch { /* 页面已经没了：少一张，不影响结论 */ }
  }
  return shots
}

let browser
try {
  browser = await chromium.launch({ headless: !cfg.headed })
} catch (e) {
  for (const id of cfg.steps) results.push({ id, status: 'skip', detail: `浏览器没起来（${short(e)}）；可能没装 Playwright 的 chromium：在 web/ 里 pnpm exec playwright install chromium`, shots: [] })
  save()
  process.exit(0)
}

for (const id of cfg.steps) {
  const t0 = Date.now()
  const ctx = await browser.newContext({ viewport: VIEWPORT, locale: 'zh-CN', colorScheme: 'light' })
  await ctx.addInitScript((blob) => {
    try { if (localStorage.getItem('tavotto.onboarding') === null) localStorage.setItem('tavotto.onboarding', blob) } catch { /* about:blank */ }
  }, ONBOARDING_DONE)
  const page = await ctx.newPage()
  page.setDefaultTimeout(30_000)
  let r
  try {
    r = await STEP_FUNCS[id](page)
  } catch (e) {
    r = e instanceof Skip ? { status: 'skip', detail: e.message } : { status: 'fail', detail: `步骤中途出错：${short(e)}` }
  }
  r.shots = await shootBoth(page, id)
  r.id = id
  r.seconds = (Date.now() - t0) / 1000
  results.push(r)
  save()
  console.log(`[${r.status}] ${id} ${r.detail}`)
  await ctx.close()
}
await browser.close()
save()
