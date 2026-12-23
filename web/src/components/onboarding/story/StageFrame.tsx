import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { PRODUCT_NAME } from '@/lib/brand'
import { prefersReducedMotion } from '@/lib/motion'
import { WINDOW_CONTROLS_HEIGHT, windowChrome, type WindowChrome } from '@/lib/desktop'
import { currentLocale } from '@/i18n'
import { cn } from '@/lib/utils'
import { useUiStore } from '@/store/uiStore'
import {
  messageFrom,
  postToStage,
  STAGE_COMMAND,
  STAGE_COPIES,
  STAGE_PROGRESS,
  STAGE_READY,
  STAGE_RECTS,
  STAGE_SETTLED,
  type Box,
  type Moment,
  type StageCommand,
  STAGE_LOCALES,
  type StageFocus,
  type StageLocale,
  type StageProgress,
  type StageTarget,
  type StageTemplate,
} from '@/onboardingStage/protocol'
import { BASE_W, cameraFor, isDialogCamera, moveDuration, quantizeBox, SWAP_MAX_MS, windowHeight, type Cam, type StageCamera } from './stageCamera'

/** 画框：舞台上、左两边一致的暖色留白，工作台的左上圆角落在画框里 */
const FRAME = 22
/** 画框的最大宽度（屏幕像素）：超过的部分变成画框上、左两边相等的暖色留白 */
const CAP_W = 1500


/**
 * 画框的上、左留白（相等）：舞台区宽 `width` 时。超大屏多出来的宽度变成留白（画框最宽 `CAP_W`）。
 * Windows 无框窗（`menu-button`）：右上角的窗口按钮压在引导层之上——留白至少让出它那一条高，窗口按钮落在
 * 画框上方的暖色留白里，不压在舞台里的页签 / 缩放这些真控件上；左留白跟着一样宽（上、左相等）
 */
export function frameInset(width: number, chrome: WindowChrome): number {
  const frame = chrome === 'menu-button' ? Math.max(FRAME, WINDOW_CONTROLS_HEIGHT) : FRAME
  return Math.round(frame + Math.max(0, (width - frame - CAP_W) / 2))
}

/** 舞台页地址：同源、同一份构建产物（主入口按查询参数分流，ADR 0229 §2）；外观跟着外面这一扇窗 */
/** 舞台的地址：主题与界面语言都放在地址里，舞台在挂界面之前就定下（首条命令到达前不先画一帧别的语言） */
export const stageSrc = (theme: string, locale: StageLocale): string =>
  `/?stage=1&theme=${encodeURIComponent(theme)}&locale=${encodeURIComponent(locale)}`

/** 外层此刻的界面语言 → 舞台认得的语言（与界面同一个十一门闭集；认不出的一律按英文） */
export const stageLocaleOf = (locale: string): StageLocale => ((STAGE_LOCALES as readonly string[]).includes(locale) ? (locale as StageLocale) : 'en-US')

/**
 * 舞台里那扇窗：一个同源 iframe，里面跑的是**真工作台本身**（`/?stage=1` → `onboardingStage/`），不是照着画的一份。
 * 这里管三件事：画框（上、左暖色留白，圆角窗口落在框里）；把「此刻是哪一步」发进去（`protocol.postToStage`）；当镜头——
 * 以接近原大的比例显示，平移 / 缩放到这一站要用的那一块，其余落在画面外（取景计算在 `stageCamera.ts`）。
 *
 * 视口宽 1280（真工作台的宽布局），高随镜头：每一站整扇窗正好铺满画框，贴底的数据条、浮动工具条完整在画面里；
 * 换站时高度和镜头一起过渡（真界面跟着重排，像窗口被拉高了一点）。
 * 里面第一帧画好之前窗是透明的（等舞台报 ready），用户看不到任何加载过程。收消息一律经 `protocol.messageFrom`（同源 + 来自自己那扇
 * iframe + 形状对）。
 */
export function StageFrame({
  moment,
  preview,
  story,
  focus,
  target,
  pressing,
  camera,
  interactive = false,
  reset = 0,
  live = null,
  warm = null,
  capsRev = '',
  realCaps = false,
  finale = false,
  hidden = false,
  onProgress,
  onCopies,
  onTarget,
  targetLabel,
}: {
  moment: Moment
  preview: string | null
  story: string | null
  focus: StageFocus
  target: StageTarget
  pressing: boolean
  camera: StageCamera
  /** 这一站用户能不能亲手在右边操作（只有精修那一站） */
  interactive?: boolean
  /** 数字一变就把这一刻重新放回去（「重来」） */
  reset?: number
  /** 接真引擎：随包示例的哪一份模板；null = 只放快照 */
  live?: StageTemplate | null
  /** 提前备好下一站要接引擎的那份模板（后台开副本、预热，不换画面） */
  warm?: StageTemplate | null
  /** 外层连接状态一变，舞台里的助手栏跟着重读能力表 */
  capsRev?: string
  /** 助手那一站起：右栏按用户此刻真的 AI 连接状态显示 */
  realCaps?: boolean
  /** 收尾：关掉导出对话框，镜头回到这张图 */
  finale?: boolean
  /** 这一站右侧不看舞台（助手站换成气泡矩阵）：淡出、不接点击，但照常挂着、照常跑（后面几站还要用） */
  hidden?: boolean
  onProgress?: (p: StageProgress) => void
  /** 舞台此刻开着的全部示例副本（短 id）：外层离开引导 / 页面卸载时关掉它们 */
  onCopies?: (copies: string[]) => void
  /**
   * 指示圈圈着的那个真控件被点了：给了就在圈的位置盖一块透明按钮，点它 = 外层左边的主按钮（指针照全站规矩是箭头，不用手形）。
   * 圈出来的东西看着就该能点（12-07 beta 上手反馈：导出站圈着「开始导出」却点不动）；舞台本身照旧只看不点
   */
  onTarget?: () => void
  /** 那块按钮的可达名（= 左边主按钮的文字） */
  targetLabel?: string
}) {
  const progressRef = useRef(onProgress)
  progressRef.current = onProgress
  const copiesRef = useRef(onCopies)
  copiesRef.current = onCopies
  const clip = useRef<HTMLDivElement>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  const [size, setSize] = useState<{ w: number; h: number } | null>(null)
  const [ready, setReady] = useState(false)
  // 导出对话框的真位置（舞台报上来的，虚拟坐标）：导出与收尾的镜头按它取景
  const [dialogRect, setDialogRect] = useState<Box | null>(null)
  // 指示圈此刻的位置（舞台报上来的，虚拟坐标；圈落定之后才有）
  const [targetRect, setTargetRect] = useState<Box | null>(null)
  // 外观跟着外面这一扇窗（深 / 浅 / 跟随系统）；只在挂载时取一次
  // 订阅语言变化（引导途中换语言时重新渲染、把新语言带进下一条命令）
  useTranslation()
  const locale = stageLocaleOf(currentLocale())
  const [src] = useState(() => stageSrc(useUiStore.getState().theme, locale))

  // 量的是舞台区（画框的父元素）：画框的上、左留白随它算，画框自己的尺寸 = 舞台区 − 留白
  const [inset, setInset] = useState({ l: FRAME, t: FRAME })
  useLayoutEffect(() => {
    const host = clip.current?.parentElement
    if (!host) return
    const measure = () => {
      const { width, height } = host.getBoundingClientRect()
      // 超大屏：画面再大也不把真界面放大（缩放上限 1），多出来的地方加大暖色留白，窗口仍向右、向下出血
      const l = frameInset(width, windowChrome())
      // 上、左留白相等，窗口向右、向下出血（各尺寸同一种）
      const t = l
      setInset((prev) => (prev.l === l && prev.t === t ? prev : { l, t }))
      const w = Math.round(width - l)
      const h = Math.round(height - t)
      setSize((prev) => (prev && prev.w === w && prev.h === h ? prev : { w, h }))
    }
    measure()
    // 没有 ResizeObserver 的环境（老内核、jsdom）：只量这一次
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure)
    ro.observe(host)
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      const d = messageFrom(ev, frame.current?.contentWindow)
      if (!d) return
      if (diag.current.firstAt == null) diag.current.firstAt = Date.now()
      if (d.type === STAGE_READY) setReady(true)
      else if (d.type === STAGE_SETTLED) {
        // 舞台收回落定（刚换了图源，钉住那一帧还没摆好）：此前报的不算数，等它重新报
        if (d.settled === false) {
          if (settled.current === d.moment) settled.current = null
        } else settled.current = d.moment
      }
      else if (d.type === STAGE_RECTS) {
        const q = quantizeBox(d.rects.dialog)
        setDialogRect((prev) => (q && prev && prev.x === q.x && prev.y === q.y && prev.w === q.w && prev.h === q.h ? prev : q))
        const t = d.rects.target ?? null
        setTargetRect((prev) => (t && prev && prev.x === t.x && prev.y === t.y && prev.w === t.w && prev.h === t.h ? prev : t))
      } else if (d.type === STAGE_PROGRESS) progressRef.current?.(d)
      else if (d.type === STAGE_COPIES) copiesRef.current?.(d.copies)
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [])

  const dialogCam = isDialogCamera(camera)
  const cam = size ? cameraFor(camera, size.w, size.h, dialogCam ? dialogRect : null) : null
  // 精修时画面左边落在画布的哪里（虚拟坐标）：舞台据此把画布上那张图摆进画面
  const refineLeft = size ? cameraFor('refine', size.w).x : null
  // 过渡时长：路程短的相应缩短；拖窗口（画框尺寸变了）时快速跟随，不重播进场
  const prev = useRef<{ cam: Cam; w: number; h: number } | null>(null)
  const moveMs = cam && size ? moveDuration(prev.current, cam, size) : 0
  useEffect(() => {
    if (cam && size) prev.current = { cam, w: size.w, h: size.h }
  })

  // 换组（真窗口的视口宽度变了，例如出图 → 精修）：先把旧画面很快淡出（120ms），这时才把新的一刻发进去、换视口，
  // 等新布局稳定（约 420ms）再淡入，不露出重排中的半成品。拖窗口引起的视口变化不走这一套（直接跟随）
  const [swap, setSwap] = useState<'none' | 'out' | 'hold'>('none')
  const shownVw = useRef<number | null>(null)
  const timers = useRef<number[]>([])
  // 舞台最近一次报「这一刻已放好」的那一刻（换视口时等它再淡入）
  const settled = useRef<Moment | null>(null)
  // 诊断（只写进 DOM 属性、不影响行为、不发遥测）：这次露出是舞台报了落定还是兜底到点；换组起点到露出多少毫秒；换组起点之后舞台第一次报到的时间（相对换组起点，不会是负数）
  const diag = useRef<{ start: number | null; by: 'settled' | 'cap' | null; revealMs: number | null; firstAt: number | null }>({ start: null, by: null, revealMs: null, firstAt: null })
  const markReveal = (by: 'settled' | 'cap') => {
    const d = diag.current
    if (d.start == null || d.by != null) return
    d.by = by
    d.revealMs = Date.now() - d.start
  }
  const resized = prev.current != null && size != null && (prev.current.w !== size.w || prev.current.h !== size.h)
  const groupChanged = cam != null && shownVw.current != null && cam.vw !== shownVw.current && !resized && ready && swap === 'none'
  useLayoutEffect(() => {
    if (!cam) return
    if (!groupChanged) {
      // 舞台还没报 ready 时不记「已显示的视口宽」：用户可能已经从出图站走到精修站，舞台才第一次就绪——
      // 那一刻按换组处理（遮到这一刻落定或 `SWAP_MAX_MS`），不把刚就绪、还没摆好的半成品当场露出
      if (swap === 'none' && (ready || shownVw.current == null)) shownVw.current = cam.vw
      return
    }
    // 上一次换组留下的计时（尤其是 `SWAP_MAX_MS` 的兜底露出）先清掉：出图站刚换进来就点「继续」时，上一次的兜底会在这一次的「等落定」
    // 里提前把舞台露出来（露出时还是「适应」那一档，随后取景落定再缩一下——普通动态下也看得见）
    timers.current.forEach((id) => window.clearTimeout(id))
    timers.current = []
    diag.current = { start: Date.now(), by: null, revealMs: null, firstAt: null }
    // 减少动态效果：不做淡出淡入的动画，但照样遮住——当场隐藏（画框底色），新的一刻放好（或 `SWAP_MAX_MS` 上限）当场露出。
    // 以前这里直接跳过遮挡，换站重排的每一帧都看得见（Lab 打包版 Windows：系统关了动画，精修站进站 177% → 142% 全程可见）
    if (prefersReducedMotion()) {
      shownVw.current = cam.vw
      setSwap('hold')
      timers.current.push(
        window.setTimeout(() => {
          markReveal('cap')
          setSwap((v) => (v === 'hold' ? 'none' : v))
        }, SWAP_MAX_MS),
      )
      return
    }
    setSwap('out')
    timers.current.push(
      window.setTimeout(() => {
        shownVw.current = cam.vw
        setSwap('hold')
      }, 130),
      // 新的一刻放好（舞台报「落定」）才淡入；最多等 `SWAP_MAX_MS`
      window.setTimeout(() => {
        markReveal('cap')
        setSwap((v) => (v === 'hold' ? 'none' : v))
      }, 130 + SWAP_MAX_MS),
    )
  }, [groupChanged, cam?.vw]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => timers.current.forEach((id) => window.clearTimeout(id)), [])
  useEffect(() => {
    if (swap !== 'hold') return
    // 这一刻舞台已经报过「放好了」、只是视口宽度要变（例如导出对话框量到真尺寸后镜头要收窄）：舞台不会再报一次，
    // 只等新宽度下重排（≥200ms）就淡入；以前一律等新的「放好了」，等不到就撑满 1.6 s，窄窗下导出那一站整块空白
    if (settled.current !== moment) settled.current = null
    const started = Date.now()
    const id = window.setInterval(() => {
      if (settled.current === moment && Date.now() - started >= 200) {
        markReveal('settled')
        setSwap('none')
      }
    }, 40)
    return () => window.clearInterval(id)
  }, [swap, moment])
  const frozen = swap === 'out'

  useEffect(() => {
    if (!ready || frozen) return
    // 每条命令都带外层此刻的语言：引导途中换了界面语言，舞台跟着换
    const cmd: StageCommand = { type: STAGE_COMMAND, moment, preview, story, focus, target, pressing, refineLeft, interactive, reset, live, warm, capsRev, realCaps, finale, locale }
    postToStage(frame.current?.contentWindow, cmd)
  }, [ready, frozen, moment, preview, story, focus, target, pressing, refineLeft, interactive, reset, live, warm, capsRev, realCaps, finale, locale])

  // 从对准对话框的镜头退回别的镜头（例如导出 → 助手往回走）：对话框正按它自己的动效收起，镜头先停在原处，
  // 等舞台报对话框已经不在了（最多等 450ms）再移过去；不然对话框会边收边被镜头甩到一边、露出被切掉的半个对话框
  const leaving = !dialogCam && dialogRect != null && !prefersReducedMotion()
  const [leaveExpired, setLeaveExpired] = useState(false)
  useEffect(() => {
    if (!leaving) {
      setLeaveExpired(false)
      return
    }
    const id = window.setTimeout(() => setLeaveExpired(true), 450)
    return () => window.clearTimeout(id)
  }, [leaving])
  const leaveHold = leaving && !leaveExpired

  // 淡出那一拍仍画旧的镜头与视口
  const lastCam = useRef<Cam | null>(null)
  const hold = frozen || leaveHold
  const view = hold && lastCam.current ? lastCam.current : cam
  if (!hold) lastCam.current = cam
  // 窗口高度：画面高 / 缩放再多一截顶栏高（同一组镜头共用这个高度：上移让出顶栏、对准对话框都不改窗口尺寸，不重排）
  const vh = size && view ? windowHeight(view, size.w, size.h) : 860
  const vw = view?.vw ?? BASE_W
  const fade = swap === 'none' ? undefined : 0
  // 减少动态效果：露出也是当场（没有 240ms 淡入）
  const durations = swap === 'out' ? '120ms, 0ms, 0ms, 0ms' : swap === 'hold' ? '0ms, 0ms, 0ms, 0ms' : `${prefersReducedMotion() ? 0 : 240}ms, ${moveMs}ms, 0ms, 0ms`

  return (
    <div
      ref={clip}
      data-story-frame=""
      data-hidden={hidden || undefined}
      aria-hidden={hidden || undefined}
      className={cn('absolute right-0 bottom-0 overflow-hidden rounded-tl-panel bg-bg transition-opacity duration-slow', hidden && 'pointer-events-none opacity-0')}
      style={{ top: inset.t, left: inset.l, boxShadow: 'var(--story-window-shadow)' }}
    >
      {cam && (
        <div
          data-story-window=""
          data-story-camera={camera}
          data-ready={ready ? '1' : '0'}
          data-reveal-by={diag.current.by ?? undefined}
          data-reveal-ms={diag.current.revealMs ?? undefined}
          data-stage-first-ms={diag.current.firstAt != null && diag.current.start != null ? diag.current.firstAt - diag.current.start : undefined}
          className="absolute top-0 left-0 origin-top-left"
          // 平移与缩放同一条曲线、同时起止；视口宽高的变化不做过渡（只在换组时变一次，和换场同一拍，不出现边滑边重排）
          style={{ width: vw, height: vh, transform: `translate(${-view!.x * view!.s}px, ${-view!.y * view!.s}px) scale(${view!.s})`, transitionDuration: durations, ...(fade === 0 ? { opacity: 0 } : {}) }}
        >
          <iframe
            ref={frame}
            src={src}
            title={interactive ? PRODUCT_NAME : ''}
            aria-hidden={!interactive}
            tabIndex={interactive ? 0 : -1}
            // 只看不点（用户只点左边）；只有精修那一站放开，让用户亲手在画布与右栏上操作
            inert={!interactive}
            className={cn('block size-full border-0', !interactive && 'pointer-events-none')}
          />
          {/* 圈着的那个真控件上盖一块透明按钮：和 iframe 同一层变换，镜头移动时跟着圈走。舞台换场（淡出 / 压住）、按下那一拍、这一站能直接操作时不出现 */}
          {onTarget && target && targetRect && !interactive && !pressing && !hidden && swap === 'none' && !hold && (
            <button
              type="button"
              data-story-target-hit=""
              aria-label={targetLabel}
              title={targetLabel}
              onClick={onTarget}
              className="absolute rounded-lg bg-transparent outline-none focus-visible:focus-ring"
              style={{ left: targetRect.x, top: targetRect.y, width: targetRect.w, height: targetRect.h }}
            />
          )}
        </div>
      )}
    </div>
  )
}
