// 新手引导（ADR 0229）助手站左栏的真实排版检查：在几种窗口尺寸下走到助手站，量左栏有没有出滚动、四件事用的是哪一档、
// 各档该出现的元素在不在、主按钮有没有被挤出左栏。依赖真实布局（字体、换行、媒体查询），jsdom 判不了，所以是一个本地脚本，不进 CI。
// 各高度档的「该用哪一档、该出现哪些元素」另在 vitest（storyModel.test.ts / storyOnboarding.test.tsx）里看护。
//
// 用法（在 web/ 下，先起一个开发服务器，例如 `pnpm vite --port 5631 --strictPort`）：
//   STORY_URL=http://127.0.0.1:5631 node scripts/story-left-fit.mjs
// 环境变量：
//   STORY_URL    开发服务器地址（必填；页面默认 /story-preview.html，只在 vite 开发服务器上可达）
//   STORY_PAGE   页面路径（默认 /story-preview.html）
//   STORY_SIZES  逗号分隔的 宽x高（默认 1024x680,1280x800,1440x900,1024x600,1024x560,900x680）
//   STORY_THEME  light / dark（默认 light）
//   STORY_LOCALE 浏览器语言（默认 zh-CN）
//   STORY_FAKE   默认 1：拦下能力表与许可状态两个接口、不让舞台接引擎（精修按离线版走过去），换成「最满」的一份（厂商齐全、「从数据到图」开着、许可可用，
//                即四件事四格 + 连接区四行），量的是最紧的情形；设 0 则用真实后端（或没有后端）的样子
//   STORY_PRO    默认 1（许可可用 → 连接区第一层有高级版那一行）；设 0 时没有那一行
//   STORY_DATA_FIGURE  默认 1；设 0 时假能力表里「从数据到图」关着（四件事三格，两列 2 + 1）
//   STORY_SHOTS  给了目录就在每个尺寸量完后截三张图（未连接 / 第三层 Key 表单 / 已连接）
// 每个尺寸量三态：未连接第一层 → 第二、三层（Key 表单）→ 已连接收起态（换成带一条可用连接的假能力表、让页面重读一次）。
// 判：左栏不出滚动；第一层的行不被截；外发说明（连接区下方的脚注）在视口内、没被左栏裁切（≥1024×680 必须，更矮只报告）；
// 已连接收起态的说明同样可见；主按钮在未连接 / 已连接两态的 top 一致（±1px）；四件事的档、列数、说明落在两行内且末行不少于 3 个字；
// 助手站标题不把「交给」拆到两行；第一行左侧的短句不折行；第三层 Key 表单的「连接」在连接区可见范围内。
// 退出码：0 = 全部尺寸都过；1 = 有尺寸不过（逐条打印原因）；2 = 走不到助手站 / 页面打不开。
//
// 不发模型请求、不点登录、不填 Key：只点引导自己的「继续」「跳过这一步」。没有后端时精修站会在约 8 秒后退回离线版，脚本照样能走过去。
// 拦接口只在这个脚本的浏览器页面里生效（`page.route`），不碰任何后端与本机配置；夹具取自 `src/components/settings/testCaps.ts`。
import { chromium } from '@playwright/test'

const BASE = process.env.STORY_URL
if (!BASE) {
  console.error('STORY_URL 未设置：指向一个 vite 开发服务器（例如 http://127.0.0.1:5631）')
  process.exit(2)
}
const PAGE = (process.env.STORY_PAGE ?? '/story-preview.html') + (process.env.STORY_LOCALE === 'en-US' ? '?locale=en-US' : '')
const THEME = process.env.STORY_THEME === 'dark' ? 'dark' : 'light'
const LOCALE = process.env.STORY_LOCALE ?? 'zh-CN'
const FAKE = process.env.STORY_FAKE !== '0'
const SIZES = (process.env.STORY_SIZES ?? '1024x680,1280x800,1440x900,1024x600,1024x560,900x680').split(',').map((s) => {
  const [w, h] = s.trim().split('x').map(Number)
  return { w, h }
})
/** 与 `storyModel.ts` 的 TASK_TIER_QUERY 同一组阈值 */
const tierFor = (h) => (h <= TIER_ROW ? 'row' : h <= (process.env.STORY_PRO === '0' || !FAKE ? TIER_NAMES : TIER_NAMES_PRO) ? 'names' : 'full')

const LICENSE_ON = process.env.STORY_PRO === '0' ? { enabled: false } : { enabled: true, licensed: false, state: 'none', features: [], exp: null, email_hint: '', needs_refresh: false }

/** 「最满」的能力表：在页面里按测试夹具造出来（与 vitest 用的是同一份形状）；`connected` = 带一条可用的 DeepSeek 连接 */
async function fakeCaps(page, connected = false) {
  return page
    .evaluate(async (withConn) => {
      const m = await import('/src/components/settings/testCaps.ts')
      const caps = m.connectCapsOf(withConn ? [m.connection('deepseek', { label: 'DeepSeek' })] : [], { data_figure_enabled: true })
      // 1.0 默认（SIWC 开）：ChatGPT 那一家走「Continue with ChatGPT」（夹具里那一家是旧的命令行登录，按钮文字是「登录」）
      caps.vendors = caps.vendors.map((v) =>
        v.id === 'chatgpt'
          ? { ...v, connect: 'siwc', methods: [{ id: 'chatgpt:siwc', kind: 'siwc', label_key: 'method.chatgptPlan', connection_id: 'siwc:chatgpt', available: true }] }
          : v,
      )
      return caps
    }, connected)
    .then((caps) => ({ ...caps, data_figure_enabled: process.env.STORY_DATA_FIGURE !== '0' }))
}
/** 阈值从源码里读（`storyModel.ts` 的 TASK_TIER_QUERY），不在这里抄第二份 */
let TIER_NAMES = 799
let TIER_NAMES_PRO = 859
let TIER_ROW = 719

/**
 * 舞台里那张图：画布坐标下的大小（即画布缩放），以及在屏幕上是否完整落在画布可见区（画布减去右栏）与舞台画框里
 */
async function stageFigure(page) {
  const f = page.frames().find((x) => x.url().includes('stage=1'))
  if (!f) return null
  const inner = await f.evaluate(() => {
    const st = document.querySelector('[data-canvas-stage]')?.getBoundingClientRect()
    // 画布上最大的那个对象就是那张图（离线版的精修会在图上放一段文字，它也是一个对象）
    const fig = [...document.querySelectorAll('[data-canvas-stage] [data-object-id]')]
      .map((e) => e.getBoundingClientRect())
      .sort((a, b) => b.width * b.height - a.width * a.height)[0]
    const insp = document.querySelector('[data-inspector-panel]')?.getBoundingClientRect()
    if (!st || !fig) return null
    const right = Math.min(st.right, insp ? insp.left : st.right)
    return { inside: fig.left >= st.left - 1 && fig.top >= st.top - 1 && fig.right <= right + 1 && fig.bottom <= st.bottom + 1, fig: [fig.left, fig.top, fig.right, fig.bottom] }
  })
  if (!inner) return null
  return page.evaluate((r) => {
    const ifr = document.querySelector('[data-story-window] iframe')
    const box = ifr.getBoundingClientRect()
    const k = box.width / ifr.offsetWidth
    const frame = document.querySelector('[data-story-frame]')?.getBoundingClientRect() ?? box
    const [l, t, rr, b] = r.fig.map((v, i) => (i % 2 === 0 ? box.left : box.top) + v * k)
    const inFrame = l >= frame.left - 1 && t >= frame.top - 1 && rr <= frame.right + 1 && b <= frame.bottom + 1 && rr <= window.innerWidth + 1 && b <= window.innerHeight + 1
    // 大小按画布自己的坐标比（镜头会改 iframe 的显示比例，那是取景，不是图的缩放）；可见性按屏幕上的画框判
    return { inside: r.inside && inFrame, w: Math.round(r.fig[2] - r.fig[0]), h: Math.round(r.fig[3] - r.fig[1]) }
  }, inner)
}

/** 等图停稳（连续两次量到同样大小）再量：换站时镜头有一段过渡 */
async function settledFigure(page) {
  let last = null
  for (let i = 0; i < 30; i++) {
    await page.waitForTimeout(300)
    const now = await stageFigure(page)
    if (now && last && now.w === last.w && now.h === last.h && now.inside === last.inside) return now
    last = now
  }
  return last
}

let refineFigure = null
async function walkToAssistant(page) {
  refineFigure = null
  const deadline = Date.now() + 60_000
  // 「从数据到图」关着时第一站没有两选一（只有脚本路）
  if (await page.locator('[data-story-option="data"]').count()) await page.click('[data-story-option="data"]')
  while (Date.now() < deadline) {
    const step = await page.getAttribute('[data-story-step]', 'data-story-step')
    if (step === 'assistant') return true
    // 精修站：记下那张图的大小（助手站演示前后要与它一致）
    const skip = page.locator('[data-story-skip-step]')
    if (await skip.isVisible().catch(() => false)) {
      // 精修站（离线版，「跳过这一步」出现了）：先记下那张图停稳后的大小，助手站演示前后要与它一致
      if (step === 'refine' && !refineFigure) {
        // 退回离线版之后精修站的镜头还要对齐一阵（图平移 / 缩进镜头里的画布那一段）：等它走完再量
        await page.waitForTimeout(6000)
        refineFigure = await settledFigure(page)
        if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${page.viewportSize().width}x${page.viewportSize().height}-refine.png` })
      }
      await skip.click()
      continue
    }
    const next = page.locator('[data-story-next]')
    if (await next.isEnabled().catch(() => false)) {
      await next.click()
      await page.waitForTimeout(700)
      continue
    }
    // 离线脚本路的精修：先挑一个图例位置，「继续」才可按
    const opt = page.locator('[data-story-step="refine"] [data-story-option]').first()
    if (await opt.isVisible().catch(() => false)) {
      await opt.click()
      await page.waitForTimeout(900)
      continue
    }
    await page.waitForTimeout(500)
  }
  return false
}

async function measure(page) {
  return page.evaluate(() => {
    const q = (s) => document.querySelector(s)
    const rectOf = (s) => q(s)?.getBoundingClientRect() ?? null
    const story = q('[data-story]')
    const layerScroll = q('[data-connect-layered="root"] [data-connect-layer-scroll]')
    const left = q('[data-story-left]')
    const stepEl = q('[data-story-step]')
    const tasks = q('[data-story-tasks]')
    const next = q('[data-story-next]')
    const leftBox = left.getBoundingClientRect()
    const stepBox = stepEl.getBoundingClientRect()
    const nextBox = next?.getBoundingClientRect()
    const overflowX = [...document.querySelectorAll('[data-story-task-name], [data-story-task-hint]')].filter((el) => el.scrollWidth > el.clientWidth + 1).length
    /** 一个元素里文字的各行：按行顶分组，回每行的宽度与字数 */
    const lines = (el) => {
      const out = []
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
      for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        for (let i = 0; i < n.data.length; i++) {
          const r = document.createRange()
          r.setStart(n, i)
          r.setEnd(n, i + 1)
          const box = r.getClientRects()[0]
          if (!box || box.width === 0) continue
          const top = Math.round(box.top)
          let line = out.find((l) => Math.abs(l.top - top) <= 3)
          if (!line) out.push((line = { top, chars: 0, text: '' }))
          line.chars++
          line.text += n.data[i]
        }
      }
      return out.sort((x, y) => x.top - y.top)
    }
    const note = q('[data-story-below] > [data-connect-outbound]')
    const noteBox = note?.getBoundingClientRect()
    const hints = [...document.querySelectorAll('[data-story-task-hint]')].map((el) => {
      const ls = lines(el)
      return { clamped: el.scrollHeight > el.clientHeight + 1, lines: ls.length, last: ls.at(-1)?.text.trim() ?? '' }
    })
    const h1 = q('[data-story-step] h1')
    const h1Lines = h1 ? lines(h1).map((l) => l.text) : []
    const sub = q('[data-connect-starter="subscription"] span.flex-1')
    return {
      // 前置条件：引导层铺满窗口（否则左栏高度跟着内容走，「不出滚动」恒真）
      fills: Math.abs(story.getBoundingClientRect().height - window.innerHeight) <= 1,
      rootRows: document.querySelectorAll('[data-connect-layered="root"] [data-connect-starter]').length,
      // 第一层的几行（含高级版那一行）必须不滚动就整行可见
      rowsCut: (() => {
        const rows = [...document.querySelectorAll('[data-connect-layered="root"] [data-connect-starter]')]
        if (!layerScroll || rows.length === 0) return 0
        const box = layerScroll.getBoundingClientRect()
        return Math.max(0, Math.round(Math.max(...rows.map((r) => r.getBoundingClientRect().bottom)) - box.bottom))
      })(),
      // 外发说明（连接区下方的脚注）：没隐去、整块在视口内、没被左栏的内容区裁切
      outboundVisible:
        !!note &&
        !note.hasAttribute('data-hidden') &&
        noteBox.height > 0 &&
        noteBox.top >= stepBox.top - 1 &&
        noteBox.bottom <= stepBox.bottom + 1 &&
        noteBox.bottom <= leftBox.bottom + 1 &&
        noteBox.bottom <= window.innerHeight,
      // 标题与站名线路下的小字（各站结果）：标题上沿要在最低的那行小字下面（不重叠）
      titleGap: (() => {
        const h1 = rectOf('[data-story-step] h1')
        const results = [...document.querySelectorAll('[data-story-station-result]')].map((e) => e.getBoundingClientRect().bottom)
        if (!h1 || results.length === 0) return null
        return Math.round(h1.top - Math.max(...results))
      })(),
      // 最底一行与它上面的脚注之间的空隙
      bottomGap: (() => {
        const bottom = rectOf('[data-story-bottom]')
        const notes = [...document.querySelectorAll('[data-connect-outbound]')].map((e) => e.getBoundingClientRect()).filter((r) => r.height > 0)
        if (!bottom || notes.length === 0) return null
        return Math.round(bottom.top - Math.max(...notes.map((r) => r.bottom)))
      })(),
      outboundH: Math.round(noteBox?.height ?? 0),
      leftScroll: left.scrollHeight - left.clientHeight,
      stepScroll: stepEl.scrollHeight - stepEl.clientHeight,
      tier: tasks?.getAttribute('data-tier') ?? null,
      cols: tasks?.getAttribute('data-cols') ?? null,
      taskCount: document.querySelectorAll('[data-story-task]').length,
      hints: hints.length,
      hintBad: hints.filter((x) => x.clamped || x.lines > 2 || (x.lines === 2 && [...x.last.replace(/[，。、；：！？,.;:!?\s]/g, '')].length < 3)).map((x) => `${x.lines} 行、末行「${x.last}」${x.clamped ? '、被截' : ''}`),
      h1Lines,
      splitJiaoGei: h1Lines.some((l, i) => l.endsWith('交') && h1Lines[i + 1]?.startsWith('给')),
      subLines: sub ? lines(sub).length : 0,
      connect: !!q('[data-story-connect]'),
      collapsed: !!q('[data-story-connect][data-collapsed]'),
      nextTop: nextBox ? Math.round(nextBox.top * 10) / 10 : null,
      nextInside: !!nextBox && nextBox.bottom <= leftBox.bottom + 0.5 && nextBox.top >= leftBox.top,
      demoBaseline: (() => {
        const a = q('[data-story-leave]')?.getBoundingClientRect()
        const b = q('[data-story-demo-line]')?.getBoundingClientRect()
        return a && b ? Math.abs(a.bottom - b.bottom) : null
      })(),
      overflowX,
    }
  })
}

// 阈值从 storyModel.ts 读
{
  const { readFileSync } = await import('node:fs')
  const src = readFileSync(new URL('../src/components/onboarding/story/storyModel.ts', import.meta.url), 'utf8')
  const m = /TASK_TIER_QUERY\s*=\s*\{\s*names:\s*'\(max-height:\s*(\d+)px\)',\s*namesPro:\s*'\(max-height:\s*(\d+)px\)',\s*row:\s*'\(max-height:\s*(\d+)px\)'/.exec(src)
  if (!m) {
    console.error('读不到 storyModel.ts 的 TASK_TIER_QUERY')
    process.exit(2)
  }
  TIER_NAMES = Number(m[1])
  TIER_NAMES_PRO = Number(m[2])
  TIER_ROW = Number(m[3])
}

const browser = await chromium.launch()
let failed = 0
try {
  for (const { w, h } of SIZES) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, colorScheme: THEME, reducedMotion: 'reduce', locale: LOCALE })
    const page = await ctx.newPage()
    const url = new URL(PAGE, BASE)
    url.searchParams.set('theme', THEME)
    // 能力表接口的回包可换（量完未连接再换成已连接）
    let capsNow = null
    try {
      await page.goto(url.toString(), { waitUntil: 'domcontentloaded' })
      await page.waitForSelector('[data-story-step="start"] [data-story-next]', { timeout: 20_000 })
      if (FAKE) {
        capsNow = await fakeCaps(page)
        await page.route('**/api/ai/capabilities**', (r) => r.fulfill({ json: capsNow }))
        await page.route('**/api/license/status', (r) => r.fulfill({ json: LICENSE_ON }))
        // 不接引擎：精修一站接上真引擎后要用户亲手改完才放行；这里只量助手站，让它按离线版走过去（舞台 iframe 也受 page.route 管）
        await page.route('**/api/onboarding-stage/open', (r) => r.abort())
        await page.reload({ waitUntil: 'domcontentloaded' })
        await page.waitForSelector('[data-story-step="start"] [data-story-next]', { timeout: 20_000 })
      }
    } catch (e) {
      console.error(`${w}x${h}：页面打不开（${e.message}）`)
      await browser.close()
      process.exit(2)
    }
    if (!(await walkToAssistant(page))) {
      console.error(`${w}x${h}：60 秒内没走到助手站`)
      await browser.close()
      process.exit(2)
    }
    await page.waitForTimeout(400)
    const m = await measure(page)
    const problems = []
    if (!m.fills) {
      console.error(`${w}x${h}：引导层没有铺满窗口，左栏高度跟着内容走，量不出是否放得下（预览页外层应是 flex 列）`)
      await browser.close()
      process.exit(2)
    }
    const big = w >= 1024 && h >= 680
    if (m.titleGap != null && m.titleGap < 8) problems.push(`标题与站名下的小字之间不足 8px（${m.titleGap}px）`)
    if (big && m.bottomGap != null && m.bottomGap < 12) problems.push(`最底一行与脚注之间不足 12px（${m.bottomGap}px）`)
    // 助手站舞台：图完整落在画布可见区里，缩放与精修站一致；演示放完之后再量一次（演示前后不跳缩放）
    {
      await page.waitForTimeout(1500)
      const start = await settledFigure(page)
      if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-assistant-start.png` })
      await page.waitForTimeout(Number(process.env.STORY_DEMO_WAIT ?? 16000))
      const done = await stageFigure(page)
      if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-assistant-done.png` })
      for (const [tag, fig] of [['演示开始', start], ['演示之后', done]]) {
        if (!fig) problems.push(`助手站${tag}：量不到舞台里的图`)
        else {
          if (!fig.inside) problems.push(`助手站${tag}：图没有完整落在画布可见区里`)
          if (refineFigure && (Math.abs(fig.w - refineFigure.w) > 2 || Math.abs(fig.h - refineFigure.h) > 2))
            problems.push(`助手站${tag}：图的大小与精修站不一致（${fig.w}×${fig.h} vs ${refineFigure.w}×${refineFigure.h}）`)
        }
      }
    }
    const wantRows = process.env.STORY_PRO === '0' ? 3 : 4
    const wantTasks = process.env.STORY_DATA_FIGURE === '0' ? 3 : 4
    if (FAKE && m.rootRows !== wantRows) problems.push(`连接区第一层应有 ${wantRows} 行（有 ${m.rootRows} 行）`)
    if (FAKE && m.taskCount !== wantTasks) problems.push(`四件事应有 ${wantTasks} 格（有 ${m.taskCount} 格）`)
    if (m.rowsCut > 1) problems.push(`连接区第一层的行被截掉（多 ${m.rowsCut}px）`)
    // 隐私说明优先：≥1024×680 的窗口里外发说明必须不滚动就整块可见（更矮的窗口只报告，不判不过）
    if (!m.outboundVisible && big) problems.push('外发说明不在视口内或被裁切')
    if (m.stepScroll > 1) problems.push(`左栏内容出滚动（多 ${m.stepScroll}px）`)
    if (m.leftScroll > 1) problems.push(`左栏整体出滚动（多 ${m.leftScroll}px）`)
    if (m.tier !== tierFor(h)) problems.push(`四件事用了 ${m.tier} 档，按高度应为 ${tierFor(h)}`)
    if (m.tier === 'full' && m.hints !== m.taskCount) problems.push(`full 档应每格都有说明（${m.hints}/${m.taskCount}）`)
    if (m.tier !== 'full' && m.hints !== 0) problems.push(`${m.tier} 档不应有说明行（有 ${m.hints} 行）`)
    // 最矮一档：一行排开；左栏窄（窗宽 ≤1100）时四格改成 2×2 的纯名称（不折成 3 + 1）
    const rowCols = w <= 1100 && m.taskCount === 4 ? 2 : m.taskCount
    if (m.tier === 'row' && Number(m.cols) !== rowCols) problems.push(`row 档应为 ${rowCols} 列（${m.cols} 列 / ${m.taskCount} 格）`)
    if (m.tier !== 'row' && Number(m.cols) !== 2) problems.push(`${m.tier} 档应两列（${m.cols} 列）`)
    if (m.hintBad.length) problems.push(`四件事说明没落在两行内或末行太短：${m.hintBad.join('；')}`)
    if (LOCALE.startsWith('zh') && m.splitJiaoGei) problems.push(`标题把「交给」拆到两行（${m.h1Lines.join(' / ')}）`)
    if (m.subLines !== 1) problems.push(`第一行左侧的短句折成 ${m.subLines} 行`)
    if (!m.connect) problems.push('连接区不在')
    if (!m.nextInside) problems.push('主按钮不在左栏可见范围内')
    if (m.overflowX) problems.push(`${m.overflowX} 处名称 / 说明横向溢出`)
    if (m.demoBaseline != null && m.demoBaseline > 1) problems.push(`「示例播放中」与「跳过」不在同一基线（差 ${m.demoBaseline}px）`)
    if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-1-root.png` })

    // 第二、三层：点「填一个 API Key」→ 第一家整行进第三层；第三层只有一颗实心「连接」，且在连接区可见范围内；外发说明仍在同一位置
    let formNote = '—'
    if (m.rootRows > 0 && (await page.locator('[data-connect-layer-open="key"]').count())) {
      await page.click('[data-connect-layer-open="key"]')
      const rowButtons = await page.evaluate(() => [...document.querySelectorAll('[data-connect-layered="keys"] [data-connect-entry]')].map((r) => r.querySelectorAll('button').length))
      if (!rowButtons.length) problems.push('第二层没有厂商行')
      else if (rowButtons.some((n) => n !== 1)) problems.push('第二层有的行上不止整行那一颗按钮')
      const entry = page.locator('[data-connect-layered="keys"] [data-connect-entry-open]').first()
      if (!(await entry.count())) problems.push('第二层点不进第三层')
      else {
        await entry.click()
        await page.waitForTimeout(300)
        const f = await page.evaluate(() => {
          const box = document.querySelector('[data-story-connect]')?.getBoundingClientRect()
          const submit = document.querySelector('[data-connect-layered="vendor"] [data-connect-key-submit]')
          submit?.scrollIntoView({ block: 'nearest' })
          const r = submit?.getBoundingClientRect()
          const solid = [...document.querySelectorAll('[data-story-left] [data-variant="primary"]')].length
          const note = document.querySelector('[data-story-below] > [data-connect-outbound]')
          return { has: !!submit, vis: !!box && !!r && r.top >= box.top - 0.5 && r.bottom <= box.bottom + 0.5, solid, note: !!note && !note.hasAttribute('data-hidden'), nextTop: Math.round(document.querySelector('[data-story-next]').getBoundingClientRect().top * 10) / 10 }
        })
        if (!f.has) problems.push('第三层没有 Key 表单的「连接」')
        else if (!f.vis) problems.push('第三层 Key 表单的「连接」滚到底仍不在连接区可见范围内')
        if (f.solid !== 1) problems.push(`第三层应只有一颗实心按钮（有 ${f.solid} 颗）`)
        if (!f.note) problems.push('第三层外发说明不在')
        if (m.nextTop != null && Math.abs(f.nextTop - m.nextTop) > 1) problems.push(`第三层主按钮跳位（${m.nextTop} → ${f.nextTop}）`)
        formNote = `第三层主按钮 top=${f.nextTop}`
        if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-2-keyform.png` })
      }
    }

    // 已连接收起态：换成带一条可用连接的能力表，让页面重读一次
    let connNote = '未量（STORY_FAKE=0）'
    if (FAKE) {
      capsNow = await fakeCaps(page, true)
      await page.evaluate(async () => {
        const m = await import('/src/store/aiStore.ts')
        await m.useAiStore.getState().loadCaps(true)
      })
      const ok = await page.waitForSelector('[data-story-connect][data-collapsed]', { timeout: 10_000 }).then(() => true, () => false)
      if (!ok) problems.push('换成已连接的能力表后连接区没有收起')
      else {
        await page.waitForTimeout(300)
        const c = await measure(page)
        if (!c.outboundVisible && big) problems.push('已连接收起态外发说明不在视口内或被裁切')
        if (m.nextTop == null || c.nextTop == null || Math.abs(c.nextTop - m.nextTop) > 1) problems.push(`主按钮在未连接 / 已连接两态的 top 不一致（${m.nextTop} → ${c.nextTop}）`)
        if (c.stepScroll > 1) problems.push(`已连接收起态左栏内容出滚动（多 ${c.stepScroll}px）`)
        connNote = `已连接 top=${c.nextTop} 说明=${c.outboundVisible ? '可见' : '不可见'}`
        if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-3-connected.png` })
      }
    }

    console.log(
      `${w}x${h}  fig=${refineFigure ? refineFigure.w + 'x' + refineFigure.h : '-'} tier=${m.tier} cols=${m.cols} titleGap=${m.titleGap} bottomGap=${m.bottomGap} outbound=${m.outboundVisible ? '可见' : '不可见'}(${m.outboundH}px) tasks=${m.taskCount} hints=${m.hints} rows=${m.rootRows} 未连接 top=${m.nextTop} ${formNote} ${connNote}  ${problems.length ? '不过：' + problems.join('；') : '通过'}`,
    )
    if (problems.length) failed++
    await ctx.close()
  }
} finally {
  await browser.close()
}
process.exit(failed ? 1 : 0)
