/**
 * 舞台换图源时把那一刻画布上的图「钉住」（ADR 0229 舞台）：快照 → 副本的真引擎（精修站接上引擎）、真引擎 → 快照（退回离线）。
 *
 * 换源那一刻产品画布上这张运行时图还没有新产物：副本是新复制的、渲染要等引擎（Windows 上冷启动一两秒），这期间产品照它的规矩
 * 画「由脚本生成的图 / 双击即可编辑」的占位框（`RuntimePlaceholder`）——在引导里，上一站还好好的图会变成灰框再变回图。
 * 这里在换源**之前**把这张图的显示层克隆一份，盖在原位（只盖图本身，不接点击），等新图源真的画出来（占位不在、有 svg / 位图、
 * 不在「收起旧图」那一拍）再撤掉。占位框本身在舞台里一律不画（`stage.css`），钉住期间盖着的就是上一帧那张图。
 *
 * 不碰产品组件：克隆挂在舞台自己的根下（`document.body` 末尾），位置每帧按原图的屏幕矩形跟（镜头 / 缩放变了也跟着）。
 * 等太久（`HOLD_MAX_MS`）就撤：宁可露出空白，也不让一张旧图一直盖着真界面。
 */

export const HOLD_ATTR = 'data-stage-figure-hold'
/** 最多钉这么久（毫秒）：引擎真的画不出来时，引导自己的退路（15 s 后退回快照）会接手 */
export const HOLD_MAX_MS = 20_000
/**
 * 换源之后多久还「没有任何换源的迹象」（图源键没变、也没出现过占位）就当这次换源不经过空白、直接撤（毫秒）。
 * 换源是同一拍里的同步状态切换：真要经过占位，占位在头一两帧里就出现了
 */
export const HOLD_QUIET_MS = 800

/** 此刻还钉着的那几份的「按原图当前位置重摆」；`replaceFigureHolds` 逐个调 */
const activePlacers = new Set<() => void>()

/**
 * 现在就把所有钉住的那一帧按原图此刻的外框重摆一次（同步）。外层据「取景放好了」露出舞台之前调：钉住那一帧平时只在 rAF 里
 * 跟位置，舞台窗口被遮着 / 刷新慢时（Windows 打包版 WebKit 上约 300ms）rAF 不跑，露出的头几帧盖着的还是换源那一刻的外框
 * （图宽 916 → 430，issue #2614），用户看到旧大小的一张图缩一下。
 */
export function replaceFigureHolds(): void {
  for (const place of [...activePlacers]) place()
}

/** rAF 之外的兜底：钉住期间每隔这么久（毫秒）用计时器再摆一次（计时器不受 rAF 节流 / 暂停影响） */
export const HOLD_PLACE_INTERVAL_MS = 50

function displayOf(panelId: string): HTMLElement | null {
  // 画布上那一份优先（画布之外的缩略 / 列表里可能有同 id 的另一份，外框不是用户看到的那张图）
  const sel = `[data-object-id="${CSS.escape(panelId)}"]`
  const obj = document.querySelector<HTMLElement>(`[data-canvas-stage] ${sel}`) ?? document.querySelector<HTMLElement>(sel)
  return obj?.querySelector<HTMLElement>('[data-display]') ?? null
}

/** 这张图此刻画好了没有：有 svg / 位图、没有占位、内容层不是「收起旧图」那一拍（opacity 0） */
export function figureShown(panelId: string): boolean {
  const display = displayOf(panelId)
  if (!display || display.querySelector('[data-runtime-placeholder]')) return false
  const svg = display.querySelector('[data-element-svg]')
  const img = display.querySelector<HTMLImageElement>('img')
  if (!svg && !(img && img.complete && img.naturalWidth > 0)) return false
  const content = display.firstElementChild as HTMLElement | null
  return !content || content.style.opacity !== '0'
}

/**
 * 钉住 `panelId` 这张图此刻的样子，直到 `figureId()`（每次检查时重取：换源后文档会换成副本的那一份）指向的图画出来。
 * 此刻没有画好的图可钉（本来就是空白 / 占位）→ 什么都不做。回一个撤销函数（立即撤掉，幂等）。
 */
export function holdFigure(panelId: string | null | undefined, figureId: () => string | null | undefined = () => panelId): () => void {
  if (!panelId || !figureShown(panelId)) return () => {}
  const source = displayOf(panelId)!
  const overlay = document.createElement('div')
  overlay.setAttribute(HOLD_ATTR, '')
  overlay.setAttribute('aria-hidden', 'true')
  Object.assign(overlay.style, { position: 'fixed', pointerEvents: 'none', overflow: 'hidden', zIndex: '1' })
  const clone = source.cloneNode(true) as HTMLElement
  clone.removeAttribute('data-display')
  Object.assign(clone.style, { position: 'absolute', left: '0', top: '0', transformOrigin: '0 0' })
  overlay.appendChild(clone)
  document.body.appendChild(overlay)

  let tracked: HTMLElement | null = source
  // 原图外框一变就同步重摆：换源、舞台取景落定都会让原图缩放 / 换尺寸，只靠 rAF 与 50 ms 计时器，Windows 打包版 WebKit 上会晚约 140 ms
  // （issue #2712：露出的头几帧钉住的那一帧还是旧宽度 916 → 430）。没有 ResizeObserver 的环境（老内核、jsdom）退回 rAF 与计时器
  const resizeObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => place())
  // 换源的迹象：图源键（`data-display-key`）变了，或者中间出现过占位 / 空白
  const key0 = source.getAttribute('data-display-key')
  let sawGap = false
  const place = () => {
    const now = figureId()
    // 换源那一拍新文档的那张图可能还没挂上：先认当前图 id，再认最初钉的那张，最后才认上一次跟的元素（它已被摘掉就不跟，留在原处）
    const el = (now && displayOf(now)) || (panelId && displayOf(panelId)) || (tracked?.isConnected ? tracked : null)
    if (!el) return
    if (el !== tracked) {
      // 换了一个元素：重新挂尺寸观察（`ResizeObserver` 在同一帧布局之后、绘制之前回调，不依赖 rAF / 计时器排得上）
      resizeObserver?.disconnect()
      resizeObserver?.observe(el)
      tracked = el
    }
    const r = el.getBoundingClientRect()
    const w = el.offsetWidth || r.width
    const h = el.offsetHeight || r.height
    Object.assign(overlay.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px` })
    Object.assign(clone.style, { width: `${w}px`, height: `${h}px`, transform: `scale(${w ? r.width / w : 1})` })
  }
  if (tracked) resizeObserver?.observe(tracked)
  // 镜头（世界层 transform）的过渡走完 / 被打断那一刻：原图自己的布局尺寸没变，外框是被祖先的 transform 带着变的，`ResizeObserver` 看不到，
  // 这里同步补摆一次
  document.addEventListener('transitionend', place, true)
  document.addEventListener('transitioncancel', place, true)
  place()
  document.documentElement.dataset.holdCreatedAt = String(Date.now()) // 诊断：最近一次钉住的创建时刻（e2e 失败信息用）
  activePlacers.add(place)
  const placeTimer = window.setInterval(place, HOLD_PLACE_INTERVAL_MS)

  let done = false
  const started = Date.now()
  let readyFrames = 0
  let raf = 0
  const release = () => {
    if (done) return
    done = true
    cancelAnimationFrame(raf)
    window.clearInterval(placeTimer)
    resizeObserver?.disconnect()
    document.removeEventListener('transitionend', place, true)
    document.removeEventListener('transitioncancel', place, true)
    activePlacers.delete(place)
    overlay.remove()
  }
  const tick = () => {
    if (done) return
    const id = figureId()
    const shown = !!id && figureShown(id)
    if (!shown) sawGap = true
    const switched = sawGap || (!!id && displayOf(id)?.getAttribute('data-display-key') !== key0)
    const elapsed = Date.now() - started
    // 新图连着两帧都已画好才撤（位图解码后的第一帧可能还没上屏）；没有换源迹象的，过了 `HOLD_QUIET_MS` 照常撤
    readyFrames = shown && (switched || elapsed > HOLD_QUIET_MS) ? readyFrames + 1 : 0
    if (readyFrames >= 2 || elapsed > HOLD_MAX_MS) {
      release()
      return
    }
    place()
    raf = requestAnimationFrame(tick)
  }
  raf = requestAnimationFrame(tick)
  return release
}
