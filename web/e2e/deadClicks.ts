/**
 * 「点了没反应」探测器（`no-dead-clicks.spec.ts` 的内核，规则：docs/rules/frontend/ui-visual-discipline.md「不许无声失败」）。
 *
 * 主语：**一次真实指针点击**之后的页面——问「用户看得见 / 摸得着的结果有没有」。有以下任一项就算有反应：
 *   1. DOM 变了（子树增删、属性、文字），但不算：气泡（`[data-tooltip]` / `[role=tooltip]`）里的变化、点击前 400 ms 静默期内
 *      就在自己动的节点（时钟、轮询刷新）、被点控件自己因悬停 / 按压带上的 `data-state` / `aria-describedby`；
 *   2. 发出了网络请求（fetch / xhr / 文档；点击前静默期内就在轮询的同一地址不算）；
 *   3. 焦点落到了**别的**元素上（落在被点控件自己身上不算——每次点击都会这样，是恒真信号）；
 *   4. 弹出对话框（`window.alert`）/ 下载 / 新窗口 / 文件选择器 / 主框架跳转；
 *   5. 写了剪贴板（`navigator.clipboard.writeText` / `execCommand('copy')`）。
 * 状态栏文字、选区变化、弹窗打开都会落成 DOM 变化，所以 (1) 已经覆盖。
 *
 * 结构性不探的两类（不是跳过用例，是「再点一下本来就不该有变化」）：已选中的 tab / radio / 单选菜单项 / `aria-current` 的导航项；置灰的控件（交给静态扫描）。
 */
import type { Page } from '@playwright/test'

/** 值得点的控件。输入框不在内（点它只是聚焦）；`combobox` 是下拉触发器，点开列表就是 DOM 变化。 */
const CONTROL_SELECTOR =
  'button, [role="button"], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="switch"], [role="checkbox"], [role="tab"], [role="radio"], [role="combobox"], [role="treeitem"], [role="option"], summary, a[href]'

export interface Control {
  /** 稳定身份：角色 | 名字 | 前两个 data-* 锚点；同身份的第几个由 `nth` 区分（不用位置坐标、不用类名） */
  key: string
  nth: number
}

export interface ProbeResult extends Control {
  /** 触发的信号；空 = 点了没反应 */
  signals: string[]
  /** 新鲜状态下找不到它（前面某次点击改了持久化的设置、界面少了这一项）：没点成，不算有反应也不算没反应，由调用方限量 */
  stale?: boolean
}

export interface Skip {
  /** 匹配 `Control.key` */
  match: RegExp
  /** 为什么不点——必填，写不出理由就别加 */
  reason: string
}

/** 页面内：列出 scope 里此刻可见、可点、未置灰的控件。 */
function listControls(args: { scope: string; selector: string }): Control[] {
  const roots = Array.from(document.querySelectorAll(args.scope))
  if (roots.length === 0) return []
  const seen = new Map<string, number>()
  const out: Control[] = []
  const nameOf = (el: Element): string => {
    const raw =
      el.getAttribute('aria-label') ||
      (el as HTMLElement).innerText ||
      el.textContent ||
      el.getAttribute('title') ||
      ''
    return raw.replace(/\s+/g, ' ').trim().slice(0, 40)
  }
  const els = new Set(roots.flatMap((r) => Array.from(r.querySelectorAll(args.selector))))
  for (const el of els) {
    const h = el as HTMLElement
    if (el.closest('[data-tooltip], [role="tooltip"], [inert], [aria-hidden="true"]')) continue
    if ((h as HTMLButtonElement).disabled || el.getAttribute('aria-disabled') === 'true' || el.hasAttribute('data-disabled')) continue
    const role = el.getAttribute('role') ?? el.tagName.toLowerCase()
    const cur = el.getAttribute('aria-current')
    if (cur && cur !== 'false') continue
    if ((role === 'tab' && el.getAttribute('aria-selected') === 'true') || ((role === 'radio' || role === 'menuitemradio') && (el.getAttribute('aria-checked') === 'true' || el.hasAttribute('data-state') && el.getAttribute('data-state') === 'checked'))) continue
    const cs = getComputedStyle(h)
    const r = h.getBoundingClientRect()
    if (r.width < 2 || r.height < 2 || cs.visibility !== 'visible' || cs.display === 'none' || Number(cs.opacity) < 0.05) continue
    if (r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) continue
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)
    if (!hit || !(hit === el || el.contains(hit) || hit.contains(el))) continue
    const anchors = Array.from(el.attributes)
      .filter((a) => a.name.startsWith('data-') && !/^data-(state|radix|highlighted|orientation|active|disabled|side|align|motion|variant|selected|pressed|expanded|open)/.test(a.name))
      .slice(0, 2)
      .map((a) => `${a.name}=${a.value}`.slice(0, 40))
    const key = `${role}|${nameOf(el)}|${anchors.join(',')}`
    const nth = seen.get(key) ?? 0
    seen.set(key, nth + 1)
    out.push({ key, nth })
  }
  return out
}

/** 页面内：把第 nth 个同身份控件滚进视野，返回中心点；找不到返回 null。 */
function locate(args: { scope: string; selector: string; key: string; nth: number }): { x: number; y: number } | null {
  const roots = Array.from(document.querySelectorAll(args.scope))
  if (roots.length === 0) return null
  let n = 0
  const nameOf = (el: Element): string =>
    (el.getAttribute('aria-label') || (el as HTMLElement).innerText || el.textContent || el.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 40)
  const els = new Set(roots.flatMap((r) => Array.from(r.querySelectorAll(args.selector))))
  for (const el of els) {
    if (el.closest('[data-tooltip], [role="tooltip"], [inert], [aria-hidden="true"]')) continue
    if ((el as HTMLButtonElement).disabled || el.getAttribute('aria-disabled') === 'true' || el.hasAttribute('data-disabled')) continue
    const role = el.getAttribute('role') ?? el.tagName.toLowerCase()
    const cur = el.getAttribute('aria-current')
    if (cur && cur !== 'false') continue
    const anchors = Array.from(el.attributes)
      .filter((a) => a.name.startsWith('data-') && !/^data-(state|radix|highlighted|orientation|active|disabled|side|align|motion|variant|selected|pressed|expanded|open)/.test(a.name))
      .slice(0, 2)
      .map((a) => `${a.name}=${a.value}`.slice(0, 40))
    if (`${role}|${nameOf(el)}|${anchors.join(',')}` !== args.key) continue
    if (n++ !== args.nth) continue
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    const r = el.getBoundingClientRect()
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 }
  }
  return null
}

/** 页面内：装观察器。先静默 `quietMs` 学「自己就在动」的节点，再进入记录态。 */
async function arm(quietMs: number): Promise<void> {
  type W = Window & { __dc?: { noise: Set<Node>; hits: string[]; recording: boolean; clip: number; target: Element | null; before: Element | null; obs: MutationObserver } }
  const w = window as W
  w.__dc?.obs.disconnect()
  // 观察器回调、页内读取、点击前后的写入共用**这一个**对象（拷贝一份会让回调永远看见 recording=false）
  const st = { noise: new Set<Node>(), hits: [] as string[], recording: false, clip: 0, target: null as Element | null, before: document.activeElement as Element | null, obs: null as unknown as MutationObserver }
  const isTip = (n: Node | null): boolean => {
    const el = n instanceof Element ? n : n?.parentElement
    return !!el?.closest('[data-tooltip], [role="tooltip"], [data-radix-popper-content-wrapper]:has([data-tooltip])')
  }
  // 只认「恰好是那个节点」：祖先在动不等于整棵子树都在动（对话框进场动画会改外层的 style，不能把里面的点击一并洗掉）
  const inNoise = (n: Node): boolean => st.noise.has(n)
  const obs = new MutationObserver((recs) => {
    for (const r of recs) {
      if (!st.recording) {
        st.noise.add(r.target)
        continue
      }
      if (isTip(r.target) || inNoise(r.target)) continue
      if (r.type === 'childList') {
        const nodes = [...Array.from(r.addedNodes), ...Array.from(r.removedNodes)]
        if (nodes.length > 0 && nodes.every((n) => isTip(n) || (n instanceof Element && !!n.querySelector('[data-tooltip]') && n.getAttribute('data-radix-popper-content-wrapper') !== null))) continue
      }
      if (r.type === 'attributes' && st.target && (r.target === st.target) && /^(data-state|aria-describedby|data-highlighted|data-pressed)$/.test(r.attributeName ?? '')) continue
      st.hits.push(`dom:${r.type}`)
    }
  })
  obs.observe(document.documentElement, { subtree: true, childList: true, attributes: true, characterData: true })
  const clipWrap = <T extends object>(o: T, k: keyof T) => {
    const orig = o[k] as unknown as (...a: unknown[]) => unknown
    if (typeof orig !== 'function' || (orig as { __dc?: boolean }).__dc) return
    const wrapped = function (this: unknown, ...a: unknown[]) {
      st.clip++
      return orig.apply(this, a)
    }
    ;(wrapped as { __dc?: boolean }).__dc = true
    ;(o as Record<string, unknown>)[k as string] = wrapped
  }
  try {
    clipWrap(navigator.clipboard as unknown as { writeText: () => void }, 'writeText')
  } catch { /* 无剪贴板权限的页面 */ }
  clipWrap(document as unknown as { execCommand: () => void }, 'execCommand')
  st.obs = obs
  w.__dc = st
  // 进场动画（对话框 pop-in、抽屉滑入）先放完：它们会改样式，混进静默期会把真实反应的底噪抬高
  const t0 = Date.now()
  while (document.getAnimations().some((a) => a.playState === 'running' && a.effect?.getTiming().iterations !== Infinity) && Date.now() - t0 < 1500) {
    await new Promise((r) => setTimeout(r, 50))
  }
  await new Promise((r) => setTimeout(r, quietMs))
  obs.takeRecords()
  st.recording = true
}

export interface ProbeOptions {
  scope: string
  /** 带着修饰键点（Shift+点选、⌘+点选这类「多选 / 追加」手势也不许没反应）；结果的 key 带 `+Shift` 后缀 */
  modifier?: 'Shift' | 'Control' | 'Meta' | 'Alt'
  /** 观察窗口上限（ms）：窗口内任何信号都算有反应 */
  observeMs?: number
  /** 点击前静默期（ms），用来学「自己就在动」的噪声 */
  quietMs?: number
}

/** 一次探测需要的页面级监听；每个 page 只装一次。 */
export function watchPage(page: Page) {
  const events: string[] = []
  const quietUrls = new Set<string>()
  let quiet = false
  page.on('request', (rq) => {
    const t = rq.resourceType()
    if (t !== 'fetch' && t !== 'xhr' && t !== 'document') return
    if (quiet) quietUrls.add(rq.url())
    else if (!quietUrls.has(rq.url())) events.push(`net:${rq.method()} ${new URL(rq.url()).pathname}`)
  })
  page.on('dialog', (d) => {
    // 「有未保存改动，确定离开？」是我们自己重载页面时弹的，不是点击的结果：放行离开、不记信号（dismiss 会让重载被取消 = ERR_ABORTED）
    if (d.type() === 'beforeunload') {
      void d.accept().catch(() => undefined)
      return
    }
    events.push('dialog')
    void d.dismiss().catch(() => undefined)
  })
  page.on('download', () => events.push('download'))
  page.on('popup', () => events.push('popup'))
  page.on('filechooser', () => events.push('filechooser'))
  page.on('framenavigated', (f) => {
    if (f === page.mainFrame() && !quiet) events.push('navigate')
  })
  return {
    events,
    quietUrls,
    setQuiet(v: boolean) {
      quiet = v
    },
  }
}
export type Watcher = ReturnType<typeof watchPage>

/** 列出当前 scope 里的控件（不点）。连读两次一致才算稳定（抽屉滑入、列表刚挂载时第一次读会少），最多等 8 秒。 */
export async function enumerate(page: Page, scope: string): Promise<Control[]> {
  let prev = ''
  let cur: Control[] = []
  for (let i = 0; i < 27; i++) {
    cur = await page.evaluate(listControls, { scope, selector: CONTROL_SELECTOR })
    const sig = JSON.stringify(cur)
    if (cur.length > 0 && sig === prev) return cur
    prev = sig
    await page.waitForTimeout(300)
  }
  return cur
}

/** 回到新鲜状态：先清本页的持久化 UI 状态（上一次点击可能留下「在首页」「设置停在某一页」之类），再载入。 */
export async function gotoFresh(page: Page, url: string): Promise<void> {
  await page
    .evaluate(() => {
      try {
        localStorage.clear()
        sessionStorage.clear()
        // 同一地址再 goto 会被浏览器当成重新载入、`history.state` 原样带过去（首页 / 项目选择器就靠它记着），要先抹掉
        history.replaceState(null, '')
      } catch {
        /* 空白页没有存储 */
      }
    })
    .catch(() => undefined)
  // 上一次点击可能刚触发了一次跳转（外链、重载）：撞上它会 ERR_ABORTED，等它落定再来一次
  for (let i = 0; ; i++) {
    try {
      await page.goto(url)
      return
    } catch (e) {
      if (i >= 2 || !String(e).includes('ERR_ABORTED')) throw e
      await page.waitForLoadState('load').catch(() => undefined)
    }
  }
}

/** 点一个控件并判有没有反应。调用方负责这之前已处在「新鲜状态」。 */
export async function probe(page: Page, w: Watcher, c: Control, opts: ProbeOptions): Promise<ProbeResult> {
  const observeMs = opts.observeMs ?? 1200
  w.setQuiet(true)
  await page.evaluate(arm, opts.quietMs ?? 400)
  w.setQuiet(false)
  w.events.length = 0
  let pos = await page.evaluate(locate, { scope: opts.scope, selector: CONTROL_SELECTOR, key: c.key, nth: c.nth })
  for (let i = 0; !pos && i < 16; i++) {
    await page.waitForTimeout(250)
    pos = await page.evaluate(locate, { scope: opts.scope, selector: CONTROL_SELECTOR, key: c.key, nth: c.nth })
  }
  if (!pos) return { ...c, signals: [], stale: true }
  await page.evaluate(
    ({ x, y, selector }) => {
      const st = (window as unknown as { __dc: { target: Element | null; before: Element | null } }).__dc
      // 点在图标按钮的 SVG 上时 elementFromPoint 给的是 SVG 后代，而悬停气泡带来的 aria-describedby / data-state 变化落在外层按钮上：
      // 先归到最近的可交互祖先（就是被枚举的那个控件本身），悬停噪声才按「控件自己」排除。
      const hit = document.elementFromPoint(x, y)
      st.target = hit?.closest(selector) ?? hit
      st.before = document.activeElement
    },
    { ...pos, selector: CONTROL_SELECTOR },
  )
  if (opts.modifier) await page.keyboard.down(opts.modifier)
  try {
    await page.mouse.click(pos.x, pos.y)
  } finally {
    if (opts.modifier) await page.keyboard.up(opts.modifier)
  }
  const deadline = Date.now() + observeMs
  let signals: string[] = []
  for (;;) {
    const page$ = await page.evaluate(() => {
      const st = (window as unknown as { __dc: { hits: string[]; clip: number; target: Element | null; before: Element | null } }).__dc
      const a = document.activeElement
      const t = st.target
      const focusMoved = !!a && a !== st.before && a !== document.body && !(t && (t === a || t.contains(a) || a.contains(t)))
      return { dom: st.hits.length, clip: st.clip, focusMoved }
    })
    signals = []
    if (page$.dom > 0) signals.push('dom')
    if (page$.clip > 0) signals.push('clipboard')
    if (page$.focusMoved) signals.push('focus')
    signals.push(...w.events)
    if (signals.length > 0 || Date.now() > deadline) break
    await page.waitForTimeout(50)
  }
  return { ...c, key: opts.modifier ? `${c.key} +${opts.modifier}` : c.key, signals }
}

export function summarize(results: ProbeResult[]): { dead: ProbeResult[]; probed: number; stale: number } {
  const real = results.filter((r) => !r.stale)
  return { dead: real.filter((r) => r.signals.length === 0), probed: real.length, stale: results.length - real.length }
}

/** 有任何一次点击没反应就抛出，把每个没反应的控件写清楚。 */
export function assertNoDeadClicks(surface: string, results: ProbeResult[]): void {
  const { dead, probed } = summarize(results)
  if (dead.length === 0) return
  const lines = dead.map((d) => `  - ${d.key}${d.nth ? `（同名第 ${d.nth + 1} 个）` : ''}`)
  throw new Error(
    `「${surface}」里 ${dead.length}/${probed} 个控件点了没有任何反应（DOM / 网络 / 焦点 / 对话框 / 下载 / 剪贴板都没变）：\n${lines.join('\n')}\n` +
      '规则「不许无声失败」：每次点击要么有结果，要么说清为什么不行、下一步做什么。' +
      '修法：让它做事或给一句原因；确属「再点本来就没变化」的，加进 no-dead-clicks.spec.ts 的 SKIPS 并写理由。',
  )
}
