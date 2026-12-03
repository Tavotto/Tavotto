// 新手引导（ADR 0229）助手站的真实排版检查：在几种窗口尺寸下走到助手站，量左栏有没有出滚动、组件实测选了哪一档（LEFT_FITS）、
// 主按钮有没有被挤出左栏，以及右侧气泡墙的样子。依赖真实布局（字体、换行），jsdom 判不了，所以是一个本地脚本，不进 CI。
// 助手站左栏只有一句短标题、分层连接区与按钮（不加说明文字）；档位只有「常规 / 连接区收紧」两档，挂上后实测取放得下的那一档
// （storyModel.ts 的 LEFT_FITS / leftFitOf，纯函数在 vitest 里看护），仍放不下才允许左栏内容区滚动（底部渐隐）。
//
// 用法（在 web/ 下，先起一个开发服务器，例如 `pnpm vite --port 5631 --strictPort`）：
//   STORY_URL=http://127.0.0.1:5631 node scripts/story-left-fit.mjs
// 环境变量：
//   STORY_URL    开发服务器地址（必填；页面默认 /story-preview.html，只在 vite 开发服务器上可达）
//   STORY_PAGE   页面路径（默认 /story-preview.html）
//   STORY_SIZES  逗号分隔的 宽x高（默认 1024x680,1280x800,1280x860,1366x768,1440x900,1024x600）
//   STORY_THEME  light / dark（默认 light）
//   STORY_LOCALE 界面语言（默认 zh-CN；en-US 时预览页带 ?locale=en-US）
//   STORY_FAKE   默认 1：拦下能力表与许可状态两个接口、不让舞台接引擎（精修按离线版走过去），换成「最满」的一份（厂商齐全、
//                「从数据到图」开着、许可可用，即连接区四行），量的是最紧的情形；设 0 则用真实后端（或没有后端）的样子
//   STORY_PRO    默认 1（许可可用 → 连接区第一层有高级版那一行）；设 0 时没有那一行
//   STORY_DATA_FIGURE  默认 1；设 0 时假能力表里「从数据到图」关着（数据相关的气泡不出）
//   STORY_SHOTS  给了目录就截图（未连接 / 第三层 Key 表单 / 已连接 / 点了更换 / 气泡墙流动中）
//   STORY_CONNECTED_FIRST=1  进引导时已经连着 AI（连接区一开始就是收起的那一行），再点「更换」
//   STORY_SUB_LABEL=<文字>   把第一行左侧短句换成一句更长的（只改这一页的词条），核对「按钮换到第二行」时槽的高度
// 每个尺寸开两页：减少动态效果的一页量左栏三态（未连接第一层 → 第二、三层 Key 表单 → 已连接收起态 → 点「更换」）与静止的气泡；
// 正常动效的一页只看气泡墙（舞台淡出不接点击、气泡在动、点名的四件进站就在可见处）。
// 判：左栏整体不出滚动；内容区只在最后一档（data-story-fit-scroll）才允许滚动且有底部渐隐，≥1024×680 一律不许滚（中英都是）；
// 常规档第一层每行至少 56px、按钮（稍后 / 返回 / 继续）高 40px；≥1024 宽时第一行「有订阅」不换行；
// 左栏没有说明文字（四件事、外发说明、重播都不在）；第一层的行不被截；主按钮在未连接 / 已连接 / 更换三态的 top 一致（±1px）；
// 是能放下的最高一档；站名线路不横向溢出、结果行整排出或整排不出；标题与站名下小字之间至少 8px；第一行左侧的短句不折行；
// 第三层 Key 表单的「连接」在连接区可见范围内；助手站右侧舞台淡出、不接点击；静止的气泡每行至少一条、整条在右侧可见范围内（不被裁出上下左右）；
// 流动时轨道真在动、点名的四件（数据开关关着时三件）中心都在右侧可见范围内。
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
const SIZES = (process.env.STORY_SIZES ?? '1024x680,1280x800,1280x860,1366x768,1440x900,1024x600').split(',').map((s) => {
  const [w, h] = s.trim().split('x').map(Number)
  return { w, h }
})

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

/** 精修站那一行「继续 / 返回 / 跳过这一步」：每颗都一行字、40px 高、字没被截，整行不挤出左栏 */
async function measureRefineActions(page) {
  return page.evaluate(() => {
    const next = document.querySelector('[data-story-step="refine"] [data-story-next]')
    const row = next?.parentElement
    const left = document.querySelector('[data-story-left]')
    if (!row || !left) return null
    const lr = left.getBoundingClientRect()
    const buttons = [...row.querySelectorAll('button')].map((b) => {
      const r = b.getBoundingClientRect()
      return { name: b.textContent?.trim() ?? '', h: Math.round(r.height), top: Math.round(r.top), right: r.right, clipped: b.scrollWidth > b.clientWidth + 1 }
    })
    return {
      count: buttons.length,
      skip: row.querySelector('[data-story-skip-step]') != null,
      tall: buttons.filter((b) => b.h !== 40).map((b) => `${b.name}=${b.h}`),
      clipped: buttons.filter((b) => b.clipped).map((b) => b.name),
      rows: new Set(buttons.map((b) => b.top)).size,
      overflow: Math.max(0, Math.round(Math.max(...buttons.map((b) => b.right)) - lr.right)),
    }
  })
}

/** 站名线路与这一站内容区的上沿：同一窗口、同一语言下每一站都应一样（线路要么都和品牌并在一行、要么都另起一行） */
async function headTops(page) {
  return page.evaluate(() => {
    const top = (s) => {
      const r = document.querySelector(s)?.getBoundingClientRect()
      return r ? Math.round(r.top) : null
    }
    return { route: top('[data-story-route]'), content: top('[data-story-step]') }
  })
}

async function walkToAssistant(page, onRefine, tops) {
  const deadline = Date.now() + 60_000
  let last = null
  // 「从数据到图」关着时第一站没有两选一（只有脚本路）
  if (await page.locator('[data-story-option="data"]').count()) await page.click('[data-story-option="data"]')
  while (Date.now() < deadline) {
    const step = await page.getAttribute('[data-story-step]', 'data-story-step')
    if (tops && step !== last) {
      last = step
      await page.waitForTimeout(450)
      tops.push({ step, ...(await headTops(page)) })
    }
    if (step === 'assistant') return true
    // 精修站（离线版，「跳过这一步」出现了）：跳过
    const skip = page.locator('[data-story-skip-step]')
    if (await skip.isVisible().catch(() => false)) {
      if (onRefine) await onRefine()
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
    const next = q('[data-story-next]')
    const leftBox = left.getBoundingClientRect()
    const stepBox = stepEl.getBoundingClientRect()
    const nextBox = next?.getBoundingClientRect()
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
    const route = q('[data-story-route]')
    const routeBox = route?.getBoundingClientRect()
    const leftInner = left.getBoundingClientRect().right - parseFloat(getComputedStyle(left).paddingRight)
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
      // 左栏不许出现的说明文字：四件事、外发说明、重播 / 示例播放中
      extras: ['[data-story-tasks]', '[data-connect-outbound]', '[data-story-demo-line]', '[data-story-replay]'].filter((s) => q(s)),
      // 第一层各行的高度（不含按钮换行的那一行多出来的部分：取最矮的一行）与按钮的高度
      rowMinH: (() => {
        const hs = [...document.querySelectorAll('[data-connect-layered="root"] [data-connect-starter]')].map((r) => r.getBoundingClientRect().height)
        return hs.length ? Math.round(Math.min(...hs)) : null
      })(),
      buttonH: [...document.querySelectorAll('[data-story-left] [data-story-next], [data-story-left] [data-story-back]')].map((b) => Math.round(b.getBoundingClientRect().height)),
      // 标题与站名线路下的小字（各站结果）：标题上沿要在最低的那行小字下面（不重叠）
      titleGap: (() => {
        const h1 = rectOf('[data-story-step] h1')
        const results = [...document.querySelectorAll('[data-story-station-result]')].map((e) => e.getBoundingClientRect().bottom)
        if (!h1 || results.length === 0) return null
        return Math.round(h1.top - Math.max(...results))
      })(),
      // 最底一行与它上面那块内容（连接区与按钮）之间的空隙
      bottomGap: (() => {
        const bottom = rectOf('[data-story-bottom]')
        const below = rectOf('[data-story-below]')
        if (!bottom || !below) return null
        return Math.round(bottom.top - below.bottom)
      })(),
      leftScroll: left.scrollHeight - left.clientHeight,
      stepScroll: stepEl.scrollHeight - stepEl.clientHeight,
      level: stepEl.hasAttribute('data-story-fit') ? Number(stepEl.getAttribute('data-story-fit')) : null,
      fitScroll: stepEl.hasAttribute('data-story-fit-scroll'),
      compact: story.hasAttribute('data-story-compact'),
      // 站名线路：不横向溢出、不伸出左栏的内容区
      routeOver: !!route && (route.scrollWidth > route.clientWidth + 1 || routeBox.right > leftInner + 1),
      results: document.querySelectorAll('[data-story-station-result]').length,
      // 站名下的结果行整排出或整排不出（不截字）：出了几行
      resultsShown: [...document.querySelectorAll('[data-story-station-result]')].filter((e) => getComputedStyle(e).visibility !== 'hidden').length,
      fade: !!q('[data-story-fit-fade]'),
      wrap: Number(q('[data-story-connect]')?.getAttribute('data-wrap') ?? 0),
      subLines: sub ? lines(sub).length : 0,
      connect: !!q('[data-story-connect]'),
      collapsed: !!q('[data-story-connect][data-collapsed]'),
      nextTop: nextBox ? Math.round(nextBox.top * 10) / 10 : null,
      nextInside: !!nextBox && nextBox.bottom <= leftBox.bottom + 0.5 && nextBox.top >= leftBox.top,
      // 助手站右侧：舞台淡出、不接点击（iframe inert）
      stageHidden: !!q('[data-story-frame][data-hidden]'),
      stageInert: !!q('[data-story-frame] iframe[inert]'),
      // 静止的气泡（减少动态效果）：每行几条，有没有被裁出右侧可见范围
      bubbles: (() => {
        const host = q('[data-story-bubbles]')
        if (!host) return null
        const box = host.getBoundingClientRect()
        const rows = [...host.querySelectorAll('[data-story-bubble-row]')]
        const cut = [...host.querySelectorAll('[data-story-bubble]')].filter((b) => {
          const r = b.getBoundingClientRect()
          return r.top < box.top - 0.5 || r.bottom > box.bottom + 0.5 || r.left < box.left - 0.5 || r.right > box.right + 0.5
        }).length
        return { rows: rows.length, minPerRow: Math.min(...rows.map((r) => r.querySelectorAll('[data-story-bubble]').length)), cut }
      })(),
    }
  })
}

/** 把同一页钉到某一档（`null` = 回到实测），等它挂上后量：这一档放不放得下（左栏内容区溢出、说明被截、名称或一行横向溢出） */
async function pinnedFits(page, level) {
  await page.evaluate((n) => window.__storyPinFit?.(n), level)
  await page.waitForTimeout(250)
  const r = await page.evaluate(() => {
    const step = document.querySelector('[data-story-step]')
    return {
      at: step.getAttribute('data-story-fit'),
      overflow: step.scrollHeight - step.clientHeight,
      clipped: false,
    }
  })
  await page.evaluate(() => window.__storyPinFit?.(null))
  await page.waitForTimeout(250)
  return { ...r, fits: r.overflow <= 1 && !r.clipped }
}

/** 正常动效下的气泡墙：轨道在动（隔 600ms 位移变了）、点名的几件（第一份里那条）中心都在右侧可见范围内 */
async function checkWall(url, w, h, problems) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, colorScheme: THEME, locale: LOCALE })
  const page = await ctx.newPage()
  try {
    await page.goto(url.toString(), { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('[data-story-step="start"] [data-story-next]', { timeout: 20_000 })
    if (FAKE) {
      const caps = await fakeCaps(page)
      await page.route('**/api/ai/capabilities**', (r) => r.fulfill({ json: caps }))
      await page.route('**/api/license/status', (r) => r.fulfill({ json: LICENSE_ON }))
      await page.route('**/api/onboarding-stage/open', (r) => r.abort())
      await page.reload({ waitUntil: 'domcontentloaded' })
      await page.waitForSelector('[data-story-step="start"] [data-story-next]', { timeout: 20_000 })
    }
    let actions = null
    const onRefine = async () => {
      await page.waitForTimeout(400)
      actions = await measureRefineActions(page)
      if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-6-refine.png` })
    }
    const tops = []
    if (!(await walkToAssistant(page, onRefine, tops))) {
      problems.push('正常动效下没走到助手站')
      return '墙=-'
    }
    // 切站时左栏的站名线路与内容区不上下跳（12-03 晚：英文 1280 下出图站一行、助手站两行，标题整体下跳 28px）
    for (let i = 1; i < tops.length; i++) {
      const [p0, p1] = [tops[i - 1], tops[i]]
      if (p0.route !== p1.route || p0.content !== p1.content)
        problems.push(`从${p0.step}到${p1.step}左栏上下跳了：线路 ${p0.route}→${p1.route}、内容区 ${p0.content}→${p1.content}`)
    }
    if (!actions) problems.push('精修站没量到「继续 / 返回 / 跳过这一步」那一行')
    else {
      if (actions.count !== 3 || !actions.skip) problems.push(`精修站那一行应有继续 / 返回 / 跳过这一步三颗（有 ${actions.count} 颗）`)
      if (actions.rows !== 1) problems.push(`精修站那一行的按钮分成了 ${actions.rows} 行`)
      if (actions.tall.length) problems.push(`精修站按钮不是 40px 高（字换行了）：${actions.tall.join('、')}`)
      if (actions.clipped.length) problems.push(`精修站按钮的字被截了：${actions.clipped.join('、')}`)
      if (actions.overflow > 0) problems.push(`精修站那一行挤出左栏 ${actions.overflow}px`)
    }
    await page.mouse.move(1, 1)
    await page.waitForTimeout(1500)
    const read = () =>
      page.evaluate(() => {
        const host = document.querySelector('[data-story-bubbles]')
        if (!host) return null
        const box = host.getBoundingClientRect()
        const xs = [...host.querySelectorAll('.story-bubble-track')].map((t) => new DOMMatrixReadOnly(getComputedStyle(t).transform).m41)
        // 每一条点名的（按 id 算，轨道上有好几份）：只要有一份的中心落在右侧可见范围内（两侧渐隐那一段不算）就算看得见
        // 两侧渐隐（story.css 的 --wall-fade-xa，12-03 晚加宽到约 20%）：中心落在渐隐以内才算看得见
        const edge = box.width * (Number.parseFloat(getComputedStyle(host).getPropertyValue('--wall-fade-xa')) || 18) / 100
        const inView = (el) => {
          const r = el.getBoundingClientRect()
          const cx = (r.left + r.right) / 2
          const cy = (r.top + r.bottom) / 2
          return cx > box.left + edge && cx < box.right - edge && cy > box.top && cy < box.bottom
        }
        const ids = [...new Set([...host.querySelectorAll('[data-emph]')].map((b) => b.dataset.storyBubble))]
        const seen = ids.filter((id) => [...host.querySelectorAll(`[data-emph][data-story-bubble="${id}"]`)].some(inView)).length
        // 同屏看得见的气泡（中心落在两侧渐隐以内）：总数与有没有同一句出现两次
        const visible = [...host.querySelectorAll('[data-story-bubble]')].filter(inView).map((b) => b.dataset.storyBubble)
        const dup = visible.length - new Set(visible).size
        return { rows: host.querySelectorAll('[data-story-bubble-row]').length, xs, emph: ids.length, seen, visible: visible.length, dup }
      })
    const a = await read()
    await page.waitForTimeout(600)
    const b = await read()
    if (!a || !b) {
      problems.push('正常动效下没有气泡墙')
      return '墙=-'
    }
    const moving = a.xs.filter((x, i) => Math.abs(x - b.xs[i]) > 1).length
    if (moving < a.xs.length) problems.push(`气泡墙有 ${a.xs.length - moving} 行没在动`)
    const wantEmph = process.env.STORY_DATA_FIGURE === '0' ? 3 : 4
    if (a.emph !== wantEmph) problems.push(`点名的强调气泡应有 ${wantEmph} 条（有 ${a.emph} 条）`)
    if (a.seen < a.emph) problems.push(`点名的强调气泡进站时有 ${a.emph - a.seen} 条不在可见处`)
    // 12-03 晚减量：同屏可读的十来个（宽松到 7–16，窗口大小不同；1024 宽时右侧窄，九个左右），同一句不同屏出现两次（两次取样都看）
    for (const x of [a, b]) {
      if (x.visible < 7 || x.visible > 16) problems.push(`同屏看得见的气泡 ${x.visible} 个（应在 7–16）`)
      if (x.dup > 0) problems.push(`同一句气泡同屏出现了两次（${x.dup} 处）`)
    }
    if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-5-wall.png` })
    const head = tops.length ? `线路=${[...new Set(tops.map((t) => t.route))].join('/')} 内容区=${[...new Set(tops.map((t) => t.content))].join('/')} ` : ''
    return `${head}墙=${a.rows}行/动${moving}行/强调${a.seen}/${a.emph}/可见${a.visible}→${b.visible}/重复${a.dup + b.dup} 精修按钮=${actions ? `${actions.count}颗/${actions.rows}行/挤出${actions.overflow}` : '-'}`
  } finally {
    await ctx.close()
  }
}

const browser = await chromium.launch()
let failed = 0
try {
  for (const { w, h } of SIZES) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, colorScheme: THEME, reducedMotion: 'reduce', locale: LOCALE })
    const page = await ctx.newPage()
    const url = new URL(PAGE, BASE)
    url.searchParams.set('theme', THEME)
    if (LOCALE === 'en-US') url.searchParams.set('locale', 'en-US')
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
    // 滚动档的内容在内容区里滚动，不与最底一行比
    if (big && !m.fitScroll && m.bottomGap != null && m.bottomGap < 12) problems.push(`最底一行与上面的按钮之间不足 12px（${m.bottomGap}px）`)
    if (m.extras.length) problems.push(`左栏出现了不该有的说明文字：${m.extras.join('、')}`)
    if (!m.stageHidden || !m.stageInert) problems.push('助手站右侧舞台没有淡出或仍可交互')
    if (!m.bubbles) problems.push('助手站右侧没有气泡墙')
    else {
      if (m.bubbles.minPerRow < 1) problems.push('静止的气泡有一行是空的')
      if (m.bubbles.cut) problems.push(`静止的气泡有 ${m.bubbles.cut} 条被裁出右侧可见范围`)
    }
    const wantRows = process.env.STORY_PRO === '0' ? 3 : 4
    if (FAKE && process.env.STORY_CONNECTED_FIRST !== '1' && m.rootRows !== wantRows) problems.push(`连接区第一层应有 ${wantRows} 行（有 ${m.rootRows} 行）`)
    if (m.rowsCut > 1) problems.push(`连接区第一层的行被截掉（多 ${m.rowsCut}px）`)
    const fits = await leftFits(page)
    const fit = m.level == null ? null : fits[m.level]
    if (m.level == null || !fit) problems.push('左栏没有标出实测档（data-story-fit）')
    if (m.fitScroll && m.level !== fits.length - 1) problems.push(`只有最后一档允许滚动（此刻第 ${m.level} 档）`)
    if (m.fitScroll && big) problems.push('≥1024×680 左栏内容区不许滚动')
    if (!m.compact && m.rowMinH != null && m.rowMinH < 56) problems.push(`常规档第一层的行不足 56px（${m.rowMinH}px）`)
    if (m.buttonH.some((x) => x !== 40)) problems.push(`按钮高度不是 40px（${m.buttonH.join('/')}）`)
    // 「有订阅」那一行：≥1024 宽时短句与按钮在同一行（不换行、图标不悬空）
    if (w >= 1024 && m.wrap > 0 && !process.env.STORY_SUB_LABEL) problems.push(`第一行「有订阅」的按钮换到了第二行（多 ${m.wrap}px）`)
    if (!m.fitScroll) {
      if (m.stepScroll > 1) problems.push(`左栏内容出滚动（多 ${m.stepScroll}px）`)
    } else {
      // 滚动档：主按钮滚得到
      const sc = await page.evaluate(() => {
        const step = document.querySelector('[data-story-step]')
        const box = step.getBoundingClientRect()
        const next = document.querySelector('[data-story-next]')
        next.scrollIntoView({ block: 'nearest' })
        const nb = next.getBoundingClientRect()
        const nextOk = nb.top >= box.top - 1 && nb.bottom <= box.bottom + 1
        step.scrollTop = 0
        return { nextOk }
      })
      if (!sc.nextOk) problems.push('滚动档主按钮滚不到可见处')
    }
    if (m.leftScroll > 1) problems.push(`左栏整体出滚动（多 ${m.leftScroll}px）`)
    if (fit && m.compact !== fit.compact) problems.push(`连接区紧凑与实测档 ${m.level} 不一致`)
    if (m.resultsShown !== 0 && m.resultsShown !== m.results) problems.push(`站名下的结果行只出了一部分（${m.resultsShown}/${m.results}）`)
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
    if (m.subLines !== 1) problems.push(`第一行左侧的短句折成 ${m.subLines} 行`)
    if (!m.connect) problems.push('连接区不在')
    if (!m.nextInside) problems.push('主按钮不在左栏可见范围内')
    await page.mouse.move(1, 1)
    if (process.env.STORY_SHOTS) await page.screenshot({ path: `${process.env.STORY_SHOTS}/${w}x${h}-1-root.png` })

    // 第二、三层：点「填一个 API Key」→ 第一家整行进第三层；第三层只有一颗实心「连接」，且在连接区可见范围内；外发说明不出现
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
          return { has: !!submit, vis: !!box && !!r && r.top >= box.top - 0.5 && r.bottom <= box.bottom + 0.5, solid, note: !!document.querySelector('[data-connect-outbound]'), nextTop: Math.round(document.querySelector('[data-story-next]').getBoundingClientRect().top * 10) / 10 }
        })
        if (!f.has) problems.push('第三层没有 Key 表单的「连接」')
        else if (!f.vis) problems.push('第三层 Key 表单的「连接」滚到底仍不在连接区可见范围内')
        if (f.solid !== 1) problems.push(`第三层应只有一颗实心按钮（有 ${f.solid} 颗）`)
        if (f.note) problems.push('第三层出现了外发说明')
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
        if (m.nextTop == null || c.nextTop == null || Math.abs(c.nextTop - m.nextTop) > 1) problems.push(`主按钮在未连接 / 已连接两态的 top 不一致（${m.nextTop} → ${c.nextTop}）`)
        if (!c.fitScroll && c.stepScroll > 1) problems.push(`已连接收起态左栏内容出滚动（多 ${c.stepScroll}px）`)
        if (c.level !== m.level) problems.push(`已连接收起态换了档（${m.level} → ${c.level}）`)
        connNote = `已连接 top=${c.nextTop} level=${c.level}`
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

    await ctx.close()

    // 正常动效的一页：只看气泡墙在流动、点名的几件进站就在可见处
    const wallNote = await checkWall(url, w, h, problems)

    console.log(
      `${w}x${h}  ${LOCALE} level=${m.level} compact=${m.compact ? 1 : 0} 换行=${m.wrap} 行高=${m.rowMinH} 按钮=${m.buttonH.join('/')} scroll=${m.fitScroll ? `1(多${m.stepScroll}px)` : 0} 更高档=${higher} results=${m.results} titleGap=${m.titleGap} bottomGap=${m.bottomGap} rows=${m.rootRows} 未连接 top=${m.nextTop} ${formNote} ${connNote} 静止气泡=${m.bubbles ? `${m.bubbles.rows}行` : '-'} ${wallNote}  ${problems.length ? '不过：' + problems.join('；') : '通过'}`,
    )
    if (problems.length) failed++
  }
} finally {
  await browser.close()
}
process.exit(failed ? 1 : 0)
