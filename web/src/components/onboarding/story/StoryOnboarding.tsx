import './story.css'
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type Ref, type RefObject } from 'react'
import { flushSync } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { LayeredConnect, LayeredSubscriptionProbe, layeredRootRows, type LayerKind } from '@/components/settings/connectAi/LayeredConnect'
import { refreshCaps, useCapsWatch } from '@/components/settings/connectAi/useCapsWatch'
import { ArrowLeft, ArrowRight, Check, Copy } from '@/components/ui/icons'
import { ICON_SIZE, ICON_STROKE } from '@/components/ui/Icon'
import { useFormatMessage } from '@/i18n/react'
import { closeOnboardingStage, closeOnboardingStageOnUnload, readyConnections } from '@/lib/api'
import { PRODUCT_NAME } from '@/lib/brand'
import { dragRegionProps, windowChrome } from '@/lib/desktop'
import { prefersReducedMotion } from '@/lib/motion'
import { cn } from '@/lib/utils'
import { useAiStore } from '@/store/aiStore'
import { licenseVisible, useLicenseStore } from '@/store/licenseStore'
import { useTafFlagStore } from '@/store/tafFlagStore'
import { STAGE_CANDIDATES, STAGE_RECOMMENDED, STAGE_SCRIPT, STAGE_TABLE, STAGE_YLABELS } from '@/onboardingStage/candidates'
import type { StageLiveState, StageProgress } from '@/onboardingStage/protocol'
import { BrandMark } from '../../ui/BrandMark'
import { Button } from '../../ui/Button'
import { AssistantBubbles } from './AssistantBubbles'
import { StageFrame } from './StageFrame'
import { DataIcon, LegendIcon, RecapCheck, ScriptIcon, StoryGlyph } from './StoryIcons'
import { StoryPro } from './StoryPro'
import {
  initialSourceOf,
  clip,
  LATER_STEPS,
  livePhaseOf,
  lostOf,
  notePhaseOf,
  routeFor,
  screenOf,
  stageShapeOf,
  stationLeft,
  stationOf,
  stepAfter,
  stepBefore,
  LEFT_FITS,
  leftFitOf,
  templateFor,
  typedText,
  type PrimaryAction,
  type Source,
  type Station,
  type Step,
  type StoryState,
  type LeftFit,
  type LeftFitSample,
} from './storyModel'

/**
 * 故事线新手引导（ADR 0229）：左右分屏。左边只放「这一步要点什么」——一句话标题、几行可点的选项、一颗随状态变的主按钮；
 * 右边舞台里是一扇接近原大的**真工作台**（`StageFrame`：同源 iframe `/?stage=1` 里跑真组件，喂从真工作台抓下来的状态），
 * 像镜头一样对准这一步要用的那一块，其余落在画面外。左边每点一下，右边就换成真产品在那一步的样子、镜头平移过去；留在画面里但
 * 无关的区域轻轻压淡，要点的那一处在真实位置上有一圈安静的琥珀色指示。上方一条有名字的站名条说「走到哪了」，做过的站下面记一行结果。
 *
 * 两条路，第 3 站并入：数据路「数据 — 出图 — 精修 — 助手 — 导出」，脚本路「脚本 — 打开 — 精修 — 助手 — 导出」；导出之后是收尾。
 * 每一屏左栏放什么、右边取哪一刻由 `storyModel.ts` 的纯函数决定；这里只管状态、计时与画。
 *
 * 舞台的出口由隔离层接管（`onboardingStage/isolation.ts`）；精修、助手、导出三站对随包示例的临时副本跑真引擎（ADR 0229 §3a），
 * 引擎没就绪 / 出错 / 太慢一律静默退回离线快照版。离开引导（走完、跳过、页面卸载）时关掉副本。
 *
 * 助手站左栏（ADR 0229 §3b）：一句短标题、连接区（分层的真连接卡，`LayeredConnect`；连上后收成一行「已连接 …  更换」）、
 * 主按钮（没连「稍后」、连上「继续」）；右侧是连上之后能做的事（`AssistantBubbles`）。连接状态一律读真能力表。
 */

/** 按下一颗会在右边触发真动作的主按钮：指示先落在右边那颗真按钮上、按钮按下，停这么久再换成之后的那一刻 */
const PRESS_MS = 520
/** 精修（离线脚本路）：点了一种写法，先停在「已选中、右栏控件亮着」这么久，再换成改好之后的图（真产品里就是这两步） */
const SELECT_MS = 560
/**
 * 精修接真引擎：建副本到能操作最多等这么久；用户改完到重画回来最多等这么久。超了就静默退回离线版。
 * 按实测定（12-03，本机）：副本冷启动到可操作 p95 约 2.7 s，改完标题到「已补全单位」p95 约 0.41 s；取冷启动 p95 的两倍左右，
 * 重画给慢机器（Windows、冷缓存）留余量，都不超过 6 秒。副本在出图站就已提前备好（`warm`），通常进站即就绪
 */
const LIVE_OPEN_MS = 6000
const LIVE_RENDER_MS = 4000
/** 导出站第一拍（指到顶栏的「导出」按钮）停多久再打开对话框 */
const EXPORT_BUTTON_MS = 1300

/** 离线脚本路的两个图例位置（与舞台快照 S3 的两份写法同序） */
const LEGEND_OPTS = [
  { name: 'onboarding.story.legend.opt0', hint: 'onboarding.story.legend.opt0Hint', spot: 'lower-right' },
  { name: 'onboarding.story.legend.opt1', hint: 'onboarding.story.legend.opt1Hint', spot: 'lower-center' },
] as const

export interface StoryOnboardingProps {
  /** 走完：做真实的第一步（数据路选数据文件夹、脚本路导入脚本），由外层接手 */
  onFinish: (intent: Source) => void
  /** 跳过 / 离开引导，直接进入工作台 */
  onLeave: () => void
  /** 进引导前已开着的项目（老用户再看一次）：有它时收尾的主按钮是「回到〈项目名〉」 */
  returnTo?: { name: string } | null
  /** 「回到〈项目名〉」：外层回到原项目，不改写外层排版的本机索引 */
  onReturn?: () => void
  /**
   * 用户点了主按钮「继续」：离开了一站就交站名，同一站里换屏（脚本站「选来源」→「打开并运行」）交 null。外层据此记开始 / 遥测；
   * 精修站「跳过这一步」、返回不走这里
   */
  onStationDone?: (station: Station | null) => void
  /** 「从数据到图」开着没有：外层已取定就传进来；不传则在这里等产品自己的读法（`tafFlagStore`）落定后取一次 */
  dataFigure?: boolean
  /**
   * 只给开发预览页（布局检查脚本）用：把助手站左栏钉在 `LEFT_FITS` 的某一档、不再实测，用来独立核对「再高一档确实放不下」。
   * 产品入口不传
   */
  pinFit?: number | null
}

/** 等「从数据到图」开关落定（`tafFlagStore.settled`）最多这么久；问不回来按关 */
const DATA_FIGURE_SETTLE_MS = 5000

/**
 * 进引导那一刻的「从数据到图」开关，取一次就固定（引导过程中开关再变也不跳）。不能用落定之前的本机缓存值
 * （首次启动时那份缓存可能是旧的「关」）：没传进来就等 `tafFlagStore` 向后端问过一次；问不回来 / 超时按关。
 */
function useEntryDataFigure(given?: boolean): boolean | null {
  const settled = useTafFlagStore((st) => st.settled)
  const enabled = useTafFlagStore((st) => st.enabled)
  const [fixed, setFixed] = useState<boolean | null>(given ?? null)
  useEffect(() => {
    if (fixed !== null) return
    if (settled) {
      setFixed(enabled)
      return
    }
    void useTafFlagStore.getState().refresh()
    const id = window.setTimeout(() => setFixed((v) => v ?? false), DATA_FIGURE_SETTLE_MS)
    return () => window.clearTimeout(id)
  }, [fixed, settled, enabled])
  return fixed
}

export function StoryOnboarding(props: StoryOnboardingProps) {
  const dataFigure = useEntryDataFigure(props.dataFigure)
  // 开关落定之前只铺底色（通常不到一秒）：不先按某一种画、再跳成另一种
  if (dataFigure === null) return <div data-story-pending="" className="flex-1 bg-bg" />
  return <StoryFlow {...props} dataFigure={dataFigure} />
}

function StoryFlow({ onFinish, onLeave, returnTo = null, onReturn, onStationDone, dataFigure, pinFit = null }: StoryOnboardingProps & { dataFigure: boolean }) {
  const { t, i18n } = useTranslation('dialogs')
  const { t: ta } = useTranslation('ai')
  const fmt = useFormatMessage()
  const [step, setStep] = useState<Step>('start')
  const [source, setSource] = useState<Source | null>(() => initialSourceOf(dataFigure))
  const [preview, setPreview] = useState<string | null>(null)
  const [pressing, setPressing] = useState<Step | null>(null)
  // 离线脚本路：用户挑的图例位置与「正在选中」那一拍
  const [label, setLabel] = useState<number | null>(null)
  const [selecting, setSelecting] = useState(false)
  const [exported, setExported] = useState(false)
  const narrow = useNarrow()
  const chromeOverlay = windowChrome() === 'overlay'
  const [enteredStep, setEnteredStep] = useState<Step | null>(null)
  // 舞台报上来的进展、「重来」计数
  const [progress, setProgress] = useState<StageProgress | null>(null)
  const [reset, setReset] = useState(0)
  const firstText = useRef<Record<string, string>>({})
  const lastLive = useRef<StageLiveState>('off')
  const timer = useRef<number | null>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const stepBox = useRef<HTMLDivElement>(null)
  useEffect(() => heading.current?.focus({ preventScroll: true }), [step])
  useEffect(
    () => () => {
      if (timer.current) window.clearTimeout(timer.current)
    },
    [],
  )
  // 舞台此刻开着的示例副本（短 id：提前备好的与正接引擎的，舞台开好 / 关掉一份就重报一次，进展里也带着在用的那份）：
  // 离开引导、页面卸载、这一层卸载时只关它们（几个引导窗口 / 标签页各用各的副本；提前备好还没进精修站的也不漏，#2556 Codex P2）
  const stageCopies = useRef<Set<string>>(new Set())
  const closeStage = useCallback(() => {
    const copies = [...stageCopies.current]
    stageCopies.current = new Set()
    closeOnboardingStage(copies)
  }, [])
  const onCopies = useCallback((copies: string[]) => {
    stageCopies.current = new Set(copies)
  }, [])
  // 页面卸载（关窗口、刷新）时尽力关一次；这一层卸载（外层收起引导而没经过离开 / 收尾）也关
  useEffect(() => {
    const onHide = () => closeOnboardingStageOnUnload([...stageCopies.current])
    window.addEventListener('pagehide', onHide)
    return () => {
      window.removeEventListener('pagehide', onHide)
      closeStage()
    }
  }, [closeStage])

  const onProgress = useCallback((p: StageProgress) => {
    if (p.copy) stageCopies.current.add(p.copy)
    // 舞台不再接引擎（从接引擎的一站走到不接的一站）：上一条路在副本上留下的文字不再算数
    if (p.live === 'off' && lastLive.current !== 'off') firstText.current = {}
    lastLive.current = p.live
    setProgress(p)
  }, [])

  const script = source === 'script'
  const route = routeFor(source)
  const station = stationOf(step, source)
  const finished = step === 'finish'

  const title = (code: string) => ta(`dataFigureV2.candidate.${code}.title`)
  const recommended = STAGE_RECOMMENDED ?? 'line_band'
  const legendName = (i: number) => t(LEGEND_OPTS[i === 1 ? 1 : 0].name)

  const later = (fn: () => void, ms: number) => {
    if (prefersReducedMotion()) return fn()
    timer.current = window.setTimeout(() => {
      timer.current = null
      fn()
    }, ms)
  }
  const go = (to: Step) => {
    setStep(to)
  }
  const advance = () => go(stepAfter(step, source))
  // 离开一站才记这一站做完；同一站里换屏（脚本站 start → run）只交 null（开始的记账照做，不记完成）
  const next = () => {
    onStationDone?.(stationLeft(step, source))
    advance()
  }
  /** 精修站「跳过这一步」：不改图直接往后走（不清掉别的进度；回到精修站再做也照常）；不算做完这一站 */
  const skipRefine = () => {
    setRefineSkipped(true)
    advance()
  }
  const back = () => go(stepBefore(step, source))

  const pickSource = (s: Source) => {
    if (s === source) return
    setSource(s)
    // 换了路，后面几站的结果都作废
    setLabel(null)
    setRefineSkipped(false)
    setExported(false)
  }
  const leaveStart = () => {
    if (!script && !preview) setPreview(recommended) // 和真产品一样，推荐的那张先出现在主图位置
    next()
  }
  const pickFigure = (code: string) => {
    if (code === preview || pressing) return
    setPreview(code)
    // 换了画法，后面那张图就换了：之后几站重新来
    setLabel(null)
    setExported(false)
  }
  /** 主按钮触发右边真动作的那一下：先按下（指示落在真按钮上），再换到之后那一刻 */
  const press = (at: Step, then: () => void) => {
    if (pressing) return
    if (prefersReducedMotion()) return then()
    setPressing(at)
    later(() => {
      setPressing(null)
      then()
    }, PRESS_MS)
  }
  const pickLabel = (i: number) => {
    if (i === label || selecting) return
    setExported(false)
    // 第一次改：右边先「点中」（真选中、右栏出现对应控件），再落成改好的图；之后换写法直接换
    if (label == null && !prefersReducedMotion()) {
      setSelecting(true)
      later(() => {
        setSelecting(false)
        setLabel(i)
      }, SELECT_MS)
      return
    }
    setLabel(i)
  }

  // 数据路离线退路的进展：先选「T」→ 在图上点一下放下文字 → 在右栏「文字」框里输入。新放下的那段文字改过才算做完
  const texts = progress?.texts ?? []
  const typed = typedText(texts, firstText.current)
  const notePhase = notePhaseOf(typed, texts.length, progress?.tool)
  // 用户写下的那句说明：做完就记下（离开这一站之后舞台换了时刻，进展里就没有它了），带到后面的站名与回顾
  const [noteText, setNoteText] = useState<string | null>(null)
  useEffect(() => {
    if (step === 'refine' && !script) setNoteText(typed)
  }, [typed, step, script])

  // 精修接真引擎：舞台对随包示例的一份临时副本跑真引擎，用户亲手改，「做完」= 真检查不再报那一条。
  // 引擎没就绪 / 出错 / 太慢：静默退回离线版（数据路「加文字说明」、脚本路两个图例位置），左边文案跟着换，不报错
  const template = templateFor(preview, source)
  const [liveFallback, setLiveFallback] = useState(false)
  // 接引擎时已改完、之后才退回离线：保留进度（见 storyModel 的 liveKept）
  const [liveKept, setLiveKept] = useState(false)
  // 精修站点了「跳过这一步」：图保持没改的样子往后走。接引擎的副本已开好时，后面几站接着用这份没改过的副本（如实）；
  // 没接上引擎时后面几站放「没改」的那份快照（写法 skip）
  const [refineSkipped, setRefineSkipped] = useState(false)
  const liveOn = step === 'refine' && !liveFallback && template != null
  const [liveResult, setLiveResult] = useState<string | null>(null)
  const redo = () => {
    firstText.current = {}
    setProgress(null)
    setNoteText(null)
    setLiveResult(null)
    setReset((n) => n + 1)
  }
  // 精修在真引擎上做完的用户，助手、导出、收尾几屏继续用这份副本的真状态（用户写的标题 / 挪过的图例原样带下去）；
  // 跳过这一步、精修退回离线版、或后面任一站出错 / 超时的，后面几屏用快照（与用户写法最接近的那份），不连引擎
  const [liveSession, setLiveSession] = useState<typeof template>(null)
  const [laterFallback, setLaterFallback] = useState(false)
  // 精修做完往后走的那一拍，liveSession 要等下面的 effect 才写上：这一拍先按「精修已做完」同步推出来，
  // 不然中间有一帧舞台收到「不连引擎」，会关掉副本、再进来时重开一份新的（用户在精修里做的改动丢了）
  const sessionNow = liveSession ?? ((liveResult != null || refineSkipped) && !liveFallback ? template : null)
  const liveLater = LATER_STEPS.includes(step) && sessionNow != null && !laterFallback
  const liveTemplate = liveOn ? template : liveLater ? sessionNow : null
  const liveState = progress?.live ?? 'off'
  const render = progress?.render ?? null
  const ylabel = progress?.ylabel?.trim() || null
  const livePhase = livePhaseOf(progress, script)
  const lost = liveOn ? lostOf(progress, livePhase, narrow) : null
  useEffect(() => {
    if (liveOn && livePhase === 'done') setLiveResult(script ? 'legend' : ylabel)
    // 「重画中」是过渡态（换站回来时舞台重排、检查重排一轮也会短暂落在这里）：不据此清掉已做完的结果，
    // 不然这时点「继续」，后面几站会按「没做完」不连引擎，副本被关掉，再退回精修就是一份新的
    else if (liveOn && livePhase !== 'render') setLiveResult(null)
  }, [liveOn, livePhase, script, ylabel])
  // 离开精修站时定下后面几站连不连引擎：在真引擎上做完了才连
  useEffect(() => {
    if (step === 'refine') setLiveSession(null)
    else if (step === 'assistant' && (liveResult != null || refineSkipped) && !liveFallback && liveSession == null && !laterFallback) setLiveSession(template)
  }, [step]) // eslint-disable-line react-hooks/exhaustive-deps

  // 导出站在真引擎上的进展
  const exportedLive = progress?.exported ?? false
  // 导出站分两拍：先指到顶栏的「导出」按钮，再打开对话框；减少动态效果时直接是对话框
  // （在进这一站之前就备好「第一拍」，进站的第一帧就是指向按钮，不会先闪一下对话框）
  const [exportAt, setExportAt] = useState<'button' | 'dialog'>('button')
  useEffect(() => {
    if (step !== 'export') {
      setExportAt(exported || prefersReducedMotion() ? 'dialog' : 'button')
      return
    }
    if (exportAt !== 'button') return
    const id = window.setTimeout(() => setExportAt('dialog'), EXPORT_BUTTON_MS)
    return () => window.clearTimeout(id)
  }, [step, exported]) // eslint-disable-line react-hooks/exhaustive-deps
  const exportPhase: 'ready' | 'running' | 'done' = !exported ? 'ready' : !liveLater || exportedLive ? 'done' : 'running'
  // 后面几站的退路：副本出错、渲染出错、导出等太久（与精修同一个 15 秒），静默换成快照
  useEffect(() => {
    if (!liveLater) return
    if (render?.error || liveState === 'failed') {
      setLaterFallback(true)
      return
    }
    // 助手站时副本迟迟没就绪：稍后退回快照（后面几站不连引擎）
    if (step === 'assistant' && liveState !== 'ready') {
      const id = window.setTimeout(() => setLaterFallback(true), LIVE_OPEN_MS)
      return () => window.clearTimeout(id)
    }
    if (!(step === 'export' && exportPhase === 'running')) return
    const id = window.setTimeout(() => setLaterFallback(true), LIVE_RENDER_MS)
    return () => window.clearTimeout(id)
  }, [liveLater, render?.error, step, exportPhase, liveState])
  // 精修的退路：副本开不出来、渲染出错、等太久。退回时把这一刻的快照重新放回去（做了一半的改动、挂着的「渲染中」一并清掉）
  useEffect(() => {
    if (!liveOn) return
    const fallBack = () => {
      // 用户已经亲手改了（写了纵轴标题 / 挪了图例），只是重画没回来：按已做完算，右边换成与写法最接近的快照，不让人从头再做别的步骤
      const edited = script ? (progress?.legendMoved ?? false) : ylabel != null
      firstText.current = {}
      setProgress(null)
      setLiveResult(edited ? (script ? 'legend' : ylabel) : null)
      setLiveKept(edited)
      setLiveFallback(true)
      setReset((n) => n + 1)
    }
    if (liveState === 'failed' || render?.error) {
      fallBack()
      return
    }
    if (liveState !== 'ready') {
      const id = window.setTimeout(fallBack, LIVE_OPEN_MS)
      return () => window.clearTimeout(id)
    }
    if (livePhase === 'render') {
      const id = window.setTimeout(fallBack, LIVE_RENDER_MS)
      return () => window.clearTimeout(id)
    }
  }, [liveOn, liveState, render?.error, livePhase]) // eslint-disable-line react-hooks/exhaustive-deps -- 退回时读的进展与写法取那一刻的值

  // 用户此刻真的 AI 连接状态：进助手站时重读一次、在助手站期间轮询（在别处连好了也跟上）；舞台里的助手栏据此刷新
  const caps = useAiStore((st) => st.caps)
  const connected = readyConnections(caps)[0]?.label ?? null
  useEffect(() => {
    if (step === 'assistant') void refreshCaps()
  }, [step])
  useCapsWatch(step === 'assistant')
  const capsRev = connected ?? ''
  // 高级版那一行：与左轨 / 设置里高级版入口同一个判据（`licenseVisible`）；进助手站时还没读过许可状态就读一次（纯本机读取）
  const licenseStatus = useLicenseStore((st) => st.status)
  const proVisible = licenseVisible(licenseStatus)
  // 进引导时就读一次许可状态（纯本机读取）：到助手站时第一层的行数（3 或 4）已经定了，不在首帧之后跳一行
  useEffect(() => {
    if (useLicenseStore.getState().status === null) void useLicenseStore.getState().load()
  }, [])
  // 进引导时就取一次能力表（不强刷：后端有缓存就直接回）。首启停在主页时没有别处往 store 里放能力表（启动那次在工作台里），
  // 不预取的话要到助手站那次强刷回来才有——慢机器上第一层先只画「其他方式」一行、一两秒后再长出两行（Lab 打包版实测）
  useEffect(() => {
    if (useAiStore.getState().caps === null) void useAiStore.getState().loadCaps(false).catch(() => undefined)
  }, [])
  // 连接区此刻在哪一层（收起成「已连接」一行时算第一层）：第三层里表单的「连接」是唯一实心按钮，主按钮让位；高级版那一层不出外发说明
  const [connectLayer, setConnectLayer] = useState<LayerKind>('root')
  // 连接区「有订阅」那一行按钮换到第二行时槽多留的高度（见 ConnectArea）：变了也要重量
  const [connectWrap, setConnectWrap] = useState(0)
  // 连接区第一层实际几行（能力表到了之后按内容算；见 ConnectArea）：变了也要重量
  const [connectRows, setConnectRows] = useState(0)
  // 助手站左栏的排版档：挂上后实测（见 `LEFT_FITS`）。语言、行数、连接区的层、连接状态、窄窗一变就从最高一档重量
  const fit = useLeftFit(step === 'assistant', stepBox, `${i18n.language}|${proVisible}|${connectLayer}|${connected ?? ''}|${dataFigure}|${connectWrap}|${connectRows}`, pinFit)

  const state: StoryState = {
    step,
    source,
    dataFigure,
    narrow,
    pressing,
    preview,
    liveOn,
    liveKept,
    livePhase,
    lost,
    // 退回离线但保留了进度时，左栏回显用户写下的那句（进展已清掉）
    ylabel: liveKept ? liveResult : ylabel,
    notePhase,
    typed,
    label,
    selecting,
    exportAt,
    exported,
    exportPhase,
    liveLater,
    returnTo: returnTo?.name ?? null,
    connected: connected != null,
    connectForm: connectLayer === 'vendor',
  }
  const screen = screenOf(state)
  const stage = stageShapeOf(state)
  // 后面几站仍是按「画法 × 两种写法」预先抓的快照：用户亲手写的标题恰好是其中一种就用那一份，否则用写法 0
  const liveLabel = !script && liveResult != null && (liveResult === STAGE_YLABELS[1] || liveResult.includes('α')) ? 1 : 0
  // 精修站跳过了（没改图、也没挑写法）：后面几站放「没改」的那份快照（写法 skip）
  const skippedAsIs = refineSkipped && liveResult == null && noteText == null && (!script || label == null)
  const storyKey = script ? `script-${skippedAsIs ? 'skip' : (label ?? 0)}` : preview ? `${preview}-${skippedAsIs ? 'skip' : liveResult != null ? liveLabel : 0}` : null

  const leave = () => {
    closeStage()
    onLeave()
  }
  const primaryAction: Record<PrimaryAction, () => void> = {
    leaveStart,
    run: () => press('run', next),
    useFigure: () => press('figure', next),
    next,
    export: () => press('export', () => setExported(true)),
    finish: () => {
      closeStage()
      onFinish(script ? 'script' : 'data')
    },
    return: () => {
      closeStage()
      onReturn?.()
    },
  }

  const refineResult = script ? (liveResult != null ? t('onboarding.story.live.legendMoved') : label != null ? legendName(label) : null) : (liveResult ?? noteText)
  const results: Partial<Record<Station, string | null>> = script
    ? { script: STAGE_SCRIPT, open: null, refine: refineResult }
    : { data: STAGE_TABLE, figure: preview ? title(preview) : null, refine: refineResult }
  const recap = script
    ? [
        t('onboarding.story.finish.doneScript', { name: STAGE_SCRIPT }),
        liveResult != null ? t('onboarding.story.live.legendMoved') : label != null && t('onboarding.story.finish.doneLegend', { spot: legendName(label) }),
        connected && t('onboarding.story.finish.doneConnect', { name: connected }),
        exported && t('onboarding.story.finish.doneExport'),
      ]
    : [
        t('onboarding.story.finish.doneData', { name: STAGE_TABLE }),
        preview && t('onboarding.story.finish.doneFigure', { name: title(preview) }),
        liveResult ? t('onboarding.story.finish.doneYlabel', { text: clip(liveResult) }) : noteText && t('onboarding.story.note.doneNote', { text: clip(noteText) }),
        connected && t('onboarding.story.finish.doneConnect', { name: connected }),
        exported && t('onboarding.story.finish.doneExport'),
      ]

  const p = screen.primary
  return (
    <div data-story="" data-story-narrow={narrow ? '' : undefined} data-story-compact={fit.on && fit.fit.compact ? '' : undefined} className="flex min-h-0 flex-1 bg-bg">
      {/* 左：这一步要点什么 */}
      <section
        data-story-left=""
        // macOS 红绿灯（`overlay` 窗框，按钮 y≈15–29、x 16–76）：品牌标与站名线路在水平方向就在红绿灯下面。上内边距 24 时
        // 品牌标上缘落在 32，离红绿灯只有 3px，看着贴在一起（12-07 beta 上手反馈）；这种窗框下上内边距固定 40（矮窗也不收），
        // 品牌标落在 48，与红绿灯隔开约 19px
        style={chromeOverlay ? { paddingTop: 40 } : undefined}
        className="flex w-[43%] max-w-[620px] min-w-[380px] shrink-0 flex-col pt-6 pr-12 pb-7 pl-16 max-[1366px]:w-[36%] max-[1366px]:pr-8 max-[1366px]:pl-10 max-[1100px]:pr-6 max-[1100px]:pl-8 max-[959px]:w-full max-[959px]:max-w-none max-[959px]:min-w-0 [@media(max-height:720px)]:pt-4 [@media(max-height:720px)]:pb-5 [@media(max-height:600px)]:pb-3"
        {...dragRegionProps('self')}
      >
        <div className="flex min-h-9 flex-wrap items-start justify-between gap-x-6 gap-y-4 [@media(max-height:600px)]:gap-y-2">
          <div className="flex h-9 shrink-0 items-center gap-2">
            <BrandMark size={20} />
            <span className="text-xl font-medium tracking-[-0.01em] text-ink">{PRODUCT_NAME}</span>
          </div>
          {/* 窄于约 1200px：站名条自己换到品牌下面一行（flex-wrap），不和品牌挤 */}
          <Route stations={route} station={station} finished={finished} results={results} />
        </div>

        {/* 内容放不下（窄窗、矮窗）时从上往下排并可滚动，不向上溢出压到站名线路（safe center） */}
        <div
          key={step}
          ref={stepBox}
          // 助手站：间距收紧的几档把下方用来视觉居中的留白一并收小（它也计入放不放得下）
          className={cn(
            'story-step-in flex min-h-0 flex-1 flex-col overflow-y-auto pb-[10vh] [@media(max-height:720px)]:pb-1',
            fit.on && fit.fit.compact && 'pb-1',
            // 滚动档：底部留出渐隐那一段的高度，滚到底时最后一行完整露在渐隐之上
            fit.on && fit.scroll && 'pb-6',
          )}
          style={{ justifyContent: 'safe center' }}
          data-story-step={step}
          data-story-fit={fit.on ? fit.level : undefined}
          data-story-fit-scroll={fit.on && fit.scroll ? '' : undefined}
          data-entered={enteredStep === step || undefined}
          // 进场放完（最后一个子项的进场结束）：之后站内的增删不再触发进场，见 story.css
          onAnimationEnd={(e) => {
            if (e.animationName === 'story-step-in' && e.target === e.currentTarget.lastElementChild) setEnteredStep(step)
          }}
        >
          <StoryHeading hRef={heading} lead={fmt(screen.lead)} rest={screen.rest ? fmt(screen.rest) : ''} keepWords={screen.connect} />

          {/* 两个来源只有名称（12-03 晚减量：说明行去掉，用的是哪份示例在站名线路的结果行里） */}
          {screen.options === 'source' && (
            <ul className="mt-7 flex flex-col gap-2">
              <OptionRow
                selected={source === 'data'}
                onClick={() => pickSource('data')}
                icon={<DataIcon />}
                title={t('onboarding.story.data.optData')}
                data-story-option="data"
              />
              <OptionRow
                selected={source === 'script'}
                onClick={() => pickSource('script')}
                icon={<ScriptIcon />}
                title={t('onboarding.story.data.optScript')}
                data-story-option="script"
              />
            </ul>
          )}

          {screen.options === 'figure' && (
            // 只有「小缩略图 + 名称」的细线列表（12-03 晚减量：不要大卡片外框、不要说明句；完整说明在工作台里那张图下面）。
            // 行高约 56、行间一条细线（同连接区），选中 = 很轻的底 + 一个对勾；「推荐」只在名称后留两个字
            <ul data-story-figure-list="" className="mt-7 flex flex-col divide-y divide-border border-y border-border">
              {STAGE_CANDIDATES.map((c) => {
                const on = preview === c.title_code
                return (
                  <li key={c.id}>
                    <button
                      type="button"
                      aria-pressed={on}
                      onClick={() => pickFigure(c.title_code)}
                      data-story-option={c.title_code}
                      className={cn(
                        'flex h-14 w-full items-center gap-3.5 px-2 text-left outline-none transition-colors duration-base focus-visible:focus-ring [@media(max-height:600px)]:h-12',
                        on ? 'bg-surface/70' : 'hover:bg-surface/40',
                      )}
                    >
                      {/* 和右边舞台同一张后端真画的缩略图，放在纸上（真产品的备选小图两套主题都是纸底） */}
                      <span aria-hidden className="block h-[30px] w-[40px] shrink-0 overflow-hidden rounded-xs bg-paper inset-ring inset-ring-border">
                        <img src={c.thumb} alt="" draggable={false} className="h-full w-full object-contain" />
                      </span>
                      <span className="min-w-0 flex-1 truncate text-lg font-medium text-ink">
                        {title(c.title_code)}
                        {c.title_code === recommended && <span className="ml-2 text-sm font-normal text-ink-3">{ta('dataFigureV2.pick.recommended')}</span>}
                      </span>
                      <span
                        aria-hidden
                        className={cn(
                          'grid size-4 shrink-0 place-items-center rounded-full transition-[opacity,transform] duration-fast',
                          on ? 'scale-100 bg-ink text-surface opacity-100' : 'scale-75 opacity-0',
                        )}
                      >
                        <Check size={ICON_SIZE.xs} strokeWidth={ICON_STROKE.emphasis} />
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}

          {screen.options === 'legend' && (
            <ul className="mt-7 flex flex-col gap-2">
              {LEGEND_OPTS.map((o, i) => (
                <OptionRow
                  key={o.name}
                  selected={label === i}
                  onClick={() => pickLabel(i)}
                  icon={<LegendIcon spot={o.spot} />}
                  title={t(o.name)}
                  hint={t(o.hint)}
                  data-story-option={`legend-${i}`}
                />
              ))}
            </ul>
          )}

          {screen.options === 'recap' && (
            <ul data-story-recap="" className="mt-7 flex flex-col gap-2.5">
              {recap
                .filter((x): x is string => typeof x === 'string')
                .map((x, i) => (
                  <li key={x} className="flex items-center gap-2.5 text-lg text-ink-2">
                    <RecapCheck index={i} />
                    {x}
                  </li>
                ))}
            </ul>
          )}

          {/* 数据路：怎样算改对，直接给出可粘贴的写法（一行文字 + 复制，不是状态块，也不是第二颗主按钮） */}
          {screen.answer && <AnswerLine value={STAGE_YLABELS[0]} />}

          {/* 助手站：一句短标题下面直接是连接区（固定高度的槽，见 story.css）+ 主按钮。连上后连接区收成一行、槽的高度不变：
              标题、主按钮都不跟着动 */}
          <div data-story-below="" className="flex flex-col">
            {screen.connect && <ConnectArea connected={connected} pro={proVisible} compact={fit.fit.compact} onLayerChange={setConnectLayer} onWrapChange={setConnectWrap} onRowsChange={setConnectRows} />}

            <Actions
              onBack={screen.back ? back : undefined}
              tight={screen.connect}
              compact={fit.on && fit.fit.compact}
              // 「重来」「跳过这一步」：同一行末尾的文字按钮，不抢「继续」
              after={
                screen.links.length > 0 && (
                  <>
                    {screen.links.includes('redo') && (
                      <Button variant="ghost" size="md" data-story-redo="" onClick={redo} className={cn(STORY_BUTTON, 'px-3 text-(--story-back)')}>
                        {t('onboarding.story.note.redo')}
                      </Button>
                    )}
                    {screen.links.includes('skipStep') && (
                      <Button variant="ghost" size="md" data-story-skip-step="" onClick={skipRefine} className={cn(STORY_BUTTON, 'px-3 text-(--story-skip) hover:text-ink-2')}>
                        {t('onboarding.story.note.skipStep')}
                      </Button>
                    )}
                  </>
                )
              }
            >
              <Primary label={fmt(p.label)} disabled={p.disabled} pressed={p.pressed} quiet={p.quiet} onClick={primaryAction[p.action]} />
            </Actions>

          </div>
        </div>

        {/* 滚动档：内容区底部、固定底栏之上一小段与底色一致的渐隐，表明下面还有内容（不是被底栏切掉） */}
        {fit.on && fit.scroll && (
          <div aria-hidden data-story-fit-fade="" className="pointer-events-none relative -mt-6 h-6 shrink-0" style={{ background: 'linear-gradient(to top, var(--color-bg), transparent)' }} />
        )}

        {/* 最底一行：「跳过，直接进入工作台」 */}
        <div data-story-bottom="" className="mt-3 flex items-baseline justify-between gap-4">
          <button
            type="button"
            data-story-leave=""
            onClick={leave}
            className="rounded-sm text-base text-(--story-skip) outline-none hover:text-ink-2 focus-visible:focus-ring"
          >
            {t(finished ? 'onboarding.story.skipAllDone' : 'onboarding.story.skipAll')}
          </button>
        </div>
      </section>

      {/* 右：真工作台，镜头对准这一步要用的那一块（向右、向下出血） */}
      <section
        data-story-stage=""
        aria-hidden={narrow || undefined}
        inert={narrow || undefined}
        // 窗口窄于 960px（最小窗口被屏幕夹小的极端情况）：舞台挪出视口、只留左栏——舞台照常在后台跑（导出等站仍由它真点），
        // 用户只看左栏，主按钮与「跳过，直接进入工作台」始终够得着；精修一站在这个宽度下不要求动手，「继续」直接可按
        className="relative min-w-0 flex-1 overflow-hidden rounded-tl-[26px] max-[959px]:fixed max-[959px]:top-0 max-[959px]:left-[200vw] max-[959px]:h-[600px] max-[959px]:w-[800px] max-[959px]:flex-none"
        style={{ background: 'linear-gradient(152deg, var(--story-glow-a) 0%, var(--story-glow-a) 14%, var(--story-glow-b) 72%)' }}
      >
        {/* 助手站：右侧换成「连上之后能做的事」气泡矩阵；舞台照常挂着（导出等站还要用它），只是这一站淡出、不接点击 */}
        {step === 'assistant' && !narrow && <AssistantBubbles dataFigure={dataFigure} />}
        <StageFrame
          hidden={step === 'assistant'}
          moment={stage.moment}
          preview={step === 'start' ? null : preview}
          story={storyKey}
          focus={stage.focus}
          target={stage.target}
          pressing={pressing != null}
          camera={stage.camera}
          interactive={step === 'refine' && (liveOn || !script)}
          live={liveTemplate}
          // 出图站 / 脚本路「打开」站就把下一站要接引擎的副本备好（后台开副本、预热，不换画面），进精修站时已就绪
          warm={(step === 'figure' || step === 'run' || step === 'open') && !liveFallback ? template : null}
          capsRev={capsRev}
          realCaps={LATER_STEPS.includes(step)}
          finale={step === 'finish'}
          reset={reset}
          onProgress={onProgress}
          onCopies={onCopies}
          // 圈出来的真控件点得动：点它 = 点左边主按钮（精修站本来就能直接在右边动手，不接这一下；主按钮不可用时也不接）
          onTarget={step !== 'refine' && !p.disabled && !p.quiet ? primaryAction[p.action] : undefined}
          targetLabel={fmt(p.label)}
        />
      </section>
    </div>
  )
}

/* ---------------------------------- 站名条 ---------------------------------- */

const STATION_LABEL = {
  data: 'onboarding.story.station.data',
  script: 'onboarding.story.station.script',
  figure: 'onboarding.story.station.figure',
  open: 'onboarding.story.station.open',
  refine: 'onboarding.story.station.refine',
  assistant: 'onboarding.story.station.assistant',
  export: 'onboarding.story.station.export',
} as const satisfies Record<Station, string>

/**
 * 排版式的站名条：数据、出图、精修、助手、导出，站与站之间一道极短的细线（不用破折号）。
 * 做过的深灰带极小的勾，当前的墨色加重、下面一道短横，没到的浅灰。换站时那道短横从上一站滑到这一站（往前走），不只是变色。
 */
function Route({ stations, station, finished, results }: { stations: readonly Station[]; station: Station; finished: boolean; results: Partial<Record<Station, string | null>> }) {
  const { t } = useTranslation('dialogs')
  const host = useRef<HTMLOListElement>(null)
  const [bar, setBar] = useState<{ left: number; top: number; width: number } | null>(null)
  // 结果行整排出或整排不出：任一行在自己那段宽度里放不下（会被截成半个词）就整排都不出，不截字
  const [resultsFit, setResultsFit] = useState(true)
  // 站名条是和品牌并在一行、还是另起一行：按它最宽的样子（每个站名都带对勾、都粗一档，量一份看不见的影子）定，
  // 不按此刻这一站的样子定——窗口与语言不变时每一站排法都一样，切站时标题不跳（12-03 晚：英文 1280 下出图站一行、助手站两行）
  const ghost = useRef<HTMLOListElement>(null)
  const [ownLine, setOwnLine] = useState(false)
  useLayoutEffect(() => {
    const row = host.current?.parentElement
    const decide = () => {
      const brand = row?.firstElementChild as HTMLElement | null
      const g = ghost.current
      if (!row || !brand || !g || row.clientWidth === 0) return
      const gap = Number.parseFloat(getComputedStyle(row).columnGap) || 0
      setOwnLine(brand.offsetWidth + gap + g.scrollWidth > row.clientWidth)
    }
    decide()
    const ro = typeof ResizeObserver === 'undefined' || !row ? null : new ResizeObserver(decide)
    if (row) ro?.observe(row)
    document.fonts?.addEventListener?.('loadingdone', decide)
    return () => {
      ro?.disconnect()
      document.fonts?.removeEventListener?.('loadingdone', decide)
    }
  }, [stations])
  const cur = finished ? stations.length : stations.indexOf(station)
  const shown = (s: Station, i: number) => (i < cur ? (results[s] ?? null) : null)
  const key = stations.map((s, i) => shown(s, i) ?? '').join('|')
  useLayoutEffect(() => {
    const measure = () => {
      if (finished) return setBar(null)
      const el = host.current?.querySelector<HTMLElement>(`[data-story-station="${station}"] [data-story-station-name]`)
      const box = host.current?.getBoundingClientRect()
      const r = el?.getBoundingClientRect()
      // 左栏在大屏上整体放大（CSS zoom）：量到的是放大后的屏幕像素，短横和结果行用的是放大前的 CSS 像素，按比例换回去
      const z = host.current && box && host.current.offsetWidth > 0 ? box.width / host.current.offsetWidth : 1
      if (r && box) setBar({ left: (r.left - box.left) / z, top: (r.bottom - box.top) / z + 7, width: r.width / z })
      // 没有布局（宽度量出来是 0）时不限宽、不藏
      if (box && box.width > 0) {
        // 结果行可以一直伸到下一处也有结果的站名之前：没有结果的站（如「打开」）把下面那段宽度让出来
        const lefts = [...(host.current?.querySelectorAll<HTMLElement>('[data-story-station-name]') ?? [])].map((n) => n.getBoundingClientRect().left)
        // 结果行可以伸到下一处「有结果的站」或「当前站」（当前站下面有那道短横）之前，不和短横重叠
        const has = stations.map((s, i) => shown(s, i) != null || (!finished && s === station))
        // 每站结果行能用的宽度 = 到下一站站名起点（最后一站到整条的右端）的距离：站与站的间距随可用宽度分配，结果行不撑站名条
        const rooms = lefts.map((l, i) => {
          const j = has.findIndex((h, k) => k > i && h)
          return Math.floor(((j >= 0 ? lefts[j]! : box.right) - l) / z - (j >= 0 ? 10 : 0))
        })
        // 结果行按自身宽度排（不限宽），scrollWidth 是放大前的 CSS 像素，与 `rooms` 同一单位
        const widths = [...(host.current?.querySelectorAll<HTMLElement>('[data-story-station-result]') ?? [])].map((n) => [Number(n.dataset.i), n.scrollWidth] as const)
        setResultsFit(widths.every(([i, w]) => w <= (rooms[i] ?? 0)))
      }
    }
    measure()
    // 没有 ResizeObserver 的环境（老内核、jsdom）：只跟窗口尺寸
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    if (host.current) ro?.observe(host.current)
    window.addEventListener('resize', measure)
    return () => {
      ro?.disconnect()
      window.removeEventListener('resize', measure)
    }
  }, [station, key, finished, stations]) // eslint-disable-line react-hooks/exhaustive-deps -- `shown` 每次渲染新建，它读的结果已折进 `key`
  return (
    <>
    {/* 影子：每个站名都带对勾、都粗一档的样子，看不见、不占位，只用来量最宽时的天然宽度 */}
    <ol ref={ghost} aria-hidden data-story-route-ghost="" className="pointer-events-none invisible absolute top-0 left-0 flex h-0 max-w-0 overflow-hidden text-sm whitespace-nowrap">
      {stations.map((s, i) => (
        <li key={s} className="flex items-center font-medium">
          {i > 0 && <span className="mx-1.5 w-2" />}
          <Check size={ICON_SIZE.xs} strokeWidth={ICON_STROKE.emphasis} />
          {t(STATION_LABEL[s])}
        </li>
      ))}
    </ol>
    <ol
      ref={host}
      data-story-route={station}
      data-story-route-own-line={ownLine || undefined}
      aria-label={t('onboarding.story.routeLabel')}
      className={cn('relative mt-[9px] flex max-w-[36rem] min-w-[17.5rem] flex-[1_1_auto] items-start pb-7 text-sm whitespace-nowrap', ownLine && 'basis-full')}
    >
      {stations.map((s, i) => {
        const past = i < cur
        const now = i === cur
        const result = shown(s, i)
        return (
          <li key={s} className={cn('relative flex items-start', i > 0 && 'flex-1')} data-story-station={s} data-state={past ? 'done' : now ? 'current' : 'todo'} aria-current={now ? 'step' : undefined}>
            {i > 0 && <span aria-hidden className={cn('mx-1.5 mt-[9px] h-px min-w-2 flex-1 transition-colors duration-slow', i <= cur ? 'bg-ink-3' : 'bg-border-strong')} />}
            <span className="relative flex min-w-0 flex-col">
              <span data-story-station-name="" className={cn('flex items-center gap-0.5 transition-colors duration-slow', now ? 'font-medium text-ink' : past ? 'text-ink-2' : 'text-(--story-todo)')}>
                {past && <Check size={ICON_SIZE.xs} strokeWidth={ICON_STROKE.emphasis} aria-hidden className="text-ink-3" />}
                {t(STATION_LABEL[s])}
              </span>
              {/* 做过的站带一行它的结果（这一站留下了什么）；没到的站只有站名。结果行绝对定位、不占站名条的宽度，
                  能用到下一站站名之前的整段（`room`）。线路放不下（英文站名更长、窄左栏）时整排结果都不出（只隐去、仍在
                  文档里供量宽），不截成半个词：做完几站之后也不会换行、不跳位置 */}
              {result && (
                <span
                  data-story-station-result=""
                  data-i={i}
                  aria-hidden={!resultsFit || undefined}
                  className={cn('absolute top-full left-0 mt-0.5 w-max animate-fade-in text-xs leading-4 whitespace-nowrap text-ink-3', !resultsFit && 'invisible')}
                  title={result}
                >
                  {result}
                </span>
              )}
            </span>
          </li>
        )
      })}
      {bar && <span aria-hidden data-story-route-bar="" className="absolute h-[1.5px] rounded-full bg-ink" style={{ left: bar.left, top: bar.top, width: bar.width }} />}
    </ol>
    </>
  )
}

/* ---------------------------------- 左栏件 ---------------------------------- */

/** 一行可直接用的写法：小字标签 + 写法本身 + 「复制」（点了短暂变成「已复制」） */
function AnswerLine({ value }: { value: string }) {
  const { t } = useTranslation('dialogs')
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!copied) return
    const id = window.setTimeout(() => setCopied(false), 1600)
    return () => window.clearTimeout(id)
  }, [copied])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value)
    } catch {
      // 剪贴板接口不可用（权限 / 旧壳）：退回选中复制
      const el = document.createElement('textarea')
      el.value = value
      document.body.append(el)
      el.select()
      document.execCommand('copy')
      el.remove()
    }
    setCopied(true)
  }
  return (
    // 一整行竖直居中：「可直接使用」+ 一整块可点的胶囊（写法 + 复制）；胶囊用输入框同一套底与细边（bg-field / border），
    // 整块点了就复制，悬停加深一档；衬线写法与无衬线小字按行盒居中对齐
    <p data-story-answer="" className="mt-5 flex items-center gap-3 text-base">
      <span className="leading-none text-ink-3">{t('onboarding.story.live.answer')}</span>
      <button
        type="button"
        data-story-copy=""
        onClick={() => void copy()}
        className="inline-flex h-10 items-center gap-3 rounded-md border border-border/65 bg-field pr-3 pl-3.5 outline-none transition-colors duration-fast hover:border-border hover:bg-surface-hover focus-visible:focus-ring"
      >
        <span className="font-doc text-xl leading-none text-ink">{value}</span>
        <span className="h-4 w-px bg-border" aria-hidden />
        <span className="inline-flex items-center gap-1 text-sm leading-none text-ink-3">
          {copied ? <Check size={ICON_SIZE.xs} strokeWidth={ICON_STROKE.emphasis} aria-hidden className="animate-fade-in" /> : <Copy size={ICON_SIZE.sm} aria-hidden />}
          <span aria-live="polite">{t(copied ? 'onboarding.story.live.copied' : 'onboarding.story.live.copy')}</span>
        </span>
      </button>
    </p>
  )
}

function OptionRow({
  selected,
  onClick,
  icon,
  title,
  hint,
  ...rest
}: {
  selected: boolean
  onClick: () => void
  icon: ReactNode
  title: ReactNode
  /** 名称下面的一句说明（精修站的图例位置有；第 1 站两个来源没有） */
  hint?: string
  'data-story-option'?: string
}) {
  return (
    <li>
      <button
        type="button"
        aria-pressed={selected}
        onClick={onClick}
        {...rest}
        style={selected ? { boxShadow: 'var(--story-option-lift)' } : undefined}
        className={cn(
          'flex w-full items-center gap-3.5 rounded-lg pr-4 pl-3 text-left outline-none transition-[box-shadow,background-color] duration-base focus-visible:focus-ring',
          // 未选：贴着背景、极细边；选中：浮成一张干净的面，1px 深墨灰细边 + 很柔的投影
          'py-3 [@media(max-height:720px)]:py-2 [@media(max-height:600px)]:py-1.5',
          selected ? 'bg-surface inset-ring inset-ring-ink-2/60' : 'bg-transparent inset-ring inset-ring-border hover:bg-surface/55',
        )}
      >
        {/* 图标位 72 × 54（第 1 站图标与出图站缩略图同一个位）：卡片上下内边距不变，高度随它加到能舒服容纳 */}
        <span aria-hidden className="flex w-[72px] shrink-0 items-center justify-center">
          {icon}
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-[3px]">
          <span className="text-lg leading-[1.35] font-medium text-ink">{title}</span>
          {hint != null && (
            <span title={hint} className="text-sm leading-[1.5] text-ink-3 [@media(max-height:720px)]:line-clamp-1">
              {hint}
            </span>
          )}
        </span>
        <span
          aria-hidden
          className={cn(
            'grid size-4 shrink-0 place-items-center rounded-full transition-[opacity,transform] duration-fast',
            selected ? 'scale-100 bg-ink text-surface opacity-100' : 'scale-75 opacity-0',
          )}
        >
          <Check size={ICON_SIZE.xs} strokeWidth={ICON_STROKE.emphasis} />
        </span>
      </button>
    </li>
  )
}

/** 助手站连接区等能力表的上限（毫秒）：过了还没到就退回只有「其他方式」一行（见 `ConnectArea`） */
export const CAPS_WAIT_MS = 4000

/**
 * 助手站的连接区：分层的真连接卡（`LayeredConnect`），每行前面是引导那一套线性图标；高级版那一行只在许可可用时给出。
 * 已连接时整块收成一行「✓ 已连接 〈名称〉  更换」，点「更换」展开分层连接（顶部「← 已连接 …」可取消）；连上后又收回那一行。
 * 这一块是固定高度的槽（行数 = 第一层实际的行数，`data-rows`）：收起、展开、第二、三层都在槽里，主按钮不跳位；第二、三层在槽里滚动。
 * 当前在哪一层经 `onLayerChange` 报给外面（收起时算第一层）。
 *
 * 能力表还没到（`caps` 为 null；引导一打开就预取了，一般到这一站早已到了）：第一层**一行都不画**（「其他方式」也不画），只留
 * 按常见行数（3，有高级版 4）算的槽高与第一道细线；到了之后各行一次放进去、整块短淡入。之后的强刷回来行集合没变就什么都不动
 * （行数按内容算，同一份内容 React 不改 DOM）。等了 `CAPS_WAIT_MS` 还没到（请求失败 / 超时）：退回只有「其他方式」（+ 高级版）
 * 一行，槽高跟着收到实际行数——只剩一行是合法终态，不留几行的空白。
 */
function ConnectArea({
  connected,
  pro,
  compact,
  onLayerChange,
  onWrapChange,
  onRowsChange,
}: {
  connected: string | null
  pro: boolean
  compact: boolean
  onLayerChange: (kind: LayerKind) => void
  onWrapChange: (px: number) => void
  onRowsChange: (rows: number) => void
}) {
  const { t } = useTranslation('dialogs')
  const [changing, setChanging] = useState(false)
  const collapsed = connected != null && !changing
  const caps = useAiStore((s) => s.caps)
  const [waitedOut, setWaitedOut] = useState(false)
  const capsMissing = caps === null
  useEffect(() => {
    if (!capsMissing) return
    const id = window.setTimeout(() => setWaitedOut(true), CAPS_WAIT_MS)
    return () => window.clearTimeout(id)
  }, [capsMissing])
  const ready = !capsMissing || waitedOut
  // 挂上时还没到、之后才到的那一次：整块短淡入（挂上时已经到了的，随这一站的进场一起出现，不另淡入）
  const [revealed] = useState(() => !ready)
  const rows = ready ? layeredRootRows(caps, pro) : pro ? 4 : 3
  useLayoutEffect(() => onRowsChange(rows), [rows, onRowsChange])
  useEffect(() => {
    if (collapsed) onLayerChange('root')
  }, [collapsed, onLayerChange])
  // 「有订阅」那一行左栏窄时放不下「短句 + 按钮」，按钮换到第二行：槽要多留这一截，第一层的几行才不被截。
  // 第一层看得到那一行时量它；收起成「已连接」一行时量那一行的不可见副本（`LayeredSubscriptionProbe`）——进引导时已经连着 AI、
  // 从没见过第一层的人点「更换」，槽也不会这时才长高、主按钮不跳；第二、三层时沿用上次的值
  const slot = useRef<HTMLDivElement>(null)
  const [wrap, setWrap] = useState(0)
  const measureWrap = useCallback(() => {
    const el = slot.current
    const scope = el?.querySelector<HTMLElement>('[data-connect-layered="root"]') ?? el?.querySelector<HTMLElement>('[data-connect-layered-probe]')
    const label = scope?.querySelector<HTMLElement>('[data-connect-starter-label]')
    const action = scope?.querySelector<HTMLElement>('[data-connect-starter-action]')
    if (!label || !action) return
    // 换行 = 按钮的上沿落到短句下面（offsetTop 同一个定位上下文，不受进场位移影响）。多出的高度 = 两行（短句 + 4px 行距 + 按钮）
    // 减去不换行时那一行的高度（短句、按钮、最小行高 36px 三者取大）
    const wrapped = action.offsetTop >= label.offsetTop + label.offsetHeight - 1
    // 不换行时那一行的高度：这一行自己的最小行高（随排版档变）、短句、按钮三者取大
    const row = Number.parseFloat(getComputedStyle(label.closest('li') ?? label).minHeight) || 36
    const next = wrapped ? Math.max(0, label.offsetHeight + 4 + action.offsetHeight - Math.max(row, label.offsetHeight, action.offsetHeight)) : 0
    setWrap((v) => (v === next ? v : next))
  }, [])
  // 每次渲染后（换层、换语言）在绘制前量；宽度变了（窗口缩放）由 ResizeObserver 报
  useLayoutEffect(measureWrap)
  useEffect(() => {
    const el = slot.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let width = el.clientWidth
    const ro = new ResizeObserver(() => {
      if (el.clientWidth === width) return
      width = el.clientWidth
      flushSync(measureWrap)
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [measureWrap])
  useLayoutEffect(() => onWrapChange(wrap), [wrap, onWrapChange])
  return (
    <div
      ref={slot}
      data-story-connect=""
      data-collapsed={collapsed || undefined}
      data-rows={rows}
      data-caps={ready ? undefined : 'pending'}
      data-wrap={wrap || undefined}
      className={cn('relative flex min-h-0 flex-col', compact ? 'mt-4' : 'mt-7')}
      style={{ '--story-connect-rows': rows, ...(wrap ? { '--story-connect-wrap': `${wrap}px` } : {}) } as CSSProperties}
    >
      {collapsed && <LayeredSubscriptionProbe icon={<StoryGlyph kind="subscription" />} />}
      {collapsed ? (
        <p data-story-connected="" className="flex min-h-11 animate-fade-in items-center gap-2.5 border-t border-(--connect-layer-rule) text-lg text-ink-2">
          <RecapCheck index={0} />
          <span className="min-w-0 flex-1 truncate">{t('onboarding.story.connect.connectedLine', { name: connected })}</span>
          <button
            type="button"
            data-story-connect-change=""
            onClick={() => setChanging(true)}
            className="shrink-0 rounded-sm text-base text-(--story-meta) outline-none hover:text-ink focus-visible:focus-ring"
          >
            {t('onboarding.story.connect.change')}
          </button>
        </p>
      ) : !ready ? (
        // 能力表还没到：不画任何一行，只留第一道细线（槽高照常）
        <div aria-hidden data-story-connect-pending="" className="border-t border-(--connect-layer-rule)" />
      ) : (
        <div data-story-connect-rows="" className={cn('flex min-h-0 flex-1 flex-col', revealed && 'animate-fade-in')}>
          <LayeredConnect
            onConnected={() => setChanging(false)}
            onLayerChange={onLayerChange}
            icons={{
              subscription: <StoryGlyph kind="subscription" />,
              key: <StoryGlyph kind="key" />,
              other: <StoryGlyph kind="other" />,
              extra: <StoryGlyph kind="pro" />,
            }}
            rootBack={connected != null ? { label: t('onboarding.story.connect.connectedLine', { name: connected }), onBack: () => setChanging(false) } : undefined}
            extra={
              pro
                ? {
                    label: t('onboarding.story.connect.pro', { product: PRODUCT_NAME }),
                    title: t('onboarding.story.connect.proTitle', { product: PRODUCT_NAME }),
                    render: () => <StoryPro />,
                  }
                : null
            }
          />
        </div>
      )}
    </div>
  )
}

/** 量这一档挂上之后的左栏内容区（`LeftFitSample`）：高度用 `offset*`（不受进场位移与大屏 zoom 影响） */
function sampleOf(el: HTMLElement): LeftFitSample {
  // 量的这一刻关掉这一块的过渡（story.css 的 `[data-story-measuring]`）：换档改了间距 / 行高，若有过渡在跑（例如「减少动态效果」
  // 下全局的极短过渡），同步读到的还是过渡起点（上一档的值）；关掉过渡 = 当场落到这一档的终值。量完撤掉，值不再变、不会再起过渡
  el.setAttribute('data-story-measuring', '')
  try {
    return measureFit(el)
  } finally {
    el.removeAttribute('data-story-measuring')
  }
}
function measureFit(el: HTMLElement): LeftFitSample {
  const px = (v: string) => Number.parseFloat(v) || 0
  const cs = getComputedStyle(el)
  const blocks = [...el.children].map((c) => {
    const st = getComputedStyle(c)
    return (c as HTMLElement).offsetHeight + px(st.marginTop) + px(st.marginBottom)
  })
  return { padding: px(cs.paddingTop) + px(cs.paddingBottom), blocks, room: el.clientHeight, clipped: false }
}

/**
 * 助手站左栏的排版档（`LEFT_FITS`）：挂上之后实测、取放得下的最高一档。每次重量都从最高一档起，挂一档量一次、放不下就挂下一档——
 * 全在 `useLayoutEffect` 里同步走完（浏览器绘制之前），用户只看到最后那一档，不看到跳档；换站时这一屏本身也正从透明淡入
 * （`story-step-in`）。重量的时机：进助手站、`inputs` 变了（语言、行数、连接区的层……）、内容区尺寸变了（窗口缩放，
 * `ResizeObserver` 里 `flushSync`，不先画一帧旧档）、字体加载完。只看这些「输入」，不看各块自己的尺寸（否则来回跳）。
 * 没有布局的环境（jsdom）各块量出来都是 0，停在最高一档。
 */
function useLeftFit(active: boolean, box: RefObject<HTMLDivElement | null>, inputs: string, pin: number | null): { on: boolean; fit: LeftFit; level: number; scroll: boolean } {
  type FitState = { samples: (LeftFitSample | undefined)[]; level: number; scroll: boolean; pending: boolean }
  const fresh = (): FitState => ({ samples: [], level: 0, scroll: false, pending: true })
  const [st, setSt] = useState<FitState>(fresh)
  const restart = useCallback(() => setSt(fresh()), [])
  useLayoutEffect(() => {
    if (active) restart()
  }, [active, inputs, restart])
  // 挂一档量一次：放得下就停，放不下挂下一档（setState 在 layout effect 里 = 同步重渲染，绘制前走完）
  useLayoutEffect(() => {
    if (!active || pin != null || !st.pending || !box.current) return
    const samples = [...st.samples]
    samples[st.level] = sampleOf(box.current)
    setSt({ samples, ...leftFitOf(samples) })
  }, [active, pin, st, box])
  useEffect(() => {
    const el = box.current
    if (!active || !el) return
    let size = `${el.clientWidth}x${el.clientHeight}`
    const ro =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => {
            const now = `${el.clientWidth}x${el.clientHeight}`
            if (now === size) return
            size = now
            flushSync(restart)
          })
    ro?.observe(el)
    const fonts = typeof document !== 'undefined' ? document.fonts : undefined
    const onFonts = () => flushSync(restart)
    fonts?.addEventListener?.('loadingdone', onFonts)
    return () => {
      ro?.disconnect()
      fonts?.removeEventListener?.('loadingdone', onFonts)
    }
  }, [active, box, restart])
  const level = pin != null ? Math.max(0, Math.min(LEFT_FITS.length - 1, pin)) : st.level
  return { on: active, fit: LEFT_FITS[active ? level : 0]!, level, scroll: pin == null && st.scroll }
}

/** 窗口窄于 960px：只留左栏（见舞台那段的注释）。没有 `matchMedia` 的环境（老内核、jsdom）按宽窗处理 */
const NARROW_MQ = '(max-width: 959px)'
const narrowQuery = (): MediaQueryList | null => (typeof window !== 'undefined' && typeof window.matchMedia === 'function' ? window.matchMedia(NARROW_MQ) : null)
function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(() => narrowQuery()?.matches ?? false)
  useEffect(() => {
    const mq = narrowQuery()
    if (!mq) return
    const on = () => setNarrow(mq.matches)
    on()
    mq.addEventListener?.('change', on)
    return () => mq.removeEventListener?.('change', on)
  }, [])
  return narrow
}

/**
 * 每站的标题：前半句不动，后半句（这一站里的提示）换了才淡入。
 * 必须是模块级组件：以前写在 StoryOnboarding 里面（每次渲染都是新的组件类型），舞台每报一次进展外层就重渲染，
 * 标题整块卸载重挂、后半句的淡入每次都重播——这是左栏「偶尔闪」的主因
 */
const HEADING_CLS = 'type-story text-balance outline-none'
/**
 * `keepWords`（助手站）：只在标点与空格处折行（不把「交给」这样的词拆到两行），后半句固定另起一行（中英同样；字号字重不变）
 */
function StoryHeading({ lead, rest, hRef, keepWords = false }: { lead: string; rest: string; hRef: Ref<HTMLHeadingElement>; keepWords?: boolean }) {
  return (
    // 助手站不做 text-balance：与 break-keep 一起会把前半句拆成「接入自己的 AI / 后，…」这样的两截，按原样从左往右排满
    <h1 ref={hRef} tabIndex={-1} className={cn(HEADING_CLS, keepWords && 'break-keep text-wrap')}>
      {lead}{' '}
      {rest && (
        <span key={rest} data-story-heading-rest="" className={cn('text-ink-3 animate-fade-in', keepWords && 'block')}>
          {rest}
        </span>
      )}
    </h1>
  )
}

/**
 * 主按钮：产品的 Button（按下、禁用都是它自己的样子）；舞台里那颗真按钮被按下时（`pressed`）同步显示按下态。
 * 各站同一个尺寸：高 40px、字 14px（右侧有分量的舞台 / 气泡墙旁边，产品里 28px 的紧凑钮显得又小又轻）。
 * `quiet`（助手站还没连 AI 时的「稍后」）：带细边的次级按钮，不是实心
 */
const STORY_BUTTON = 'h-10 rounded-lg px-[18px] text-lg'
function Primary({ disabled, onClick, label, title, pressed = false, quiet = false }: { disabled?: boolean; onClick: () => void; label: string; title?: string; pressed?: boolean; quiet?: boolean }) {
  return (
    <Button
      variant={quiet ? 'ghost' : 'primary'}
      size="md"
      data-story-next=""
      disabled={disabled}
      title={title}
      onClick={onClick}
      active={pressed}
      // 可用 / 不可用之间颜色过渡（做完这一步时主按钮缓缓亮起，不是一下跳亮）；按下与禁用都用 Button 自己的样子
      className={cn(
        STORY_BUTTON,
        'gap-1.5 transition-[background-color,color,box-shadow] duration-slow',
        quiet && 'bg-surface inset-ring inset-ring-border-strong hover:bg-surface hover:inset-ring-border-control',
      )}
    >
      {label}
      <ArrowRight size={ICON_SIZE.sm} />
    </Button>
  )
}

function Actions({ children, onBack, after, tight = false, compact = false }: { children: ReactNode; onBack?: () => void; after?: ReactNode; tight?: boolean; compact?: boolean }) {
  const { t } = useTranslation('dialogs')
  return (
    <div className={cn('flex items-center gap-2', tight ? (compact ? 'mt-3.5' : 'mt-5') : 'mt-8')}>
      {children}
      {onBack && (
        <Button variant="ghost" size="md" className={cn(STORY_BUTTON, 'gap-1.5 px-3.5 text-(--story-back)')} data-story-back="" onClick={onBack}>
          <ArrowLeft size={ICON_SIZE.sm} />
          {t('onboarding.story.back')}
        </Button>
      )}
      {after}
    </div>
  )
}
