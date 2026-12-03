import './story.css'
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type Ref, type RefObject } from 'react'
import { flushSync } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { ConnectOutbound, LayeredConnect, LayeredSubscriptionProbe, type LayerKind } from '@/components/settings/connectAi/LayeredConnect'
import { refreshCaps, useCapsWatch } from '@/components/settings/connectAi/useCapsWatch'
import { ArrowLeft, ArrowRight, Check, Copy } from '@/components/ui/icons'
import { ICON_SIZE, ICON_STROKE } from '@/components/ui/Icon'
import { useFormatMessage } from '@/i18n/react'
import { closeOnboardingStage, closeOnboardingStageOnUnload, readyConnections } from '@/lib/api'
import { PRODUCT_NAME } from '@/lib/brand'
import { dragRegionProps } from '@/lib/desktop'
import { prefersReducedMotion } from '@/lib/motion'
import { DEMO_FIGURE } from '@/lib/onboarding/demoFigure'
import { cn } from '@/lib/utils'
import { useAiStore } from '@/store/aiStore'
import { licenseVisible, useLicenseStore } from '@/store/licenseStore'
import { useTafFlagStore } from '@/store/tafFlagStore'
import { STAGE_CANDIDATES, STAGE_RECOMMENDED, STAGE_TABLE, STAGE_YLABELS } from '@/onboardingStage/candidates'
import { DEFAULT_EXAMPLE, type StageLiveState, type StageProgress } from '@/onboardingStage/protocol'
import { BrandMark } from '../../ui/BrandMark'
import { Button } from '../../ui/Button'
import { StageFrame } from './StageFrame'
import { DataIcon, LegendIcon, RecapCheck, ScriptIcon, StoryGlyph } from './StoryIcons'
import { StoryPro } from './StoryPro'
import {
  assistantTasksOf,
  initialSourceOf,
  clip,
  LATER_STEPS,
  livePhaseOf,
  lostOf,
  notePhaseOf,
  routeFor,
  screenOf,
  stageShapeOf,
  stationOf,
  stepAfter,
  stepBefore,
  LEFT_FITS,
  leftFitOf,
  taskLayoutOf,
  templateFor,
  typedText,
  type PrimaryAction,
  type Source,
  type Station,
  type Step,
  type StoryState,
  type AssistantTaskId,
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
 * 助手站左栏（ADR 0229 §3b）：标题、「四件事」（助手能接手的几类工作，第四格对应右侧正在播的示例）、连接区（分层的真连接卡，
 * `LayeredConnect`；连上后收成一行「已连接 …  更换」）、主按钮（没连「稍后」、连上「继续」）。连接状态一律读真能力表。
 */

/** 按下一颗会在右边触发真动作的主按钮：指示先落在右边那颗真按钮上、按钮按下，停这么久再换成之后的那一刻 */
const PRESS_MS = 520
/** 精修（离线脚本路）：点了一种写法，先停在「已选中、右栏控件亮着」这么久，再换成改好之后的图（真产品里就是这两步） */
const SELECT_MS = 560
/** 精修接真引擎：建副本到能操作最多等这么久；用户改完到重画回来最多等这么久。超了就静默退回离线版 */
const LIVE_OPEN_MS = 8000
const LIVE_RENDER_MS = 15000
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

function StoryFlow({ onFinish, onLeave, returnTo = null, onReturn, dataFigure, pinFit = null }: StoryOnboardingProps & { dataFigure: boolean }) {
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
  const [applied, setApplied] = useState(false)
  const [exported, setExported] = useState(false)
  const narrow = useNarrow()
  const [enteredStep, setEnteredStep] = useState<Step | null>(null)
  // 舞台报上来的进展、「重来」计数
  const [progress, setProgress] = useState<StageProgress | null>(null)
  const [reset, setReset] = useState(0)
  // 助手站示例演示的号：舞台按「号变了才重播」处理，所以每次要重播都换一个新号，只增不减（进助手站、重播、重来、换路）
  const [demo, setDemo] = useState(0)
  const bumpDemo = () => setDemo((n) => n + 1)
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
  // 页面卸载（关窗口、刷新）时尽力关一次副本
  useEffect(() => {
    const onHide = () => closeOnboardingStageOnUnload()
    window.addEventListener('pagehide', onHide)
    return () => window.removeEventListener('pagehide', onHide)
  }, [])

  const onProgress = useCallback((p: StageProgress) => {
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
  // 每种画法那句「为什么」是产品真实输出的原话，不改写
  const why = (code: string, error?: string | null) =>
    ta(`dataFigureV2.candidate.${code}.why`, { error: ta(`dataFigureV2.errorName.${error === 'sem' || error === 'ci95' ? error : 'sd'}`), column: '' })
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
    if (to === 'assistant') bumpDemo()
    setStep(to)
  }
  const next = () => go(stepAfter(step, source))
  const back = () => go(stepBefore(step, source))

  const pickSource = (s: Source) => {
    if (s === source) return
    setSource(s)
    // 换了路，后面几站的结果都作废
    setLabel(null)
    setApplied(false)
    setExported(false)
    bumpDemo()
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
    setApplied(false)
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
    setApplied(false)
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
  const liveOn = step === 'refine' && !liveFallback && template != null
  const [liveResult, setLiveResult] = useState<string | null>(null)
  const redo = () => {
    firstText.current = {}
    setProgress(null)
    setNoteText(null)
    setLiveResult(null)
    setReset((n) => n + 1)
    bumpDemo()
  }
  // 精修在真引擎上做完的用户，助手、导出、收尾几屏继续用这份副本的真状态（用户写的标题 / 挪过的图例原样带下去）；
  // 跳过这一步、精修退回离线版、或后面任一站出错 / 超时的，后面几屏用快照（与用户写法最接近的那份），不连引擎
  const [liveSession, setLiveSession] = useState<typeof template>(null)
  const [laterFallback, setLaterFallback] = useState(false)
  // 精修做完往后走的那一拍，liveSession 要等下面的 effect 才写上：这一拍先按「精修已做完」同步推出来，
  // 不然中间有一帧舞台收到「不连引擎」，会关掉副本、再进来时重开一份新的（用户在精修里做的改动丢了）
  const sessionNow = liveSession ?? (liveResult != null && !liveFallback ? template : null)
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
    else if (step === 'assistant' && liveResult != null && !liveFallback && liveSession == null && !laterFallback) setLiveSession(template)
  }, [step]) // eslint-disable-line react-hooks/exhaustive-deps

  // 后面几站在真引擎上的进展
  const suggest = progress?.suggest ?? 'idle'
  const demoPhase = progress?.demo ?? 'idle'
  useEffect(() => {
    if (step === 'assistant' && demoPhase === 'done') setApplied(true)
  }, [step, demoPhase])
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
  // 后面几站的退路：示例方案出不来、演示里重画 / 导出等太久（与精修同一个 15 秒），静默换成快照
  useEffect(() => {
    if (!liveLater) return
    if (suggest === 'failed' || render?.error || liveState === 'failed') {
      setLaterFallback(true)
      return
    }
    // 助手站副本迟迟没开好：舞台那边 4 s 后已按快照版播示例，这边稍后也退回快照（后面几站不连引擎）
    if (step === 'assistant' && liveState !== 'ready') {
      const id = window.setTimeout(() => setLaterFallback(true), LIVE_OPEN_MS)
      return () => window.clearTimeout(id)
    }
    const waiting = (step === 'assistant' && demoPhase !== 'done' && demoPhase !== 'idle') || (step === 'export' && exportPhase === 'running')
    if (!waiting) return
    const id = window.setTimeout(() => setLaterFallback(true), LIVE_RENDER_MS)
    return () => window.clearTimeout(id)
  }, [liveLater, suggest, render?.error, step, demoPhase, exportPhase, liveState])
  // 精修的退路：副本开不出来、渲染出错、等太久。退回时把这一刻的快照重新放回去（做了一半的改动、挂着的「渲染中」一并清掉）
  useEffect(() => {
    if (!liveOn) return
    const fallBack = () => {
      firstText.current = {}
      setProgress(null)
      setLiveResult(null)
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
  }, [liveOn, liveState, render?.error, livePhase])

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
  // 进引导时就读一次许可状态（纯本机读取）：到助手站时第一层的行数（3 或 4）与四件事的档位已经定了，不在首帧之后跳一行
  useEffect(() => {
    if (useLicenseStore.getState().status === null) void useLicenseStore.getState().load()
  }, [])
  // 连接区此刻在哪一层（收起成「已连接」一行时算第一层）：第三层里表单的「连接」是唯一实心按钮，主按钮让位；高级版那一层不出外发说明
  const [connectLayer, setConnectLayer] = useState<LayerKind>('root')
  // 连接区「有订阅」那一行按钮换到第二行时槽多留的高度（见 ConnectArea）：变了也要重量
  const [connectWrap, setConnectWrap] = useState(0)
  // 助手站左栏的排版档：挂上后实测（见 `LEFT_FITS`）。语言、行数、连接区的层、连接状态、窄窗一变就从最高一档重量
  const fit = useLeftFit(step === 'assistant', stepBox, `${i18n.language}|${proVisible}|${connectLayer}|${connected ?? ''}|${dataFigure}|${connectWrap}`, pinFit)

  const state: StoryState = {
    step,
    source,
    dataFigure,
    narrow,
    pressing,
    preview,
    liveOn,
    livePhase,
    lost,
    ylabel,
    notePhase,
    typed,
    label,
    selecting,
    demoPhase,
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
  const storyKey = script ? `script-${label ?? 0}` : preview ? `${preview}-${liveResult != null ? liveLabel : 0}` : null

  const leave = () => {
    closeOnboardingStage()
    onLeave()
  }
  const primaryAction: Record<PrimaryAction, () => void> = {
    leaveStart,
    run: () => press('run', next),
    useFigure: () => press('figure', next),
    next,
    export: () => press('export', () => setExported(true)),
    finish: () => {
      closeOnboardingStage()
      onFinish(script ? 'script' : 'data')
    },
    return: () => {
      closeOnboardingStage()
      onReturn?.()
    },
  }

  // 站名下的结果与收尾回顾里的示例名：按舞台报来的示例 id 出字（后端只给 id）；接真引擎没出成 / 离线快照演示的是默认那一条
  const demoExample = (liveLater && progress?.example) || DEFAULT_EXAMPLE
  const assistantResult = applied ? t(`onboarding.story.assistant.example.${demoExample}.short`) : null
  const refineResult = script ? (liveResult != null ? t('onboarding.story.live.legendMoved') : label != null ? legendName(label) : null) : (liveResult ?? noteText)
  const results: Partial<Record<Station, string | null>> = script
    ? { script: DEMO_FIGURE.script, open: null, refine: refineResult, assistant: assistantResult }
    : { data: STAGE_TABLE, figure: preview ? title(preview) : null, refine: refineResult, assistant: assistantResult }
  const assistantLine = applied && t('onboarding.story.finish.doneAssistantDemo', { todo: t(`onboarding.story.assistant.example.${demoExample}.todo`) })
  const recap = script
    ? [
        t('onboarding.story.finish.doneScript', { name: DEMO_FIGURE.script }),
        liveResult != null ? t('onboarding.story.live.legendMoved') : label != null && t('onboarding.story.finish.doneLegend', { spot: legendName(label) }),
        assistantLine,
        connected && t('onboarding.story.finish.doneConnect', { name: connected }),
        exported && t('onboarding.story.finish.doneExport'),
      ]
    : [
        t('onboarding.story.finish.doneData', { name: STAGE_TABLE }),
        preview && t('onboarding.story.finish.doneFigure', { name: title(preview) }),
        liveResult ? t('onboarding.story.finish.doneYlabel', { text: clip(liveResult) }) : noteText && t('onboarding.story.note.doneNote', { text: clip(noteText) }),
        assistantLine,
        connected && t('onboarding.story.finish.doneConnect', { name: connected }),
        exported && t('onboarding.story.finish.doneExport'),
      ]

  const p = screen.primary
  return (
    <div data-story="" data-story-narrow={narrow ? '' : undefined} data-story-compact={fit.on && fit.fit.compact ? '' : undefined} className="flex min-h-0 flex-1 bg-bg">
      {/* 左：这一步要点什么 */}
      <section
        data-story-left=""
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
            fit.on && fit.fit.dense && 'pb-[4vh]',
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
          <StoryHeading hRef={heading} lead={fmt(screen.lead)} rest={screen.rest ? fmt(screen.rest) : ''} keepWords={screen.tasks != null} />

          {screen.options === 'source' && (
            <ul className="mt-7 flex flex-col gap-2">
              <OptionRow
                selected={source === 'data'}
                onClick={() => pickSource('data')}
                icon={<DataIcon />}
                title={t('onboarding.story.data.optData')}
                hint={t('onboarding.story.data.optDataHint', { name: STAGE_TABLE })}
                data-story-option="data"
              />
              <OptionRow
                selected={source === 'script'}
                onClick={() => pickSource('script')}
                icon={<ScriptIcon />}
                title={t('onboarding.story.data.optScript')}
                hint={t('onboarding.story.data.optScriptHint', { name: DEMO_FIGURE.script })}
                data-story-option="script"
              />
            </ul>
          )}

          {screen.options === 'figure' && (
            <ul className="mt-7 flex flex-col gap-2">
              {STAGE_CANDIDATES.map((c) => (
                <OptionRow
                  key={c.id}
                  selected={preview === c.title_code}
                  onClick={() => pickFigure(c.title_code)}
                  icon={
                    // 和右边舞台同一张后端真画的缩略图，放在纸上（真产品的备选小图两套主题都是纸底）
                    <span className="block h-[54px] w-[72px] overflow-hidden rounded-sm bg-paper inset-ring inset-ring-border [@media(max-height:720px)]:h-[44px]">
                      <img src={c.thumb} alt="" draggable={false} className="h-full w-full object-contain" />
                    </span>
                  }
                  title={
                    <>
                      {title(c.title_code)}
                      {c.title_code === recommended && <span className="font-normal text-ink-3"> · {ta('dataFigureV2.pick.recommended')}</span>}
                    </>
                  }
                  hint={why(c.why_code, c.error)}
                  data-story-option={c.title_code}
                />
              ))}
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

          {/* 助手站：四件事 + 连接区（固定高度的槽，见 story.css）+ 主按钮 + 外发说明（脚注）。连上后连接区收成一行、
              槽的高度不变：标题、四件事、主按钮都不跟着动 */}
          {screen.tasks && <AssistantTasks active={screen.tasks.active} fit={fit.fit} dataFigure={dataFigure} />}

          <div data-story-below="" className="flex flex-col">
            {screen.tasks && <ConnectArea connected={connected} pro={proVisible} compact={fit.fit.compact} onLayerChange={setConnectLayer} onWrapChange={setConnectWrap} />}

            <Actions onBack={screen.back ? back : undefined} tight={screen.tasks != null} compact={fit.on && fit.fit.compact}>
              <Primary label={fmt(p.label)} disabled={p.disabled} pressed={p.pressed} quiet={p.quiet} onClick={primaryAction[p.action]} />
            </Actions>

            {screen.links.length > 0 && (
              <div className="mt-4 flex items-center gap-4 text-base">
                {screen.links.includes('redo') && (
                  <button type="button" data-story-redo="" onClick={redo} className="rounded-sm text-(--story-back) outline-none hover:text-ink focus-visible:focus-ring">
                    {t('onboarding.story.note.redo')}
                  </button>
                )}
                {screen.links.includes('skipStep') && (
                  <button type="button" data-story-skip-step="" onClick={next} className="rounded-sm text-(--story-skip) outline-none hover:text-ink-2 focus-visible:focus-ring">
                    {t('onboarding.story.note.skipStep')}
                  </button>
                )}
              </div>
            )}

            {/* 外发说明（原文两句，逐字不改）：连接区下方的脚注，与上方一道很淡的细线隔开。已连接收起时也在；
                高级版那一层不向模型外发，只隐去、仍占位 */}
            {screen.tasks && (
              <ConnectOutbound
                hidden={connectLayer === 'extra'}
                className={cn(
                  'space-y-2 border-t border-(--connect-layer-rule) text-sm text-(--story-meta)',
                  fit.fit.compact ? 'mt-3 pt-2 leading-[1.5]' : 'mt-5 pt-3 leading-[1.6]',
                )}
              />
            )}
          </div>
        </div>

        {/* 滚动档：内容区底部、固定底栏之上一小段与底色一致的渐隐，表明下面还有内容（不是被底栏切掉） */}
        {fit.on && fit.scroll && (
          <div aria-hidden data-story-fit-fade="" className="pointer-events-none relative z-10 -mt-6 h-6 shrink-0" style={{ background: 'linear-gradient(to top, var(--color-bg), transparent)' }} />
        )}

        {/* 最底一行：左边「跳过，直接进入工作台」，右边（助手站）「示例播放中 / 重播示例」，同一基线左右对位 */}
        <div data-story-bottom="" className="mt-3 flex items-baseline justify-between gap-4">
          <button
            type="button"
            data-story-leave=""
            onClick={leave}
            className="rounded-sm text-base text-(--story-skip) outline-none hover:text-ink-2 focus-visible:focus-ring"
          >
            {t(finished ? 'onboarding.story.skipAllDone' : 'onboarding.story.skipAll')}
          </button>
          {/* 重播的位置一直占着（播完才换成按钮），窄窗下看不到演示，不出 */}
          {screen.demoLine && (
            <span data-story-demo-line="" className="text-base">
              {screen.demoLine === 'replay' ? (
                <button type="button" data-story-replay="" onClick={bumpDemo} className="animate-fade-in rounded-sm text-(--story-skip) outline-none hover:text-ink-2 focus-visible:focus-ring">
                  {t('onboarding.story.assistant.replay')}
                </button>
              ) : (
                // 演示进行中：一行很轻的灰字（不加底色），播完换成「重播示例」
                <span data-story-demo-playing="" className="text-(--story-skip)">
                  {t('onboarding.story.assistant.playing')}
                </span>
              )}
            </span>
          )}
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
        <StageFrame
          moment={stage.moment}
          preview={step === 'start' ? null : preview}
          story={storyKey}
          focus={stage.focus}
          target={stage.target}
          pressing={pressing != null}
          camera={stage.camera}
          interactive={step === 'refine' && (liveOn || !script)}
          live={liveTemplate}
          demo={step === 'assistant' ? demo : 0}
          capsRev={capsRev}
          realCaps={LATER_STEPS.includes(step)}
          finale={step === 'finish'}
          prefetch={liveOn && livePhase === 'done'}
          reset={reset}
          onProgress={onProgress}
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
    <ol ref={host} data-story-route={station} aria-label={t('onboarding.story.routeLabel')} className="relative mt-[9px] flex max-w-[36rem] min-w-[17.5rem] flex-[1_1_auto] items-start pb-7 text-sm whitespace-nowrap">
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
    <p data-story-answer="" className="mt-5 flex items-baseline gap-3 text-base">
      <span className="text-ink-3">{t('onboarding.story.live.answer')}</span>
      <span className="font-doc text-xl text-ink select-all">{value}</span>
      <button
        type="button"
        data-story-copy=""
        onClick={() => void copy()}
        className="inline-flex items-center gap-1 rounded-sm text-ink-3 outline-none transition-colors duration-fast hover:text-ink focus-visible:focus-ring"
      >
        {copied ? <Check size={ICON_SIZE.xs} strokeWidth={ICON_STROKE.emphasis} aria-hidden className="animate-fade-in" /> : <Copy size={ICON_SIZE.sm} aria-hidden />}
        <span aria-live="polite">{t(copied ? 'onboarding.story.live.copied' : 'onboarding.story.live.copy')}</span>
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
  hint: string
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
          'flex w-full items-center gap-3.5 rounded-lg py-3 pr-4 pl-3 [@media(max-height:720px)]:py-2 [@media(max-height:600px)]:py-1.5 text-left outline-none transition-[box-shadow,background-color] duration-base focus-visible:focus-ring',
          // 未选：贴着背景、极细边；选中：浮成一张干净的面，1px 深墨灰细边 + 很柔的投影
          selected ? 'bg-surface inset-ring inset-ring-ink-2/60' : 'bg-transparent inset-ring inset-ring-border hover:bg-surface/55',
        )}
      >
        {/* 图标位 72 × 54（第 1 站图标与出图站缩略图同一个位）：卡片上下内边距不变，高度随它加到能舒服容纳 */}
        <span aria-hidden className="flex w-[72px] shrink-0 items-center justify-center">
          {icon}
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-[3px]">
          <span className="text-lg leading-[1.35] font-medium text-ink">{title}</span>
          <span title={hint} className="text-sm leading-[1.5] text-ink-3 [@media(max-height:720px)]:line-clamp-1">{hint}</span>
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

/**
 * 助手站的「四件事」：助手能接手的几类工作，每格一枚引导图标 + 名称 +（放得下时）一句说明；四格不可点，读起来是一段导览
 * （图标小一号、墨色淡一档、名称常规字重），不与下面连接区那几行可点的行抢。第四格对应右侧正在播的示例，播放时点亮（`active`）。
 * 排法随实测的档（`LEFT_FITS` / `taskLayoutOf`）：放不下时只藏说明，始终两列带图标（不收成一排纯文字）；名称各档同一份。
 * 第一格只在「从数据到图」开着时列出，三格时仍是两列（2 + 1）。
 */
function AssistantTasks({ active, fit, dataFigure }: { active: AssistantTaskId | null; fit: LeftFit; dataFigure: boolean }) {
  const { t } = useTranslation('dialogs')
  const tasks = assistantTasksOf({ data_figure: dataFigure })
  const { cols, hint } = taskLayoutOf(fit, tasks.length)
  return (
    <ul
      data-story-tasks=""
      data-tier={fit.tier}
      data-cols={cols}
      aria-label={t('onboarding.story.assistant.tasksLabel')}
      // 收紧档（只留名称 + 连接区收紧）：图标小一号、名称小一号、行距与上方间距都收紧，四件事整块矮一截
      className={cn('grid gap-x-4', fit.compact ? 'mt-1 gap-y-1' : fit.dense ? 'mt-3 gap-y-2' : 'mt-5 gap-y-3')}
      style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}
    >
      {tasks.map((x) => (
        <li key={x.id} data-story-task={x.id} data-active={active === x.id || undefined} className={cn('flex min-w-0 items-start', fit.compact ? 'gap-2' : 'gap-2.5')}>
          <StoryGlyph kind={`task-${x.id}`} size={fit.compact ? 'task-compact' : 'task'} />
          <span className="flex min-w-0 flex-col gap-0.5">
            <span data-story-task-name="" className={cn('font-normal text-ink', fit.compact ? 'text-sm leading-[18px]' : 'text-base leading-[1.5]')}>
              {t(`onboarding.story.assistant.task.${x.id}.name`)}
            </span>
            {/* 说明折成两行时两行均分（text-balance），末行不留一两个字 */}
            {hint && (
              <span data-story-task-hint="" className="line-clamp-2 text-sm leading-[1.5] text-balance text-(--story-meta)">
                {t(`onboarding.story.assistant.task.${x.id}.hint`)}
              </span>
            )}
          </span>
        </li>
      ))}
    </ul>
  )
}

/**
 * 助手站的连接区：分层的真连接卡（`LayeredConnect`），每行前面是引导那一套线性图标；高级版那一行只在许可可用时给出。
 * 已连接时整块收成一行「✓ 已连接 〈名称〉  更换」，点「更换」展开分层连接（顶部「← 已连接 …」可取消）；连上后又收回那一行。
 * 这一块是固定高度的槽（story.css 按 `data-rows` 算，行数 = 第一层的行数）：收起、展开、第二、三层都在槽里，主按钮不跳位；第二、三层在槽里滚动。
 * 当前在哪一层经 `onLayerChange` 报给外面（收起时算第一层）。
 */
function ConnectArea({
  connected,
  pro,
  compact,
  onLayerChange,
  onWrapChange,
}: {
  connected: string | null
  pro: boolean
  compact: boolean
  onLayerChange: (kind: LayerKind) => void
  onWrapChange: (px: number) => void
}) {
  const { t } = useTranslation('dialogs')
  const [changing, setChanging] = useState(false)
  const collapsed = connected != null && !changing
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
    const next = wrapped ? Math.max(0, label.offsetHeight + 4 + action.offsetHeight - Math.max(36, label.offsetHeight, action.offsetHeight)) : 0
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
      data-rows={pro ? 4 : 3}
      data-wrap={wrap || undefined}
      className={cn('relative flex min-h-0 flex-col', compact ? 'mt-4' : 'mt-7')}
      style={wrap ? ({ '--story-connect-wrap': `${wrap}px` } as CSSProperties) : undefined}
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
      ) : (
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
  const tasks = el.querySelector<HTMLElement>('[data-story-tasks]')
  const over = (x: Element, axis: 'x' | 'y') => (axis === 'x' ? x.scrollWidth > x.clientWidth + 1 : x.scrollHeight > x.clientHeight + 1)
  const clipped =
    !!tasks &&
    (over(tasks, 'x') ||
      [...tasks.querySelectorAll('[data-story-task-name]')].some((x) => over(x, 'x')) ||
      [...tasks.querySelectorAll('[data-story-task-hint]')].some((x) => over(x, 'y')))
  return { padding: px(cs.paddingTop) + px(cs.paddingBottom), blocks, room: el.clientHeight, clipped }
}

/**
 * 助手站左栏的排版档（`LEFT_FITS`）：挂上之后实测、取放得下的最高一档。每次重量都从最高一档起，挂一档量一次、放不下就挂下一档——
 * 全在 `useLayoutEffect` 里同步走完（浏览器绘制之前），用户只看到最后那一档，不看到跳档；换站时这一屏本身也正从透明淡入
 * （`story-step-in`）。重量的时机：进助手站、`inputs` 变了（语言、行数、连接区的层……）、内容区尺寸变了（窗口缩放，
 * `ResizeObserver` 里 `flushSync`，不先画一帧旧档）、字体加载完。只看这些「输入」，不看四件事自己的尺寸（否则来回跳）。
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

/** 主按钮：产品的 Button（按下、禁用都是它自己的样子）；舞台里那颗真按钮被按下时（`pressed`）同步显示按下态 */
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
      className="gap-1.5 transition-[background-color,color] duration-slow"
    >
      {label}
      <ArrowRight size={ICON_SIZE.sm} />
    </Button>
  )
}

function Actions({ children, onBack, tight = false, compact = false }: { children: ReactNode; onBack?: () => void; tight?: boolean; compact?: boolean }) {
  const { t } = useTranslation('dialogs')
  return (
    <div className={cn('flex items-center gap-2', tight ? (compact ? 'mt-3.5' : 'mt-5') : 'mt-8')}>
      {children}
      {onBack && (
        <Button variant="ghost" size="md" className="gap-1 text-(--story-back)" data-story-back="" onClick={onBack}>
          <ArrowLeft size={ICON_SIZE.sm} />
          {t('onboarding.story.back')}
        </Button>
      )}
    </div>
  )
}
