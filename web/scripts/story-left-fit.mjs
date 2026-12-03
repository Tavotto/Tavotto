// 新手引导（ADR 0229）助手站左栏的真实排版检查：在几种窗口尺寸下走到助手站，量左栏有没有出滚动、组件实测选了哪一档（LEFT_FITS）、
// 各档该出现的元素在不在、主按钮有没有被挤出左栏。依赖真实布局（字体、换行），jsdom 判不了，所以是一个本地脚本，不进 CI。
// 档位不按窗口高度写死：组件挂上后实测取放得下的最高一档（storyModel.ts 的 LEFT_FITS / leftFitOf，纯函数在 vitest 里看护）。
// 这里独立核对：①这一档左栏不溢出、外发说明整块可见（只有最后一档允许左栏内容区滚动，且说明完整、主按钮滚得到）；
// ②是能放下的最高一档——用预览页的 window.__storyPinFit 把同一页依次钉到每一个更高的档，量出来确实都放不下（溢出 / 说明被截 / 名称横向溢出）。
//
// 用法（在 web/ 下，先起一个开发服务器，例如 `pnpm vite --port 5631 --strictPort`）：
//   STORY_URL=http://127.0.0.1:5631 node scripts/story-left-fit.mjs
// 环境变量：
//   STORY_URL    开发服务器地址（必填；页面默认 /story-preview.html，只在 vite 开发服务器上可达）
//   STORY_PAGE   页面路径（默认 /story-preview.html）
//   STORY_SIZES  逗号分隔的 宽x高（默认 1024x680,1280x800,1280x860,1366x768,1440x900,1024x600）
//   STORY_THEME  light / dark（默认 light）
//   STORY_LOCALE 界面语言（默认 zh-CN；en-US 时预览页带 ?locale=en-US）
//   STORY_FAKE   默认 1：拦下能力表与许可状态两个接口、不让舞台接引擎（精修按离线版走过去），换成「最满」的一份（厂商齐全、「从数据到图」开着、许可可用，
//                即四件事四格 + 连接区四行），量的是最紧的情形；设 0 则用真实后端（或没有后端）的样子
//   STORY_PRO    默认 1（许可可用 → 连接区第一层有高级版那一行）；设 0 时没有那一行
//   STORY_DATA_FIGURE  默认 1；设 0 时假能力表里「从数据到图」关着（四件事三格，两列 2 + 1）
//   STORY_SHOTS  给了目录就在每个尺寸量完后截三张图（未连接 / 第三层 Key 表单 / 已连接）
// 每个尺寸量三态：未连接第一层 → 第二、三层（Key 表单）→ 已连接收起态（换成带一条可用连接的假能力表、让页面重读一次）。
// 判：左栏整体不出滚动；内容区只在最后一档（data-story-fit-scroll）才允许滚动，中文 ≥1024×680 一律不许滚；第一层的行不被截；
// 外发说明（连接区下方的脚注）没被隐去、内容完整，不滚动时整块在视口内（≥1024×680 必须，更矮只报告），滚动档滚到底后整块可见；
// 再高一档放不下；已连接收起态同样；主按钮在未连接 / 已连接两态的 top 一致（±1px）；四件事的档、列数与实测档一致，
// 说明落在两行内、末行不太短（中文不少于 3 个字、英文不少于 2 个词）；名称不横向溢出；站名线路不横向溢出左栏；
// 标题与站名下小字之间至少 8px；助手站标题不把「交给」拆到两行；第一行左侧的短句不折行；第三层 Key 表单的「连接」在连接区可见范围内。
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
const SIZES = (process.env.STORY_SIZES ?? '1024x680,1280x800,1280x860,1366x768,1440x900,1024x600').split(',').map((s) => {
  const [w, h] = s.trim().split('x').map(Number)
  return { w, h }
})

/** 外发说明两句原文（按界面语言，从 locale 资源里取）：判「内容完整、没被改写或裁掉」 */
const outboundRef = await (async () => {
  const { readFileSync } = await import('node:fs')
  const lang = LOCALE === 'en-US' ? 'en-US' : 'zh-CN'
  const d = JSON.parse(readFileSync(new URL(`../src/i18n/locales/${lang}/dialogs.json`, import.meta.url), 'utf8'))
  return d.settings.connectAi.outbound
})()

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
/** 排版档表从源码里取（`storyModel.ts` 的 LEFT_FITS，在页面里 import），不在这里抄第二份 */
async function leftFits(page) {
  return page.evaluate(async () => (await import('/src/components/onboarding/story/storyModel.ts')).LEFT_FITS)
}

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
    const route = q('[data-story-route]')
    const routeBox = route?.getBoundingClientRect()
    const leftInner = left.getBoundingClientRect().right - parseFloat(getComputedStyle(left).paddingRight)
    const hints = [...document.querySelectorAll('[data-story-task-hint]')].map((el) => {
      const ls = lines(el)
      return { clamped: el.scrollHeight > el.clientHeight + 1, lines: ls.length, last: ls.at(-1)?.text.trim() ?? '' }
    })
    const h1 = q('[data-story-step] h1')
    const h1Lines = h1 ? lines(h1).map((l) => l.text) : []
    const sub = q('[data-connect-starter="subscription"] [data-connect-starter-label]')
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
      level: stepEl.hasAttribute('data-story-fit') ? Number(stepEl.getAttribute('data-story-fit')) : null,
      fitScroll: stepEl.hasAttribute('data-story-fit-scroll'),
      compact: story.hasAttribute('data-story-compact'),
      // 外发说明的内容完整（两句原文都在、没隐去）
      noteText: note && !note.hasAttribute('data-hidden') ? note.textContent : '',
      // 站名线路：不横向溢出、不伸出左栏的内容区
      routeOver: !!route && (route.scrollWidth > route.clientWidth + 1 || routeBox.right > leftInner + 1),
      results: document.querySelectorAll('[data-story-station-result]').length,
      // 站名下的结果行整排出或整排不出（不截字）：出了几行
      resultsShown: [...document.querySelectorAll('[data-story-station-result]')].filter((e) => getComputedStyle(e).visibility !== 'hidden').length,
      // 外发说明与连接区右边界对齐
      outboundAlign: (() => {
        const c = q('[data-story-connect]')?.getBoundingClientRect()
        return c && noteBox ? Math.round(Math.abs(c.right - noteBox.right)) : null
      })(),
      fade: !!q('[data-story-fit-fade]'),
      wrap: Number(q('[data-story-connect]')?.getAttribute('data-wrap') ?? 0),
      cols: tasks?.getAttribute('data-cols') ?? null,
      taskCount: document.querySelectorAll('[data-story-task]').length,
      hints: hints.length,
      // 末行不太短：中文按字（≥3），英文按词（≥2）
      hintBad: hints
        .filter((x) => {
          if (x.clamped || x.lines > 2) return true
          if (x.lines !== 2) return false
          const en = /[A-Za-z]/.test(x.last)
          return en ? x.last.split(/\s+/).filter((w) => /[A-Za-z]/.test(w)).length < 2 : [...x.last.replace(/[，。、；：！？,.;:!?\s]/g, '')].length < 3
        })
        .map((x) => `${x.lines} 行、末行「${x.last}」${x.clamped ? '、被截' : ''}`),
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

/** 把同一页钉到某一档（`null` = 回到实测），等它挂上后量：这一档放不放得下（左栏内容区溢出、说明被截、名称或一行横向溢出） */
async function pinnedFits(page, level) {
  await page.evaluate((n) => window.__storyPinFit?.(n), level)
  await page.waitForTimeout(250)
  const r = await page.evaluate(() => {
    const step = document.querySelector('[data-story-step]')
    const tasks = document.querySelector('[data-story-tasks]')
    const over = (x, axis) => (axis === 'x' ? x.scrollWidth > x.clientWidth + 1 : x.scrollHeight > x.clientHeight + 1)
    return {
      at: step.getAttribute('data-story-fit'),
      overflow: step.scrollHeight - step.clientHeight,
      clipped:
        !!tasks &&
        (over(tasks, 'x') ||
          [...tasks.querySelectorAll('[data-story-task-name]')].some((x) => over(x, 'x')) ||
          [...tasks.querySelectorAll('[data-story-task-hint]')].some((x) => over(x, 'y'))),
    }
  })
  await page.evaluate(() => window.__storyPinFit?.(null))
  await page.waitForTimeout(250)
  return { ...r, fits: r.overflow <= 1 && !r.clipped }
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
        // STORY_CONNECTED_FIRST=1：进引导时已经连着 AI（连接区一开始就是收起的那一行），再点「更换」
        capsNow = await fakeCaps(page, process.env.STORY_CONNECTED_FIRST === '1')
        await page.route('**/api/ai/capabilities**', (r) => r.fulfill({ json: capsNow }))
        await page.route('**/api/license/status', (r) => r.fulfill({ json: LICENSE_ON }))
        // 不接引擎：精修一站接上真引擎后要用户亲手改完才放行；这里只量助手站，让它按离线版走过去（舞台 iframe 也受 page.route 管）
        await page.route('**/api/onboarding-stage/open', (r) => r.abort())
        await page.reload({ waitUntil: 'domcontentloaded' })
        await page.waitForSelector('[data-story-step="start"] [data-story-next]', { timeout: 20_000 })
      }
      // STORY_SUB_LABEL=<文字>：把第一行左侧短句换成一句更长的（只改这一页的词条），用来核对「按钮换到第二行」时槽的高度
      if (process.env.STORY_SUB_LABEL) {
        await page.evaluate(async (text) => {
          const i18n = (await import('/src/i18n/index.ts')).initI18n()
          for (const lng of ['zh-CN', 'en-US']) i18n.addResource(lng, 'dialogs', 'settings.connectAi.starter.subscriptionLayered', text)
          await i18n.changeLanguage(i18n.language)
        }, process.env.STORY_SUB_LABEL)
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
    // 滚动档的脚注在内容区里滚动，不与最底一行比
    if (big && !m.fitScroll && m.bottomGap != null && m.bottomGap < 12) problems.push(`最底一行与脚注之间不足 12px（${m.bottomGap}px）`)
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
    if (FAKE && process.env.STORY_CONNECTED_FIRST !== '1' && m.rootRows !== wantRows) problems.push(`连接区第一层应有 ${wantRows} 行（有 ${m.rootRows} 行）`)
    if (FAKE && m.taskCount !== wantTasks) problems.push(`四件事应有 ${wantTasks} 格（有 ${m.taskCount} 格）`)
    if (m.rowsCut > 1) problems.push(`连接区第一层的行被截掉（多 ${m.rowsCut}px）`)
    // 隐私说明优先：≥1024×680 的窗口里外发说明必须不滚动就整块可见（更矮的窗口只报告，不判不过）
    const fits = await leftFits(page)
    const fit = m.level == null ? null : fits[m.level]
    const zh = LOCALE.startsWith('zh')
    const noteFull = [outboundRef.reference, outboundRef.drawing].every((x) => m.noteText.includes(x))
    if (!noteFull) problems.push('外发说明被隐去或内容不完整')
    if (m.level == null || !fit) problems.push('左栏没有标出实测档（data-story-fit）')
    if (m.fitScroll && m.level !== fits.length - 1) problems.push(`只有最后一档允许滚动（此刻第 ${m.level} 档）`)
    if (m.fitScroll && zh && big) problems.push('中文 ≥1024×680 左栏内容区不许滚动')
    if (!m.fitScroll) {
      if (!m.outboundVisible && big) problems.push('外发说明不在视口内或被裁切')
      if (m.stepScroll > 1) problems.push(`左栏内容出滚动（多 ${m.stepScroll}px）`)
    } else {
      // 滚动档：滚到底，外发说明整块可见；主按钮滚得到
      const sc = await page.evaluate(() => {
        const step = document.querySelector('[data-story-step]')
        const box = step.getBoundingClientRect()
        const next = document.querySelector('[data-story-next]')
        next.scrollIntoView({ block: 'nearest' })
        const nb = next.getBoundingClientRect()
        const nextOk = nb.top >= box.top - 1 && nb.bottom <= box.bottom + 1
        step.scrollTop = step.scrollHeight
        const r = document.querySelector('[data-story-below] > [data-connect-outbound]').getBoundingClientRect()
        const noteOk = r.top >= box.top - 1 && r.bottom <= box.bottom + 1 && r.bottom <= window.innerHeight
        step.scrollTop = 0
        return { nextOk, noteOk }
      })
      if (!sc.noteOk) problems.push('滚动档滚到底外发说明仍不完整可见')
      if (!sc.nextOk) problems.push('滚动档主按钮滚不到可见处')
    }
    if (m.leftScroll > 1) problems.push(`左栏整体出滚动（多 ${m.leftScroll}px）`)
    if (fit && m.tier !== fit.tier) problems.push(`四件事用了 ${m.tier} 档，实测档 ${m.level} 应为 ${fit.tier}`)
    if (fit && m.compact !== fit.compact) problems.push(`连接区紧凑与实测档 ${m.level} 不一致`)
    if (m.tier === 'full' && m.hints !== m.taskCount) problems.push(`full 档应每格都有说明（${m.hints}/${m.taskCount}）`)
    if (m.tier !== 'full' && m.hints !== 0) problems.push(`${m.tier} 档不应有说明行（有 ${m.hints} 行）`)
    // 各档都是两列带图标（四格 2×2，三格 2 + 1），不排成一排纯文字
    if (Number(m.cols) !== 2) problems.push(`${m.tier} 档应两列（${m.cols} 列）`)
    if (m.resultsShown !== 0 && m.resultsShown !== m.results) problems.push(`站名下的结果行只出了一部分（${m.resultsShown}/${m.results}）`)
    if (m.outboundAlign != null && m.outboundAlign > 1) problems.push(`外发说明与连接区右边界没对齐（差 ${m.outboundAlign}px）`)
    if (m.fitScroll && !m.fade) problems.push('滚动档缺底部渐隐')
    if (!m.fitScroll && m.fade) problems.push('不滚动时不应有底部渐隐')
    if (m.routeOver) problems.push('站名线路横向溢出左栏')
    // 是能放下的最高一档：把每一个更高的档都钉上量一遍，确实都放不下
    let higher = '—'
    if (m.level != null && m.level > 0) {
      const ups = []
      for (let k = 0; k < m.level; k++) {
        const up = await pinnedFits(page, k)
        ups.push(`${k}:${up.fits ? '放得下' : `溢出${up.overflow}${up.clipped ? '截字' : ''}`}`)
        if (up.fits) problems.push(`不是能放下的最高一档：第 ${k} 档也放得下`)
      }
      higher = ups.join(',')
    }
    // 实测档自己钉上量一次（滚动档看差多少）
    if (m.level != null && m.fitScroll) {
      const self = await pinnedFits(page, m.level)
      higher += ` 本档:${self.fits ? '放得下' : `溢出${self.overflow}${self.clipped ? '截字' : ''}`}`
    }
    if (m.hintBad.length) problems.push(`四件事说明没落在两行内或末行太短：${m.hintBad.join('；')}`)
    if (zh && m.splitJiaoGei) problems.push(`标题把「交给」拆到两行（${m.h1Lines.join(' / ')}）`)
    if (m.subLines !== 1) problems.push(`第一行左侧的短句折成 ${m.subLines} 行`)
    if (!m.connect) problems.push('连接区不在')
    if (!m.nextInside) problems.push('主按钮不在左栏可见范围内')
    if (m.overflowX) problems.push(`${m.overflowX} 处名称 / 说明横向溢出`)
    if (m.demoBaseline != null && m.demoBaseline > 1) problems.push(`「示例播放中」与「跳过」不在同一基线（差 ${m.demoBaseline}px）`)
    await page.mouse.move(1, 1)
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
        if (!c.fitScroll && !c.outboundVisible && big) problems.push('已连接收起态外发说明不在视口内或被裁切')
        if (m.nextTop == null || c.nextTop == null || Math.abs(c.nextTop - m.nextTop) > 1) problems.push(`主按钮在未连接 / 已连接两态的 top 不一致（${m.nextTop} → ${c.nextTop}）`)
        if (!c.fitScroll && c.stepScroll > 1) problems.push(`已连接收起态左栏内容出滚动（多 ${c.stepScroll}px）`)
        if (c.level !== m.level) problems.push(`已连接收起态换了档（${m.level} → ${c.level}）`)
        connNote = `已连接 top=${c.nextTop} level=${c.level} 说明=${c.outboundVisible ? '可见' : c.fitScroll ? '滚动可见' : '不可见'}`
        await page.mouse.move(1, 1)
        if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-3-connected.png` })
        // 点「更换」展开分层连接：连接区的槽不长高、主按钮不跳；再点顶部「← 已连接 …」收回
        await page.click('[data-story-connect-change]')
        await page.waitForTimeout(400)
        const ch = await measure(page)
        if (ch.nextTop == null || Math.abs(ch.nextTop - c.nextTop) > 1) problems.push(`点「更换」后主按钮跳位（${c.nextTop} → ${ch.nextTop}）`)
        if (ch.level !== c.level) problems.push(`点「更换」后换了档（${c.level} → ${ch.level}）`)
        connNote += ` 更换 top=${ch.nextTop} wrap=${ch.wrap}`
        await page.mouse.move(1, 1)
        if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-4-change.png` })
      }
    }

    console.log(
      `${w}x${h}  ${LOCALE} level=${m.level} tier=${m.tier} cols=${m.cols} compact=${m.compact ? 1 : 0} scroll=${m.fitScroll ? `1(多${m.stepScroll}px)` : 0} 更高档=${higher} results=${m.results} fig=${refineFigure ? refineFigure.w + 'x' + refineFigure.h : '-'} titleGap=${m.titleGap} bottomGap=${m.bottomGap} outbound=${m.outboundVisible ? '可见' : '不可见'}(${m.outboundH}px) tasks=${m.taskCount} hints=${m.hints} rows=${m.rootRows} 未连接 top=${m.nextTop} ${formNote} ${connNote}  ${problems.length ? '不过：' + problems.join('；') : '通过'}`,
    )
    if (problems.length) failed++
    await ctx.close()
  }
} finally {
  await browser.close()
}
process.exit(failed ? 1 : 0)
