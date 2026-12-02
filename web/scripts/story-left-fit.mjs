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
//   STORY_DATA_FIGURE  默认 1；设 0 时假能力表里「从数据到图」关着（四件事三格、排成一列，比两两成行更高）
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
const PAGE = process.env.STORY_PAGE ?? '/story-preview.html'
const THEME = process.env.STORY_THEME === 'dark' ? 'dark' : 'light'
const LOCALE = process.env.STORY_LOCALE ?? 'zh-CN'
const FAKE = process.env.STORY_FAKE !== '0'
const SIZES = (process.env.STORY_SIZES ?? '1024x680,1280x800,1440x900,1024x600,1024x560,900x680').split(',').map((s) => {
  const [w, h] = s.trim().split('x').map(Number)
  return { w, h }
})
/** 与 `storyModel.ts` 的 TASK_TIER_QUERY 同一组阈值 */
// 与 storyModel 的 TASK_TIER_QUERY 同一组阈值
const tierFor = (h) => (h <= 719 ? 'row' : h <= 859 ? 'names' : 'full')

const LICENSE_ON = process.env.STORY_PRO === '0' ? { enabled: false } : { enabled: true, licensed: false, state: 'none', features: [], exp: null, email_hint: '', needs_refresh: false }

/** 「最满」的能力表：在页面里按测试夹具造出来（与 vitest 用的是同一份形状） */
async function fakeCaps(page) {
  return page.evaluate(async () => {
    const m = await import('/src/components/settings/testCaps.ts')
    return m.connectCapsOf([], { data_figure_enabled: true })
  }).then((caps) => ({ ...caps, data_figure_enabled: process.env.STORY_DATA_FIGURE !== '0' }))
}

async function walkToAssistant(page) {
  const deadline = Date.now() + 60_000
  // 「从数据到图」关着时第一站没有两选一（只有脚本路）
  if (await page.locator('[data-story-option="data"]').count()) await page.click('[data-story-option="data"]')
  while (Date.now() < deadline) {
    const step = await page.getAttribute('[data-story-step]', 'data-story-step')
    if (step === 'assistant') return true
    const skip = page.locator('[data-story-skip-step]')
    if (await skip.isVisible().catch(() => false)) {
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
    const story = q('[data-story]')
    const layerScroll = q('[data-connect-layered="root"] [data-connect-layer-scroll]')
    const left = q('[data-story-left]')
    const stepEl = q('[data-story-step]')
    const tasks = q('[data-story-tasks]')
    const next = q('[data-story-next]')
    const leftBox = left.getBoundingClientRect()
    const nextBox = next?.getBoundingClientRect()
    const overflowX = [...document.querySelectorAll('[data-story-task-name], [data-story-task-hint]')].filter((el) => el.scrollWidth > el.clientWidth + 1).length
    return {
      // 前置条件：引导层铺满窗口（否则左栏高度跟着内容走，「不出滚动」恒真）
      fills: Math.abs(story.getBoundingClientRect().height - window.innerHeight) <= 1,
      rootRows: document.querySelectorAll('[data-connect-layered="root"] [data-connect-starter]').length,
      rootScroll: layerScroll ? layerScroll.scrollHeight - layerScroll.clientHeight : 0,
      // 第一层的几行（含高级版那一行）必须不滚动就整行可见；外发说明跟在行后面，矮窗口里可以滚到（与连接弹窗「随列表滚动」一致）
      rowsCut: (() => {
        const rows = [...document.querySelectorAll('[data-connect-layered="root"] [data-connect-starter]')]
        if (!layerScroll || rows.length === 0) return 0
        const box = layerScroll.getBoundingClientRect()
        return Math.max(0, Math.round(Math.max(...rows.map((r) => r.getBoundingClientRect().bottom)) - box.bottom))
      })(),
      // 第一层的外发说明：在视口内、没被连接区（或左栏）裁切——整块不滚动就能看见
      outboundVisible: (() => {
        const o = document.querySelector('[data-connect-layered="root"] [data-connect-outbound]')
        if (!o || !layerScroll) return false
        const r = o.getBoundingClientRect()
        const box = layerScroll.getBoundingClientRect()
        const leftBox = left.getBoundingClientRect()
        return r.height > 0 && r.top >= box.top - 1 && r.bottom <= box.bottom + 1 && r.bottom <= leftBox.bottom + 1 && r.bottom <= window.innerHeight
      })(),
      outboundH: Math.round(document.querySelector('[data-connect-layered="root"] [data-connect-outbound]')?.getBoundingClientRect().height ?? 0),
      leftScroll: left.scrollHeight - left.clientHeight,
      stepScroll: stepEl.scrollHeight - stepEl.clientHeight,
      tier: tasks?.getAttribute('data-tier') ?? null,
      cols: tasks?.getAttribute('data-cols') ?? null,
      taskCount: document.querySelectorAll('[data-story-task]').length,
      hints: document.querySelectorAll('[data-story-task-hint]').length,
      connect: !!q('[data-story-connect]') || !!q('[data-story-connected]'),
      nextInside: !!nextBox && nextBox.bottom <= leftBox.bottom + 0.5 && nextBox.top >= leftBox.top,
      overflowX,
    }
  })
}

const browser = await chromium.launch()
let failed = 0
try {
  for (const { w, h } of SIZES) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, colorScheme: THEME, reducedMotion: 'reduce', locale: LOCALE })
    const page = await ctx.newPage()
    const url = new URL(PAGE, BASE)
    url.searchParams.set('theme', THEME)
    try {
      await page.goto(url.toString(), { waitUntil: 'domcontentloaded' })
      await page.waitForSelector('[data-story-step="start"] [data-story-next]', { timeout: 20_000 })
      if (FAKE) {
        const caps = await fakeCaps(page)
        await page.route('**/api/ai/capabilities**', (r) => r.fulfill({ json: caps }))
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
    const wantRows = process.env.STORY_PRO === '0' ? 3 : 4
    if (FAKE && m.rootRows !== wantRows) problems.push(`连接区第一层应有 ${wantRows} 行（有 ${m.rootRows} 行）`)
    if (FAKE && process.env.STORY_DATA_FIGURE !== '0' && m.taskCount !== 4) problems.push(`四件事应有四格（有 ${m.taskCount} 格）`)
    if (m.rowsCut > 1) problems.push(`连接区第一层的行被截掉（多 ${m.rowsCut}px）`)
    // 隐私说明优先：≥1024×680 的窗口里第一层的外发说明必须不滚动就整块可见（更矮的窗口只报告，不判不过）
    if (!m.outboundVisible && w >= 1024 && h >= 680) problems.push('第一层外发说明不在视口内或被裁切')
    if (m.stepScroll > 1) problems.push(`左栏内容出滚动（多 ${m.stepScroll}px）`)
    if (m.leftScroll > 1) problems.push(`左栏整体出滚动（多 ${m.leftScroll}px）`)
    if (m.tier !== tierFor(h)) problems.push(`四件事用了 ${m.tier} 档，按高度应为 ${tierFor(h)}`)
    if (m.tier === 'full' && m.hints !== m.taskCount) problems.push(`full 档应每格都有说明（${m.hints}/${m.taskCount}）`)
    if (m.tier !== 'full' && m.hints !== 0) problems.push(`${m.tier} 档不应有说明行（有 ${m.hints} 行）`)
    if (m.tier === 'row' && Number(m.cols) !== m.taskCount) problems.push(`row 档应一行排开（${m.cols} 列 / ${m.taskCount} 格）`)
    if (!m.connect) problems.push('连接区不在')
    if (!m.nextInside) problems.push('主按钮不在左栏可见范围内')
    if (m.overflowX) problems.push(`${m.overflowX} 处名称 / 说明横向溢出`)
    // 第二层：点「填一个 API Key」，展开第一家的 Key 表单，「连接」按钮要落在连接区可见范围里
    if (m.rootRows > 0 && (await page.locator('[data-connect-layer-open="key"]').count())) {
      await page.click('[data-connect-layer-open="key"]')
      const act = page.locator('[data-connect-layered="keys"] [data-connect-action="key"]').first()
      if (await act.count()) {
        await act.click()
        await page.waitForTimeout(300)
        const vis = await page.evaluate(() => {
          const box = document.querySelector('[data-story-connect]')?.getBoundingClientRect()
          const submit = document.querySelector('[data-connect-key-submit]')
          submit?.scrollIntoView({ block: 'nearest' })
          const r = submit?.getBoundingClientRect()
          return !!box && !!r && r.top >= box.top - 0.5 && r.bottom <= box.bottom + 0.5
        })
        if (!vis) problems.push('第二层 Key 表单的「连接」滚到底仍不在连接区可见范围内')
      }
    }
    if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}.png` })
    console.log(`${w}x${h}  tier=${m.tier} cols=${m.cols} outbound=${m.outboundVisible ? '可见' : '需滚到'}(${m.outboundH}px) tasks=${m.taskCount} hints=${m.hints} rows=${m.rootRows}  ${problems.length ? '不过：' + problems.join('；') : '通过'}`)
    if (problems.length) failed++
    await ctx.close()
  }
} finally {
  await browser.close()
}
process.exit(failed ? 1 : 0)
