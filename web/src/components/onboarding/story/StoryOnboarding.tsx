import './story.css'
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode, type Ref } from 'react'
import { useTranslation } from 'react-i18next'
import { refreshCaps } from '@/components/settings/connectAi/useCapsWatch'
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
import { STAGE_CANDIDATES, STAGE_RECOMMENDED, STAGE_TABLE, STAGE_YLABELS } from '@/onboardingStage/candidates'
import type { StageLiveState, StageProgress } from '@/onboardingStage/protocol'
import { BrandMark } from '../../ui/BrandMark'
import { Button } from '../../ui/Button'
import { StageFrame } from './StageFrame'
import { DataIcon, LegendIcon, RecapCheck, ScriptIcon } from './StoryIcons'
import {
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
  templateFor,
  todoText,
  typedText,
  type PrimaryAction,
  type Source,
  type Station,
  type Step,
  type StoryState,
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
 * 连接 AI 区（ADR 0229 §3b）尚未接入：助手站左栏此刻只有标题与主按钮，连接状态只读（`readyConnections`）。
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
}

export function StoryOnboarding({ onFinish, onLeave, returnTo = null, onReturn }: StoryOnboardingProps) {
  const { t } = useTranslation('dialogs')
  const { t: ta } = useTranslation('ai')
  const fmt = useFormatMessage()
  const [step, setStep] = useState<Step>('start')
  const [source, setSource] = useState<Source | null>(null)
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
  const todo = todoText(progress?.todo)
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

  // 用户此刻真的 AI 连接状态（只读）：进助手站时重读一次；舞台里的助手栏据此刷新
  const caps = useAiStore((st) => st.caps)
  const connected = readyConnections(caps)[0]?.label ?? null
  useEffect(() => {
    if (step === 'assistant') void refreshCaps()
  }, [step])
  const capsRev = connected ?? ''

  const state: StoryState = {
    step,
    source,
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

  const assistantResult = applied ? (liveLater && todo ? todo : t('onboarding.story.assistant.exampleShort')) : null
  const refineResult = script ? (liveResult != null ? t('onboarding.story.live.legendMoved') : label != null ? legendName(label) : null) : (liveResult ?? noteText)
  const results: Partial<Record<Station, string | null>> = script
    ? { script: DEMO_FIGURE.script, open: null, refine: refineResult, assistant: assistantResult }
    : { data: STAGE_TABLE, figure: preview ? title(preview) : null, refine: refineResult, assistant: assistantResult }
  const assistantLine = applied && t('onboarding.story.finish.doneAssistantDemo', { todo: liveLater && todo ? todo : t('onboarding.story.assistant.exampleTodo') })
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
    <div data-story="" data-story-narrow={narrow ? '' : undefined} className="flex min-h-0 flex-1 bg-bg">
      {/* 左：这一步要点什么 */}
      <section
        data-story-left=""
        className="flex w-[43%] max-w-[620px] min-w-[380px] shrink-0 flex-col pt-6 pr-12 pb-7 pl-16 max-[1366px]:w-[36%] max-[1366px]:pr-8 max-[1366px]:pl-10 max-[1100px]:pr-6 max-[1100px]:pl-8 max-[959px]:w-full max-[959px]:max-w-none max-[959px]:min-w-0 [@media(max-height:720px)]:pt-4 [@media(max-height:720px)]:pb-5 [@media(max-height:600px)]:pb-3"
        {...dragRegionProps('self')}
      >
        <div className="flex min-h-9 flex-wrap items-start justify-between gap-x-6 gap-y-4 [@media(max-height:600px)]:gap-y-2">
          <div className="flex h-9 shrink-0 items-center gap-2">
            <BrandMark size={20} />
            <span className="text-[15px] font-medium tracking-[-0.01em] text-ink">{PRODUCT_NAME}</span>
          </div>
          {/* 窄于约 1200px：站名条自己换到品牌下面一行（flex-wrap），不和品牌挤 */}
          <Route stations={route} station={station} finished={finished} results={results} />
        </div>

        {/* 内容放不下（窄窗、矮窗）时从上往下排并可滚动，不向上溢出压到站名线路（safe center） */}
        <div
          key={step}
          className="story-step-in flex min-h-0 flex-1 flex-col overflow-y-auto pb-[10vh] [@media(max-height:720px)]:pb-2"
          style={{ justifyContent: 'safe center' }}
          data-story-step={step}
          data-entered={enteredStep === step || undefined}
          // 进场放完（最后一个子项的进场结束）：之后站内的增删不再触发进场，见 story.css
          onAnimationEnd={(e) => {
            if (e.animationName === 'story-step-in' && e.target === e.currentTarget.lastElementChild) setEnteredStep(step)
          }}
        >
          <StoryHeading hRef={heading} lead={fmt(screen.lead)} rest={screen.rest ? fmt(screen.rest) : ''} />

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
                    <span className="block h-[54px] w-[72px] overflow-hidden rounded-[6px] bg-paper inset-ring inset-ring-border [@media(max-height:720px)]:h-[44px]">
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
                  <li key={x} className="flex items-center gap-2.5 text-[14px] text-ink-2">
                    <RecapCheck index={i} />
                    {x}
                  </li>
                ))}
            </ul>
          )}

          {/* 数据路：怎样算改对，直接给出可粘贴的写法（一行文字 + 复制，不是状态块，也不是第二颗主按钮） */}
          {screen.answer && <AnswerLine value={STAGE_YLABELS[0]} />}

          <Actions onBack={screen.back ? back : undefined}>
            <Primary label={fmt(p.label)} disabled={p.disabled} pressed={p.pressed} onClick={primaryAction[p.action]} />
          </Actions>

          {screen.links.length > 0 && (
            <div className="mt-4 flex items-center gap-4 text-[13px]">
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

          {/* 助手站：重播一直占位（播完才出现文字），不让下面的高度在播完那一刻变；窄窗下看不到演示，整行不出 */}
          {screen.demoLine && (
            <div className="mt-4 h-5 text-[13px]">
              {screen.demoLine === 'replay' ? (
                <button type="button" data-story-replay="" onClick={bumpDemo} className="animate-fade-in rounded-sm text-(--story-back) outline-none hover:text-ink focus-visible:focus-ring">
                  {t('onboarding.story.assistant.replay')}
                </button>
              ) : (
                // 演示进行中：同一位置一行很轻的灰字（不加底色），播完换成「重播示例」
                <span data-story-demo-playing="" className="text-(--story-skip)">
                  {t('onboarding.story.assistant.playing')}
                </span>
              )}
            </div>
          )}
        </div>

        <div>
          <button
            type="button"
            data-story-leave=""
            onClick={leave}
            className="rounded-sm text-[13px] text-(--story-skip) outline-none hover:text-ink-2 focus-visible:focus-ring"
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
  // 每站结果行能用的宽度 = 到下一站站名起点（最后一站到整条的右端）的距离：站与站的间距随可用宽度分配，结果行不撑站名条
  const [room, setRoom] = useState<number[]>([])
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
      if (box) {
        // 结果行可以一直伸到下一处也有结果的站名之前：没有结果的站（如「打开」）把下面那段宽度让出来
        const lefts = [...(host.current?.querySelectorAll<HTMLElement>('[data-story-station-name]') ?? [])].map((n) => n.getBoundingClientRect().left)
        // 结果行可以伸到下一处「有结果的站」或「当前站」（当前站下面有那道短横）之前，不和短横重叠
        const has = stations.map((s, i) => shown(s, i) != null || (!finished && s === station))
        setRoom(
          lefts.map((l, i) => {
            const j = has.findIndex((h, k) => k > i && h)
            return Math.floor(((j >= 0 ? lefts[j]! : box.right) - l) / z - (j >= 0 ? 10 : 0))
          }),
        )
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
    <ol ref={host} data-story-route={station} aria-label={t('onboarding.story.routeLabel')} className="relative mt-[9px] flex max-w-[36rem] min-w-[17.5rem] flex-1 items-start pb-4 text-[12.5px] whitespace-nowrap [@media(max-height:600px)]:pb-3">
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
                  能用到下一站站名之前的整段（`room`），真放不下才截短：做完几站之后也不会换行、不跳位置 */}
              {result && (
                <span data-story-station-result="" className="absolute top-full left-0 mt-0.5 w-max animate-fade-in truncate text-[11px] leading-4 text-ink-3" style={{ maxWidth: room[i] ?? 64 }} title={result}>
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
    <p data-story-answer="" className="mt-5 flex items-baseline gap-3 text-[13px]">
      <span className="text-ink-3">{t('onboarding.story.live.answer')}</span>
      <span className="font-doc text-[16px] text-ink select-all">{value}</span>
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
          'flex w-full items-center gap-3.5 rounded-[10px] py-3 pr-4 pl-3 [@media(max-height:720px)]:py-2 [@media(max-height:600px)]:py-1.5 text-left outline-none transition-[box-shadow,background-color,transform] duration-base focus-visible:focus-ring active:scale-[0.995]',
          // 未选：贴着背景、极细边；选中：浮成一张干净的面，1px 深墨灰细边 + 很柔的投影
          selected ? 'bg-surface inset-ring inset-ring-ink-2/60' : 'bg-transparent inset-ring inset-ring-border hover:bg-surface/55',
        )}
      >
        {/* 图标位 72 × 54（第 1 站图标与出图站缩略图同一个位）：卡片上下内边距不变，高度随它加到能舒服容纳 */}
        <span aria-hidden className="flex w-[72px] shrink-0 items-center justify-center">
          {icon}
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-[3px]">
          <span className="text-[14.5px] leading-[1.35] font-medium text-ink">{title}</span>
          <span title={hint} className="text-[12.5px] leading-[1.5] text-ink-3 [@media(max-height:720px)]:line-clamp-1">{hint}</span>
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
const HEADING_CLS = 'text-[23px] [@media(max-height:720px)]:text-[21px] leading-[1.45] font-medium tracking-[-0.012em] text-ink text-balance outline-none'
function StoryHeading({ lead, rest, hRef }: { lead: string; rest: string; hRef: Ref<HTMLHeadingElement> }) {
  return (
    <h1 ref={hRef} tabIndex={-1} className={HEADING_CLS}>
      {lead}{' '}
      {rest && (
        <span key={rest} className="text-ink-3 animate-fade-in">
          {rest}
        </span>
      )}
    </h1>
  )
}

/** 主按钮：禁用时浅而轻、低对比（不是深中灰）；按下时有一下回弹 */
function Primary({ disabled, onClick, label, title, pressed = false, quiet = false }: { disabled?: boolean; onClick: () => void; label: string; title?: string; pressed?: boolean; quiet?: boolean }) {
  return (
    <Button
      variant={quiet ? 'ghost' : 'primary'}
      size="md"
      data-story-next=""
      disabled={disabled}
      title={title}
      onClick={onClick}
      className={cn(
        // 可用 / 不可用之间颜色过渡（做完这一步时主按钮缓缓亮起，不是一下跳亮）
        'gap-1.5 transition-[transform,background-color,color] duration-slow active:scale-[0.97] disabled:bg-surface-active disabled:text-(--story-disabled-ink) disabled:opacity-100',
        pressed && 'scale-[0.97]',
      )}
    >
      {label}
      <ArrowRight size={ICON_SIZE.sm} />
    </Button>
  )
}

function Actions({ children, onBack }: { children: ReactNode; onBack?: () => void }) {
  const { t } = useTranslation('dialogs')
  return (
    <div className="mt-8 flex items-center gap-2">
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
