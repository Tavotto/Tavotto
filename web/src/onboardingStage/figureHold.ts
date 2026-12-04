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

/** 世界层此刻排进 DOM 的缩放（`[data-world-transform]` style 里的 scale）；量不到回 null */
function worldScale(): number | null {
  const layer = document.querySelector<HTMLElement>('[data-canvas-stage] [data-world-transform]')
  const s = Number(/scale\(([-+\d.e]+)\)/.exec(layer?.style.transform ?? '')?.[1])
  return s > 0 && Number.isFinite(s) ? s : null
}

function displayOf(panelId: string): HTMLElement | null {
  const obj = document.querySelector<HTMLElement>(`[data-object-id="${CSS.escape(panelId)}"]`)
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
  // 钉住的是那一刻图的样子：大小按那一刻的世界尺寸 × 此刻的缩放算，只跟随位置与缩放、不跟随外框尺寸——换源后产品会按渲染回来的图幅
  // 静默改面板外框（`useEngineSync` 的 `nativeSizeFixes`），盖着的那张不该跟着变大变小（CI：同一缩放下图宽 916 → 430）
  const r0 = source.getBoundingClientRect()
  const s0 = worldScale()
  const world0 = s0 ? { w: r0.width / s0, h: r0.height / s0 } : null
  // 换源的迹象：图源键（`data-display-key`）变了，或者中间出现过占位 / 空白
  const key0 = source.getAttribute('data-display-key')
  let sawGap = false
  const place = () => {
    const now = figureId()
    const el = (now && displayOf(now)) || (tracked?.isConnected ? tracked : null)
    if (!el) return
    tracked = el
    const r = el.getBoundingClientRect()
    const s = worldScale()
    const sw = world0 && s ? world0.w * s : r.width
    const sh = world0 && s ? world0.h * s : r.height
    // 克隆的排版尺寸是钉住那一刻原图的 CSS 尺寸，按屏幕尺寸缩放
    const w = source.offsetWidth || r0.width
    const h = source.offsetHeight || r0.height
    Object.assign(overlay.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${sw}px`, height: `${sh}px` })
    Object.assign(clone.style, { width: `${w}px`, height: `${h}px`, transform: `scale(${w ? sw / w : 1}, ${h ? sh / h : 1})` })
  }
  place()

  let done = false
  const started = Date.now()
  let readyFrames = 0
  let raf = 0
  const release = () => {
    if (done) return
    done = true
    cancelAnimationFrame(raf)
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
