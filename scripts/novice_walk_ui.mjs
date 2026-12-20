// 「AI 新用户」的手和眼（Playwright）。由 scripts/novice_walk.py 起；stdin 一行一条 JSON 指令，回复写进指令里 `reply` 指定的文件
// （先写临时文件再改名，对方看见文件就是完整的）。stdout / stderr 都落日志文件，不走管道（tests/test_source_hygiene.py）。
//
// 只报**人看得见的东西**：控件编号、它上面写着的字、位置。图标按钮没有字就说「图标按钮」，不把 aria-label 透给模型——
// 真人要把鼠标停上去才看得到提示（指令 hover），模型也一样。否则它靠看不见的标签认路，「找不到入口」这类问题就测不出来。
import { createRequire } from 'node:module'
import fs from 'node:fs'
import path from 'node:path'
import readline from 'node:readline'

const cfg = JSON.parse(process.argv[2])
const WEB = path.resolve(import.meta.dirname, '..', 'web')
const { chromium } = createRequire(path.join(WEB, 'package.json'))('@playwright/test')

const browser = await chromium.launch()
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN', acceptDownloads: true })
const page = await ctx.newPage()
let downloads = 0
const errors = []
page.on('download', () => (downloads += 1))
page.on('pageerror', (e) => errors.push(String(e).slice(0, 300)))
if (cfg.seed) await page.addInitScript((s) => Object.entries(s).forEach(([k, v]) => localStorage.getItem(k) ?? localStorage.setItem(k, v)), cfg.seed)
await page.goto(cfg.baseURL, { waitUntil: 'domcontentloaded' })

let controls = []

// 在途的接口请求（事件流除外）：改完一个值，画面要等重画回来才变；不等它就截图，会把「还没画完」看成「输入没生效」
const inflight = new Set()
page.on('request', (r) => {
  if (r.url().includes('/api/') && r.resourceType() !== 'eventsource' && !(r.headers().accept ?? '').includes('text/event-stream')) inflight.add(r)
})
for (const ev of ['requestfinished', 'requestfailed']) page.on(ev, (r) => inflight.delete(r))

// ── 机器记录（只进 results.json，**不发给模型**）：渲染 / 准备请求的时刻与结局、准备会话账本里的执行尝试 ──
// 尝试账本（`attempt_history`）只有闭集码与摘要，没有路径；这里只留 run / seq / profile / outcome / code / declined / changed
const net = []
const attempts = new Map()
const WATCH = /^\/api\/(engine\/render|runtime\/preview|figure-preview|engine\/preparation-sessions|ai\/data-figure\/thumbnail\/[^/]+\/[^/]+$)/
const findHistory = (j) => j?.attempt_history ?? j?.report?.attempt_history ?? null
page.on('response', async (r) => {
  let p
  try { p = new URL(r.url()).pathname } catch { return }
  if (!WATCH.test(p)) return
  const req = r.request()
  const path = p.replace(/\/preparation-sessions\/[^/]+/, '/preparation-sessions/:id').replace(/\/thumbnail\/[^/]+\/[^/]+$/, '/thumbnail/:id')
  net.push({ t: Date.now(), method: req.method(), path, status: r.status() })
  if (!p.startsWith('/api/engine/preparation-sessions') || r.status() >= 400) return
  try {
    for (const a of findHistory(await r.json()) ?? []) {
      if (!a?.attempt_id) continue
      const { run, seq, profile, outcome, code, declined, changed } = a
      attempts.set(a.attempt_id, { run, seq, profile, outcome, code, declined, changed })
    }
  } catch { /* 不是 JSON / 流已读过：这一条不记，不影响操作 */ }
})

/** 此刻画面上的对话框标题与准备卡状态：只认稳定的 `role` / `data-*`，不发给模型 */
const machineView = () => page.evaluate(() => {
  const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 }
  const dialogs = [...document.querySelectorAll('[role=dialog], [role=alertdialog]')].filter(visible).map((d) => {
    const h = d.querySelector('h1, h2, h3, [data-dialog-title]')
    return ((h?.innerText || d.getAttribute('aria-label') || d.innerText || '').trim().split('\n')[0] || '').slice(0, 60)
  })
  const prep = [...document.querySelectorAll('[data-prep-state]')].map((e) => e.getAttribute('data-prep-state'))
  return { dialogs, prep, native_fallback: !!document.querySelector('[data-prep-native-fallback]') }
}).catch(() => ({ dialogs: [], prep: [], native_fallback: false }))

async function settle(first = 350) {
  await page.waitForTimeout(first)
  // 真人会等转圈停下；连着两次都闲才算停，最多 20 秒（到点仍在忙就照实拍下来）
  for (let i = 0, quiet = 0; i < 50 && quiet < 2; i++) {
    const busy = inflight.size > 0 || (await page.evaluate(() => !!document.querySelector('.animate-spin, [aria-busy=true]')).catch(() => false))
    quiet = busy ? 0 : quiet + 1
    await page.waitForTimeout(400)
  }
}

async function observe(shot) {
  await settle()
  controls = await page.evaluate(() => {
    const out = []
    const seen = new Set()
    const sel = 'button, a[href], input, textarea, select, [role=button], [role=menuitem], [role=option], [role=tab], [role=treeitem], [role=switch], [role=checkbox], [role=radio], [contenteditable=true], [data-studio-file], [data-object-id], [data-card], [data-card-add]'
    // 写在上面、看得见的字：读屏专用（sr-only）与还没显形（opacity 0）的不算——把它们报出去，模型会以为整张卡片就是那颗按钮
    const shown = (el) => {
      const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
      let t = ''
      for (let n = w.nextNode(); n; n = w.nextNode()) {
        let ok = true
        for (let p = n.parentElement; p && ok; p = p.parentElement) {
          const c = getComputedStyle(p)
          if (c.opacity === '0' || c.visibility === 'hidden' || (p.classList.contains('sr-only'))) ok = false
          if (p === el) break
        }
        if (ok) t += ' ' + n.data
      }
      return t
    }
    for (const el of document.querySelectorAll(sel)) {
      const r = el.getBoundingClientRect()
      if (r.width < 6 || r.height < 6 || r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) continue
      if (getComputedStyle(el).opacity === '0') continue // 悬停才显形的按钮：没显形就不报
      const x = Math.min(Math.max(r.left + r.width / 2, 1), innerWidth - 2)
      const y = Math.min(Math.max(r.top + r.height / 2, 1), innerHeight - 2)
      const hit = document.elementFromPoint(x, y)
      if (!hit || !(el.contains(hit) || hit.contains(el))) continue // 被别的东西盖住 = 看不见
      const k = `${Math.round(x)},${Math.round(y)}`
      if (seen.has(k)) continue
      seen.add(k)
      const text = (shown(el).trim() || (el.matches('input,textarea,select') ? el.value || el.placeholder : '') || '').replace(/\s+/g, ' ').trim().slice(0, 60)
      const off = el.disabled || el.getAttribute('aria-disabled') === 'true'
      out.push({ text: text || (el.matches('input,textarea,select') ? '输入框' : '图标按钮'), x: Math.round(x), y: Math.round(y), disabled: !!off })
    }
    return out
  })
  await page.screenshot({ path: shot })
  const machine = { ...(await machineView()), net: net.splice(0), attempts: [...attempts.values()] }
  return { controls: controls.map((c, i) => ({ id: i + 1, ...c })), downloads, errors: errors.splice(0), machine }
}

/** 点击前后画面有没有变化：用来认「点了没反应」 */
const fingerprint = () => page.evaluate(() => document.body.innerText.length + '|' + document.querySelectorAll('*').length + '|' + (document.activeElement?.outerHTML.length ?? 0) + '|' + location.href)

function at(a) {
  if (a.target) {
    const c = controls[a.target - 1]
    if (!c) throw new Error(`没有编号 ${a.target}`)
    return c
  }
  if (typeof a.x === 'number' && typeof a.y === 'number') return { x: a.x, y: a.y }
  throw new Error('没说点哪里')
}

async function act(a) {
  const before = await fingerprint()
  const mods = a.action === 'shift_click' ? ['Shift'] : a.action === 'cmd_click' ? ['ControlOrMeta'] : []
  if (['click', 'shift_click', 'cmd_click', 'double_click', 'right_click', 'hover'].includes(a.action)) {
    const p = at(a)
    for (const m of mods) await page.keyboard.down(m)
    if (a.action === 'hover') await page.mouse.move(p.x, p.y)
    else await page.mouse.click(p.x, p.y, { clickCount: a.action === 'double_click' ? 2 : 1, button: a.action === 'right_click' ? 'right' : 'left' })
    for (const m of mods) await page.keyboard.up(m)
    if (a.action === 'hover') await page.waitForTimeout(900)
  } else if (a.action === 'drag') {
    const p = at(a)
    await page.mouse.move(p.x, p.y)
    await page.mouse.down()
    await page.mouse.move(a.to_x, a.to_y, { steps: 12 })
    await page.mouse.up()
  } else if (a.action === 'type') await page.keyboard.type(String(a.text ?? ''), { delay: 15 })
  else if (a.action === 'key') await page.keyboard.press(String(a.text ?? 'Enter').replace(/cmd|ctrl/i, 'ControlOrMeta'))
  else if (a.action === 'scroll') {
    const p = a.target || typeof a.x === 'number' ? at(a) : { x: 720, y: 450 }
    await page.mouse.move(p.x, p.y)
    await page.mouse.wheel(0, a.text === 'up' ? -500 : 500)
  } else if (a.action === 'wait') await page.waitForTimeout(4000)
  else throw new Error(`不认识的动作 ${a.action}`)
  await settle(['type', 'key'].includes(a.action) ? 900 : 350)
  return { changed: (await fingerprint()) !== before }
}

const rl = readline.createInterface({ input: process.stdin })
for await (const line of rl) {
  let reply
  let m = null
  try {
    m = JSON.parse(line)
    if (m.cmd === 'quit') break
    reply = m.cmd === 'observe' ? await observe(m.shot) : await act(m)
  } catch (e) {
    reply = { error: String(e?.message ?? e).slice(0, 300) }
  }
  if (!m?.reply) continue
  fs.writeFileSync(m.reply + '.tmp', JSON.stringify(reply))
  fs.renameSync(m.reply + '.tmp', m.reply)
}
await browser.close()
process.exit(0)
