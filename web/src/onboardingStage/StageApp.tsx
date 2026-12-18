import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ConnectAiHost } from '@/components/ConnectAiHost'
import { refreshCaps } from '@/components/settings/connectAi/useCapsWatch'
import { useAiStore } from '@/store/aiStore'
import { ExportDialog } from '@/components/ExportDialog'
import { WorkspaceFrame } from '@/components/WorkspaceFrame'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { EngineRenderSync, useEngineDocumentSync } from '@/hooks/useEngineSync'
import { runUndoRedo } from '@/hooks/useKeyboard'
import { PrewarmSync } from '@/hooks/usePrewarm'
import { setEngineTransport } from '@/lib/engineTransport'
import { figureTextCodec } from '@/lib/richEditor'
import { parseRuns } from '@/lib/richText'
import { setCurrentProjectId } from '@/lib/session'
import { useProjectStore } from '@/store/projectStore'
import { useRenderStore } from '@/store/renderStore'
import { startValidation, useValidationStore } from '@/store/validationStore'
import { applyLocale } from '@/i18n'
import { requestRender } from '@/store/renderScheduler'
import { EXPORT_RESULT, EXPORT_START, findLayoutPreviewButton, findTarget, isLayoutPreviewOn } from './anchors'
import { useDocumentStore } from '@/store/documentStore'
import { holdFigure, replaceFigureHolds } from './figureHold'
import type { PanelObject } from '@/types/document'
import { useUiStore } from '@/store/uiStore'
import { frameWhenSettled, holdFraming, regionOf } from './framing'
import { fitStageNow } from '@/store/zoomToSelection'
import { applyMoment, candidateIdFor, loadStory, STORY_MOMENTS } from './seed'
import { stageLive } from './isolation'
import { watchDimInert } from './dimInert'
import { reportedLive, useLiveOffNotice } from './liveReport'
import {
  commandFrom,
  postToParent,
  STAGE_COPIES,
  STAGE_PROGRESS,
  STAGE_READY,
  STAGE_RECTS,
  STAGE_SETTLED,
  type Moment,
  type StageCommand,
  type StageLiveState,
  type StageProgress,
  type StageRects,
  type StageTarget,
  type StageTemplate,
} from './protocol'

/**
 * 新手引导右侧舞台里的那一扇窗：**真工作台本身**（`WorkspaceFrame`），喂从真工作台抓下来、脱了敏的 store 状态（`fixtures/`），
 * 出口由隔离层接管（`isolation.ts`）。精修、助手、导出三站对随包示例的副本跑真引擎（ADR 0229 §3a）。
 *
 * 外层（引导的舞台画框）只发一种消息（`protocol.ts` 的 `StageCommand`）：此刻是哪个时刻、预览哪一张、哪一块压淡、指示落在哪里。
 * 这里对真组件只做四件事：换 store 状态（真动作 `selectPreview` 换预览）、按区域压淡（`stage.css`）、在目标的真实位置上画一圈指示、
 * 在接引擎的导出站上做真界面上的动作（像用户那样点真按钮）。
 */

const RECT_SELECTOR: Record<keyof StageRects, string> = {
  railData: '[data-rail="data"]',
  drawerFile: '[data-left-drawer] [data-stage-file]',
  candidates: '[data-candidate-stage]',
  create: '[data-candidate-create]',
  main: '[data-work-panel] > div:first-child',
  work: '[data-work-panel]',
  toolbar: '[data-canvas-toolbar]',
  crumbs: '[data-workspace-context-bar]',
  panel: '[data-canvas-stage] [data-object-id]',
  inspector: '[data-inspector-panel]',
  content: '[data-inspector-panel] [contenteditable="true"]',
  dialog: '[role="dialog"]',
  // 导出对话框的右半栏（输出 / 格式 / 检查）：网格的第二列
  dialogSide: '[role="dialog"] [class*="md:grid-cols-"] > :nth-child(2)',
  prep: '[data-prep-card]',
  // 导出对话框里的预览框（收尾时切到「版面预览」，镜头推到这里）
  preview: '[data-export-preview]',
  target: '[data-stage-indicator]',
}

/** 精修之后、画布上仍是同一张图的几刻 */
const LATER_MOMENTS: ReadonlySet<string> = new Set(['G', 'I', 'J'])
/** 精修镜头的几刻（数据路 C / D / E、脚本路 S1–S3）：取景落定要连着两次量到同一个目标（`frameWhenSettled` 的 `stable`） */
const REFINE_MOMENTS: ReadonlySet<string> = new Set(['C', 'D', 'E', 'S1', 'S2', 'S3'])
/** 提前备副本的停顿：外层画法停在同一种上这么久才开（来回点画法时不一份份地开） */
const WARM_DELAY_MS = 600

/**
 * 开一份随包示例的临时副本（后端同时在后台为它预热）：只这一个请求放行出门（隔离层认 `arming`）。回副本的项目状态；开不出来就抛
 */
function openStageCopy(template: StageTemplate): Promise<{ project: { id: string }; copy: string | null }> {
  const live = stageLive()
  live.arming = true
  return fetch('/api/onboarding-stage/open', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ template }) })
    .then(async (r) => {
      if (!r.ok) throw new Error(`open ${r.status}`)
      const out = (await r.json()) as { project: { id: string }; copy?: unknown }
      return { project: out.project, copy: typeof out.copy === 'string' ? out.copy : null }
    })
    .finally(() => {
      live.arming = false
    })
}

/** 关掉舞台自己开过、已经不用的那份副本（换了新副本 / 提前备好的没用上）：只这一个请求放行（隔离层认 `closing`），失败不管（上限回收与闲置清理会收） */
/**
 * 舞台此刻开着的副本（提前备好的与正接引擎的）：变了就报给外层（`STAGE_COPIES`），外层离开引导 / 页面卸载时关掉它们。
 * 舞台自己关掉的（换了新副本、备好的没用上）从这里移出
 */
const openCopies = new Set<string>()
function reportCopies(): void {
  postToParent({ type: STAGE_COPIES, copies: [...openCopies] })
}
function trackCopy(copy: string | null): void {
  if (!copy || openCopies.has(copy)) return
  openCopies.add(copy)
  reportCopies()
}

/** 舞台自己已经发过关闭的副本：同一份只关一次（换掉的与回包时发现没用上的两条路可能都走到它） */
const closedCopies = new Set<string>()
function closeStageCopy(copy: string): void {
  if (closedCopies.has(copy)) return
  closedCopies.add(copy)
  if (openCopies.delete(copy)) reportCopies()
  const live = stageLive()
  live.closing = true
  void fetch('/api/onboarding-stage/close', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ copies: [copy] }) })
    .catch(() => undefined)
    .finally(() => {
      live.closing = false
    })
}

export function StageApp({ initial }: { initial: StageCommand }) {
  const [cmd, setCmd] = useState<StageCommand>(initial)
  const applied = useRef<string | null>(null)
  // 上一次放快照时的那条路（精修之后的几站沿用它的镜头）
  const viewStory = useRef<string | null>(null)
  // 从接真引擎的几站退回快照的几站（如精修 → 出图）：关副本那一下会把项目、数据出图这些状态清掉（真产品换项目的行为），
  // 清完之后把这一刻的快照再放一次，退回来看到的和往前走时同一画面
  const wasLive = useRef(false)
  const settledFor = useRef<string | null>(null)
  const [reapply, setReapply] = useState(0)

  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      const d = commandFrom(ev)
      if (d) setCmd(d)
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [])

  // 舞台的语言跟外层走（外层每条命令都带着它此刻的界面语言）：只换实例语言、不写偏好——舞台不自己读存储里的语言偏好
  // （隔离层下读到的是开局复制的内存副本，与外层此刻的语言未必一致）。排在放快照之前：这一刻放好时界面已是这门语言
  // 不先比 `currentLocale()`：上一门还在加载时切回原来那门，比出来「没变」就不会作废那次加载，装完又被换走
  useLayoutEffect(() => {
    void applyLocale(cmd.locale)
  }, [cmd.locale])

  // 换时刻 = 把那一刻的全部 store 状态放回去；同一时刻里换预览只走真动作。
  // 出图之后的时刻按用户走的路 / 挑的画法 / 精修写法取快照（按需加载，加载完才换，不出半截的画面）
  const [loaded, setLoaded] = useState<string | null>(null)
  const realCaps = useRef<ReturnType<typeof useAiStore.getState>['caps']>(null)
  const [liveState, setLiveState] = useState<StageLiveState>('off')
  const story = STORY_MOMENTS.includes(cmd.moment) && cmd.story ? cmd.story : null
  useEffect(() => {
    if (!story || loaded === story) return
    let live = true
    void loadStory(story).then(() => live && setLoaded(story))
    return () => {
      live = false
    }
  }, [story, loaded])
  const canvasMoment = story != null && (!['S0', 'I', 'J'].includes(cmd.moment) || cmd.finale)
  // 接真引擎时（精修起直到收尾）只放一次那一站的起点快照（数据路 C / 脚本路 S1），之后几站不再放快照：
  // 文档、渲染、检查都是这份副本的真状态，换站只做真界面上的动作（`LiveStations`）
  const liveBase: Moment | null = cmd.live ? (cmd.live === 'script' ? 'S1' : 'C') : null
  useLayoutEffect(() => {
    // 收尾也算一刻（从收尾退回导出时，导出对话框按快照重新放回来）
    const key = liveBase ? `live|${liveBase}|${cmd.reset}` : `${cmd.moment}|${story ?? ''}|${cmd.reset}|${cmd.finale ? 'f' : ''}`
    if (story && loaded !== story) return
    if (applied.current !== key) {
      // 精修之后的几站（助手 / 连接 AI / 导出 / 收尾）画布上还是同一张图：沿用精修站的镜头（缩放 / 平移），与接真引擎时一样不重新取景，
      // 换站时图不跳缩放。其余时刻按这扇窗重新取景（与「适应」同一个动作）：快照是在另一个窗口尺寸下抓的
      const keepView = !!story && LATER_MOMENTS.has(cmd.moment) && viewStory.current === story
      applyMoment(liveBase ?? cmd.moment, story)
      // 快照里的 AI 连接状态是新用户的；助手那一站起换回用户此刻真的连接状态（已读到的话当帧就换，不闪）
      if (cmd.realCaps && realCaps.current) useAiStore.setState({ caps: realCaps.current })
      // 快照不带视口（见 seed 的 LIVE_KEYS）：精修之后的几站什么都不做，镜头保持精修站的样子
      // 精修那几刻：这里的「适应」只是落定之前的底（外层遮着舞台）；取景那段（下面的 effect，`stable`）落定后一次设成精修站的目标
      if (story && !keepView) fitStageNow()
      viewStory.current = story
      // 点中纵轴标题 / 图例都是在元素树里点的：焦点在树上，右栏不抢焦点、不出浮动格式条。舞台里没有那次点击，
      // 右栏会按「选中即可打字」把焦点放进内容框——这里和抓取时一样让它失焦，格式条收起；之后选中仍是文字的几刻同理
      if (story && ['D', 'E', 'G', 'S2', 'S3'].includes(cmd.moment))
        requestAnimationFrame(() => {
          const box = document.querySelector<HTMLElement>('[data-inspector-panel] [contenteditable="true"]')
          box?.focus({ preventScroll: true })
          box?.blur()
        })
      applied.current = key
      settledFor.current = null
    }
    // 告诉外面「这一刻已经放好了」：画布上没有图要摆的时刻，两帧之后就算落定；要摆图的时刻由摆图那段在落定后再报。
    // 接真引擎的几站不放快照（key 不变），换站也要报——以前只在放快照时报，导出那一站外面一直等到 1.6 s 的兜底才淡入（窄窗下整块空白）
    if (settledFor.current !== cmd.moment && (!canvasMoment || cmd.refineLeft == null)) {
      settledFor.current = cmd.moment
      const m = cmd.moment
      requestAnimationFrame(() => requestAnimationFrame(() => reportSettled(m)))
    }
    if (cmd.moment === 'B') {
      const id = candidateIdFor(cmd.preview)
      if (id) useDataFigureStore.getState().selectPreview(id)
      // 切换排在这个宽度下横向滚动（产品原样）：像用户那样把选中的那格滚进来
      requestAnimationFrame(() => {
        const cell = document.querySelector<HTMLElement>('[data-candidate-switch] [aria-checked="true"]')
        const row = cell?.closest<HTMLElement>('[data-candidate-switch]')
        if (!cell || !row) return
        const c = cell.getBoundingClientRect()
        const r = row.getBoundingClientRect()
        if (c.right > r.right) row.scrollBy({ left: c.right - r.right + 8, behavior: 'smooth' })
        else if (c.left < r.left) row.scrollBy({ left: c.left - r.left - 8, behavior: 'smooth' })
      })
    }
  }, [cmd.moment, cmd.preview, story, loaded, cmd.reset, liveBase, cmd.realCaps, cmd.finale, reapply])

  // 精修：把画布上那张图放进镜头里画布那一段（贴着右栏）。取景只有舞台一个主人（见 `framing.ts`）：
  // 等可视区尺寸停止变化（右栏 / 镜头的过渡走完）之后算一次目标并直接设上；之后画布若自行「适应」（产品在换图内编辑框、
  // 打开项目、可视区变化时会这样做），守卫当场改回舞台的目标——不再有每帧对齐与适应互抢
  useEffect(() => {
    if (!canvasMoment || loaded !== story || cmd.refineLeft == null) return
    const left = cmd.refineLeft
    const moment = cmd.moment
    // 精修那几刻 `stable`；「放好了」在写下的取景真的排进画面之后才报（`frameWhenSettled` → `whenLanded`），外层收到就露出
    return frameWhenSettled(() => regionOf(left), () => reportSettled(moment), 150, {
      stable: REFINE_MOMENTS.has(liveBase ?? moment),
    })
    // 不跟着 liveState 重来：换成副本的真引擎时画布上是同一张图、同一个世界外框，取景不用变（产品打开项目时的「适应」由
    // `holdFraming` 当场改回）；真有变化由下面那次复核按 1% 容差补上
  }, [canvasMoment, loaded, story, cmd.moment, cmd.refineLeft, cmd.reset, cmd.finale]) // eslint-disable-line react-hooks/exhaustive-deps -- liveBase 随 cmd.live 变，换源不重新取景

  // 换成副本的真引擎之后复核一次取景：落定后与此刻视口差不到 1% 就什么都不动（不发「落定」，外层早已淡入）
  useEffect(() => {
    if (liveState !== 'ready' || !canvasMoment || cmd.refineLeft == null) return
    const left = cmd.refineLeft
    return frameWhenSettled(() => regionOf(left))
  }, [liveState]) // eslint-disable-line react-hooks/exhaustive-deps -- 只在换源那一刻复核

  // 守卫：舞台定过取景之后（精修起），画布任何一次自行「适应」都当场改回舞台的目标；离开这条路（换故事 / 回到精修之前）就解除
  useEffect(() => {
    if (!story || !(cmd.refineLeft != null || LATER_MOMENTS.has(cmd.moment))) return
    return holdFraming()
  }, [story, cmd.moment, cmd.refineLeft])

  // 精修那一站接真引擎：建一份随包示例的临时副本并打开（只这一站、只这份副本放行引擎请求），快照里的项目换成这份副本。
  // 离开这一站 / 「重来」：放行收回、引擎出口换回不出门的那一份，下一次进来重建副本
  const storyReady = loaded != null
  // 提前备好（`warm`）：在出图站就把副本开好、后端顺手预热，进精修站时直接用这一份（不换画面、不接引擎出口）。
  // 外层改选了别的画法就丢掉旧的（下一次打开会把它关掉）；短暂停顿后才开，免得来回点画法时一份份地开
  // 此刻用着的那份副本的短 id（报给外面，外面离开引导时关它）
  const liveCopy = useRef<string | null>(null)
  // 换图源时钉住的那一帧（`figureHold.ts`）：撤销函数；舞台卸载时一并撤
  const holdRelease = useRef<(() => void) | null>(null)
  // 最新的一刻（异步回调里读）
  const momentRef = useRef(cmd.moment)
  momentRef.current = cmd.moment
  // 「落定」的唯一出口：换图源那一拍（`swapping`）到钉住那一帧摆好之间不报，期间该报的记下（`pending`），摆好后再报；
  // `last` 是最近报出去的那一刻——换源时只有它就是此刻，才需要先收回、再重报（还没报过的由取景那段照常报，#2721 的回归）
  const settleGate = useRef<{ swapping: boolean; pending: Moment | null; last: Moment | null }>({ swapping: false, pending: null, last: null })
  const reportSettled = useCallback((moment: Moment) => {
    const g = settleGate.current
    if (g.swapping) {
      g.pending = moment
      return
    }
    g.last = moment
    postToParent({ type: STAGE_SETTLED, moment })
  }, [])
  useEffect(() => () => holdRelease.current?.(), [])
  const [copyId, setCopyId] = useState<string | null>(null)
  const warmed = useRef<{ template: StageTemplate; project: ReturnType<typeof openStageCopy> } | null>(null)
  // 被精修站接手了的那份提前备好的副本（它的回包到时不能当成「没用上」关掉）
  const [takenWarm] = useState(() => new WeakSet<ReturnType<typeof openStageCopy>>())
  // 舞台还挂着没有：卸载之后才回来的副本当场关掉
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      // 舞台卸载（换故事 / 外层收起）：提前备好、还没被接手的那份关掉；接着引擎的那份由外层按报上去的 id 关
      const w = warmed.current
      warmed.current = null
      if (w && !takenWarm.has(w.project)) void w.project.then((o) => o.copy && closeStageCopy(o.copy), () => undefined)
    }
  }, [takenWarm])
  useEffect(() => {
    if (!cmd.warm || cmd.live || warmed.current?.template === cmd.warm) return
    const template = cmd.warm
    const id = window.setTimeout(() => {
      const prev = warmed.current
      const project = openStageCopy(template)
      warmed.current = { template, project }
      if (prev) void prev.project.then((o) => o.copy && closeStageCopy(o.copy), () => undefined)
      // 一开好就报给外层（还没进精修站也要报：用户可能在这一站就跳过引导 / 关掉页面）；回包到时这份已经被换掉了
      // （改选了别的画法），或舞台已经卸载，就当场关掉
      void project.then(
        (o) => {
          // 舞台已卸载：卸载时的清理已经替它挂了关闭
          if (!o.copy || !mounted.current) return
          if (warmed.current?.project !== project && !takenWarm.has(project)) closeStageCopy(o.copy)
          else trackCopy(o.copy)
        },
        () => {
          if (warmed.current?.project === project) warmed.current = null
        },
      )
    }, WARM_DELAY_MS)
    return () => window.clearTimeout(id)
  }, [cmd.warm, cmd.live])
  useEffect(() => {
    if (!cmd.live || !storyReady) {
      if (wasLive.current) {
        wasLive.current = false
        // 从真引擎退回快照：快照的图放好之前，画布上留着真引擎最后那一帧
        holdRelease.current?.()
        holdRelease.current = holdFigure(stagePanel()?.id, () => stagePanel()?.id)
        applied.current = null
        setReapply((n) => n + 1)
        // 再放一次：快照把当前画布换回快照里那一张时，数据临时标签按产品规则（换了画布就收起临时标签）会被收起一次；
        // 画布已一致之后再放，临时标签就留在激活状态（这时画面仍被换场盖着，看不到中间那一下）
        window.setTimeout(() => {
          applied.current = null
          setReapply((n) => n + 1)
        }, 80)
      }
      setLiveState('off')
      return
    }
    wasLive.current = true
    let alive = true
    const live = stageLive()
    setLiveState('opening')
    live.arming = true
    live.pj = null
    let restoreTransport: (() => void) | null = null
    // 出图站已经备好同一份模板的副本：直接用（「重来」之后 reset 变了，备好的那份已用过，重开一份新的）
    const pre = warmed.current?.template === cmd.live ? warmed.current.project : null
    if (pre) takenWarm.add(pre)
    warmed.current = null
    void (pre ?? openStageCopy(cmd.live))
      .then(({ project, copy }) => {
        live.arming = false
        if (!alive) {
          if (copy) closeStageCopy(copy)
          return
        }
        trackCopy(copy)
        // 「重来」换了新副本：旧的那份关掉
        if (liveCopy.current && liveCopy.current !== copy) closeStageCopy(liveCopy.current)
        liveCopy.current = copy
        setCopyId(copy)
        // 这份副本被关掉 / 回收了（之后的请求回 409 no_project）：立即静默退回离线，不等超时
        live.onLost = () => {
          if (alive) setLiveState('failed')
        }
        live.pj = project.id
        setCurrentProjectId(project.id)
        // 换成副本的真引擎：副本的图画出来之前，画布上留着快照里那一张（不露「双击即可编辑」的占位）
        holdRelease.current?.()
        holdRelease.current = holdFigure(stagePanel()?.id, () => stagePanel()?.id)
        // 换图源这一拍舞台在慢机器上会被占住几百毫秒（Windows 打包版 WebKit：钉住那一帧到摆好之间已经露出，头几帧是旧外框，#2712）：
        // 先收回外层此前收到的落定，等换源这一拍的活做完、钉住那一帧摆到新外框上，再重报一次，外层才露出
        const g = settleGate.current
        const settledMoment = momentRef.current
        const wasSettled = g.last === settledMoment
        g.swapping = true
        g.pending = null
        if (wasSettled) postToParent({ type: STAGE_SETTLED, moment: settledMoment, settled: false })
        useProjectStore.setState({ project: project as never, phase: 'open' })
        restoreTransport = setEngineTransport(null)
        setLiveState('ready')
        afterSwapPlaced(() => {
          g.swapping = false
          const due = wasSettled ? settledMoment : g.pending
          g.pending = null
          // 换源期间换了站：只报此刻的那一站；旧的那一刻外层已不再等
          if (due != null && due === momentRef.current) reportSettled(due)
        })
      })
      .catch(() => {
        live.arming = false
        if (alive) setLiveState('failed')
      })
    return () => {
      alive = false
      live.arming = false
      live.onLost = null
      live.pj = null
      // 离开这份副本 = 换项目：副本上在途 / 排着的渲染一并作废（换代 + abort），晚到的回包不落进之后放回的快照。
      // 舞台换源不走 `openProject`（没有 `clear()` 换代）；不作废的话，外层退回离线（6 s 退路先到点）之后那次 200 才回来，
      // 写进快照的渲染态，画布上那张图变成「双击即可编辑」的占位白框、一直不恢复（#2667）
      useRenderStore.getState().invalidateInflight()
      restoreTransport?.()
      setCurrentProjectId(null)
    }
  }, [cmd.live, cmd.reset, storyReady])

  // 接真引擎之后的导出站：在这份副本的真界面上做真动作（点「导出」只做一次）
  const done = useRef({ export: false })
  useEffect(() => {
    if (liveState !== 'ready') done.current = { export: false }
  }, [liveState, cmd.reset])
  useEffect(() => {
    if (liveState !== 'ready') return
    const m = cmd.moment
    const ui = useUiStore.getState()
    // 精修时留在内容框里的焦点放掉（选中与浮动格式条照快照版这几刻保留）
    const box = document.activeElement
    if (box instanceof HTMLElement && box.closest('[data-inspector-panel], [data-canvas-stage]')) box.blur()
    // 导出对话框之外的几刻（精修、助手、导出第一拍；从导出往回走）：对话框收起，右栏停在「属性」页签（精修就在这一页上）
    if (m !== 'I' && m !== 'J') {
      if (ui.exportOpen) ui.setExportOpen(false)
      if (ui.rightTab !== 'properties') ui.setRightTab('properties')
    }
    if (m === 'I' || m === 'J') {
      // 像用户那样点顶栏右上角那颗真「导出」按钮（对话框按它自己的动效打开）；按钮不在了才直接打开
      if (!ui.exportOpen) {
        const btn = document.querySelector<HTMLButtonElement>('[data-onboarding-anchor="export"]')
        if (btn) btn.click()
        else ui.setExportOpen(true)
      }
    }
    if (m === 'J' && !done.current.export) {
      // 对话框刚打开时「开始导出」还没就位 / 还在算可不可以导：每拍找一次，可点了就点
      let n = 0
      const id = window.setInterval(() => {
        const btn = document.querySelector<HTMLButtonElement>(EXPORT_START)
        if (btn && !btn.disabled && !done.current.export) {
          done.current.export = true
          btn.click()
        }
        if (done.current.export || ++n > 60) window.clearInterval(id)
      }, 250)
      return () => window.clearInterval(id)
    }
  }, [liveState, cmd.moment, cmd.finale])

  // 导出完成（结果行出现）后，像用户那样在预览框上方点「版面预览」（真按钮）：图放进期刊样张里。收尾沿用这一拍，不再换页签。
  // 结果行一出现就在同一拍点（MutationObserver，不再隔 150 ms 轮询）；切好之后再过一小段才向外报「导出完成」，
  // 左边的「继续」在这之前一直是禁用的，免得用户点得快时切页签和收尾的镜头撞在一起。点不成（按钮不在 / 一直禁用）约 2 s 后照常放行。
  useEffect(() => {
    previewDoneAt = 0
    if (cmd.moment !== 'J') return
    let resultAt = 0
    let timer = 0
    const settle = () => {
      if (previewDoneAt) return
      previewDoneAt = performance.now()
    }
    const tick = () => {
      if (!document.querySelector(EXPORT_RESULT)) return
      if (!resultAt) {
        resultAt = performance.now()
        timer = window.setTimeout(settle, 2000)
      }
      if (isLayoutPreviewOn()) return settle()
      const btn = findLayoutPreviewButton()
      if (btn && !btn.disabled) btn.click()
    }
    const mo = new MutationObserver(tick)
    mo.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-export-preview-mode', 'disabled'] })
    tick()
    return () => {
      mo.disconnect()
      window.clearTimeout(timer)
    }
  }, [cmd.moment, loaded])

  // 助手那一站起：读一次用户此刻真的 AI 连接状态（只读），之后每次放快照都换回它；连接 AI 那一站连上了也跟着更新
  useEffect(() => {
    if (!cmd.realCaps) return
    const live = stageLive()
    live.caps = true
    void refreshCaps().then(() => {
      realCaps.current = useAiStore.getState().caps
    })
    return () => {
      live.caps = false
    }
  }, [cmd.realCaps, cmd.capsRev])


  useEffect(() => {
    const root = document.documentElement
    root.dataset.stageFocus = cmd.focus
    root.dataset.stagePressing = cmd.pressing ? '1' : '0'
    root.dataset.stageInteractive = cmd.interactive ? '1' : '0'
    root.dataset.stageMoment = cmd.moment
  }, [cmd.focus, cmd.pressing, cmd.interactive, cmd.moment])

  // 能动手的那一站：压淡的部分标 inert（读屏 / Tab 不进，外观不变；见 `dimInert.ts`）。根属性先写好（上一个 effect），这里再按它重算
  useEffect(() => watchDimInert(document, cmd.interactive), [cmd.focus, cmd.pressing, cmd.interactive, cmd.moment])

  // 舞台这扇窗本身不许滚：真组件里的 scrollIntoView / 聚焦会把外层容器（文档、#root、舞台根）滚走一截，画框上缘就把顶栏、
  // 左轨切掉（用户截图里「项目」只剩半个字）。外层容器一旦被滚动就立刻归零；面板内部自己的滚动不受影响
  useEffect(() => {
    const roots = () => [document.scrollingElement, document.getElementById('root'), document.querySelector('[data-stage-root]')].filter(Boolean) as Element[]
    const reset = (e: Event) => {
      const t = e.target === document ? document.scrollingElement : (e.target as Element | null)
      if (t && roots().includes(t) && (t.scrollTop !== 0 || t.scrollLeft !== 0)) {
        t.scrollTop = 0
        t.scrollLeft = 0
      }
    }
    document.addEventListener('scroll', reset, true)
    return () => document.removeEventListener('scroll', reset, true)
  }, [])

  // 外层不再要接引擎：报一条空进度，外层据此清掉上一条路的进度（见 `liveReport.ts`）
  const reporting = cmd.interactive || cmd.live != null
  useLiveOffNotice(cmd.live, reporting)

  // 第一帧画完再告诉外面：外面等它才淡入，用户看不到任何加载过程
  useEffect(() => {
    const id = requestAnimationFrame(() => requestAnimationFrame(() => postToParent({ type: STAGE_READY })))
    return () => cancelAnimationFrame(id)
  }, [])

  return (
    <div data-stage-root className="flex h-full flex-col overflow-hidden bg-bg text-ink">
      <WorkspaceFrame />
      {/* 工作台外面那两个对话框（「连接 AI」与导出）：真工作台里它们挂在 WorkspaceFrame 之外，这里同样挂上，开合由快照里的状态决定 */}
      <ConnectAiHost />
      <ExportDialog />
      <FileMarker />
      <Indicator target={cmd.target} pressing={cmd.pressing} />
      <RectReporter />
      {reporting && <ProgressReporter live={reportedLive(cmd.live, liveState)} copy={copyId} />}
      {liveState === 'ready' && <LiveEngine />}
    </div>
  )
}

/** 抽屉清单里那一行数据文件没有稳定锚点：按文件名找到它所在的行，挂一个舞台自己的标记（不改组件） */
function FileMarker() {
  useEffect(() => {
    const mark = () => {
      const drawer = document.querySelector('[data-left-drawer]')
      if (!drawer) return
      drawer.querySelectorAll('[data-stage-file]').forEach((el) => el.removeAttribute('data-stage-file'))
      const name = [...drawer.querySelectorAll<HTMLElement>('*')].find((el) => el.childElementCount === 0 && el.textContent?.trim() === 'kinetics.csv')
      const row = name?.closest<HTMLElement>('[role="treeitem"], [role="option"], button, li')
      row?.setAttribute('data-stage-file', '')
    }
    mark()
    const mo = new MutationObserver(mark)
    mo.observe(document.body, { childList: true, subtree: true })
    return () => mo.disconnect()
  }, [])
  return null
}

/** 安静的琥珀色指示：一圈细线落在目标的真实位置上；换目标时滑过去（不闪、不跳） */
function Indicator({ target, pressing }: { target: StageTarget; pressing: boolean }) {
  // 位置不走 React state、也不带位置过渡：每帧（requestAnimationFrame）读目标的真矩形直接写到样式上，
  // 目标被拖动、重画变宽时圈当帧贴合。只有「换指示目标」时留一段 420ms 的移动（data-moving）。
  // 用户在圈里按下（开始拖 / 点这个元素）：圈 120ms 淡出——他已经找到目标，真组件自己的选中框与对齐线在画面里；
  // 松手后目标还在（这一步还没做完）再淡入到新位置，做完了外面会把目标清掉，圈不再出现。
  const ref = useRef<HTMLDivElement>(null)
  const held = useRef(false)
  const hadPlace = useRef(false)
  const pad = pressing ? 2 : 5
  const padRef = useRef(pad)
  padRef.current = pad
  useEffect(() => {
    if (!target) {
      hadPlace.current = false
      return
    }
    let raf = 0
    let first = true
    let movingTimer = 0
    let releasedAt = 0
    const el0 = ref.current
    // 换了目标就是新的一步：上一步按下时的淡出不带过来
    held.current = false
    if (el0) delete el0.dataset.held
    if (el0) {
      // 换目标：只有这一次带移动过渡（首次出现走入场动画，不需要）
      el0.dataset.moving = '1'
      movingTimer = window.setTimeout(() => {
        if (ref.current) delete ref.current.dataset.moving
      }, 440)
    }
    const place = () => {
      const r = findTarget(target)?.getBoundingClientRect()
      const box = ref.current
      // 目标此刻不在（例如对话框还没打开）：圈先藏着，目标一出现的那一帧就贴上去显示
      const found = !!r && r.width > 0
      if (box) {
        if (found) {
          const p = padRef.current
          box.style.left = `${r.left - p}px`
          box.style.top = `${r.top - p}px`
          box.style.width = `${r.width + p * 2}px`
          box.style.height = `${r.height + p * 2}px`
        }
        box.style.visibility = found ? '' : 'hidden'
        // 第一次找到目标的位置不从上一个目标滑过来（上一个目标可能早已不在画面里）
        if (found && first) {
          first = false
          if (!hadPlace.current) delete box.dataset.moving
          hadPlace.current = true
        }
      }
      // 松手后等这次改动画完（真引擎重画中不再出现）再淡入：做完了的话，外面在画完那一刻就把目标清掉，圈不会先闪回来
      if (releasedAt && performance.now() - releasedAt > 300) {
        const rendering = Object.values(useRenderStore.getState().byKey).some((x) => x?.status === 'rendering')
        if (!rendering) {
          releasedAt = 0
          if (ref.current) delete ref.current.dataset.held
        }
      }
      raf = requestAnimationFrame(place)
    }
    place()
    const inRing = (e: PointerEvent) => {
      const b = ref.current?.getBoundingClientRect()
      return !!b && e.clientX >= b.left && e.clientX <= b.right && e.clientY >= b.top && e.clientY <= b.bottom
    }
    const down = (e: PointerEvent) => {
      if (!inRing(e) || !ref.current) return
      held.current = true
      ref.current.dataset.held = '1'
    }
    const up = () => {
      if (!held.current) return
      held.current = false
      releasedAt = performance.now()
    }
    window.addEventListener('pointerdown', down, true)
    window.addEventListener('pointerup', up, true)
    window.addEventListener('pointercancel', up, true)
    return () => {
      cancelAnimationFrame(raf)
      window.clearTimeout(movingTimer)
      window.removeEventListener('pointerdown', down, true)
      window.removeEventListener('pointerup', up, true)
      window.removeEventListener('pointercancel', up, true)
    }
  }, [target])
  if (!target) return null
  return (
    <div
      ref={ref}
      aria-hidden
      data-stage-indicator=""
      data-pressing={pressing ? '1' : '0'}
      className="pointer-events-none fixed z-onboarding rounded-lg border-2 border-warn"
      style={{ visibility: 'hidden' }}
    />
  )
}

/** 把镜头要用的几块位置报给外面（变了才报）：外面据此把镜头对准这一站要用的那一块 */
function RectReporter() {
  useEffect(() => {
    let raf = 0
    let last = ''
    const tick = () => {
      const out: StageRects = {}
      for (const [k, sel] of Object.entries(RECT_SELECTOR) as [keyof StageRects, string][]) {
        const el = document.querySelector<HTMLElement>(sel)
        // 指示圈落定之前是 visibility: hidden（还没量到目标），这时不报它的位置
        if (el?.style.visibility === 'hidden') continue
        const r = el?.getBoundingClientRect()
        if (r && r.width > 0) out[k] = { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) }
      }
      const json = JSON.stringify(out)
      if (json !== last) {
        last = json
        postToParent({ type: STAGE_RECTS, rects: out })
      }
      raf = requestAnimationFrame(tick)
    }
    tick()
    return () => cancelAnimationFrame(raf)
  }, [])
  return null
}

/** 导出站切到「版面预览」完成的时刻（0 = 还没切好）；之后再等这么久才报「导出完成」 */
let previewDoneAt = 0
const PREVIEW_SETTLE_MS = 450

/** 用户亲手操作时把进展报给外面（变了才报）：外面据此换左边那句话、决定主按钮能不能按 */
function ProgressReporter({ live, copy }: { live: StageLiveState; copy: string | null }) {
  useEffect(() => {
    let last = ''
    // 卸载 / 换一轮之后，还排着的那几次上报（`queueMicrotask`、订阅回调）不再发：不然会在外层收到新状态之后又报一次旧的
    let alive = true
    // 最近一次画好（status = ready 且 rev 变了）的时刻：真检查要在这之后跑完一轮，结论才算这张图的
    const report = () => {
      if (!alive) return
      const doc = useDocumentStore.getState().doc
      const texts = doc.objects
        .filter((o) => o.type === 'text')
        .map((o) => {
          // 存储是 LaTeX 子集（`textFormat: 'latex'`）：报给外面的是用户看到的那串字（按同一个解析器还原）
          const t = o as { text?: string; textFormat?: Parameters<typeof parseRuns>[1] }
          return { id: o.id, text: parseRuns(t.text ?? '', t.textFormat).map((r) => r.text).join('') }
        })
      const panel = doc.objects.find((o) => o.type === 'panel') as { fileId: string; overrides?: { gid: string; prop: string; value: unknown }[] } | undefined
      const rs = useRenderStore.getState()
      const key = panel ? rs.latest[panel.fileId] : undefined
      const r = key ? rs.byKey[key] : undefined
      const ov = panel?.overrides ?? []
      const ylabel = ov.find((x) => x.gid === 'axes_0.ylabel' && x.prop === 'text')?.value
      const msg: StageProgress = {
        type: STAGE_PROGRESS,
        tool: useUiStore.getState().tool,
        texts,
        live,
        copy,
        render: r ? { status: r.status, error: r.error != null, rev: r.rev } : null,
        selected: useUiStore.getState().selectedGids,
        issues: useValidationStore.getState().issues.map((x) => ({ rule: x.ruleCode, gid: x.objectRef.gid })),
        // 图内文字存成 mathtext：报给外面的是用户看到的那串字（同一个解析器还原，`\$` 不会原样露出来）
        ylabel: typeof ylabel === 'string' ? figureTextCodec.parse(ylabel).map((r) => r.text).join('') : null,
        legendMoved: ov.some((x) => x.gid === 'axes_0.legend'),
        // 「导出完成」= 结果行在 + 已切到「版面预览」并停了一小段（镜头跟上），见上面 moment J 那段
        exported: document.querySelector(EXPORT_RESULT) != null && previewDoneAt > 0 && performance.now() - previewDoneAt >= PREVIEW_SETTLE_MS,
        elementEdit: document.querySelector('[data-exit-element-edit]') != null,
        // 图一变（画好一张新的），统一检查同步排上一轮（queued）；排着或正在跑时 issues 还是上一张图的结论
        checked: !useValidationStore.getState().queued && !useValidationStore.getState().running,
      }
      const json = JSON.stringify(msg)
      if (json === last) return
      last = json
      postToParent(msg)
    }
    report()
    // 渲染结果变了：等同一轮里别的订阅者（统一检查据此排上一轮）都跑完再报，不然会按「还没排上检查」报出旧结论
    const subs = [useDocumentStore.subscribe(report), useUiStore.subscribe(report), useRenderStore.subscribe(() => queueMicrotask(report)), useValidationStore.subscribe(report)]
    const poll = window.setInterval(report, 400)
    return () => {
      alive = false
      subs.forEach((u) => u())
      window.clearInterval(poll)
    }
  }, [live, copy])
  return null
}

/**
 * 换图源之后：等换源这一拍的渲染提交（两帧）、把钉住的那一帧同步摆到原图此刻的外框上，再隔一帧回调（由它决定要不要重报「落定」）。
 * 兜底：`RESETTLE_MAX_MS` 内一定会回调（宁可早露出，也不让外层一直遮着；外层自己另有 `SWAP_MAX_MS` 上限）
 */
export const RESETTLE_MAX_MS = 1200
function afterSwapPlaced(then: () => void): void {
  let done = false
  const post = () => {
    if (done) return
    done = true
    replaceFigureHolds()
    then()
  }
  window.setTimeout(post, RESETTLE_MAX_MS)
  requestAnimationFrame(() =>
    requestAnimationFrame(() => {
      replaceFigureHolds()
      requestAnimationFrame(post)
    }),
  )
}

/** 示例副本里那张图（舞台只有一张） */
function stagePanel(): PanelObject | null {
  return useDocumentStore.getState().doc.objects.find((o): o is PanelObject => o.type === 'panel') ?? null
}

/**
 * 精修那一站的真引擎：与真工作台同一组同步器——文档变了就向后端要权威渲染（`useEngineDocumentSync` + `EngineRenderSync`）、
 * 打开时预热渲染会话（`PrewarmSync`）、统一检查（`startValidation`，「做完」的判据就是它不再报那一条）；
 * ⌘Z / ⇧⌘Z 走真产品的撤销 / 重做（只这一个快捷键，别的工作台快捷键不挂）。
 */
function LiveEngine() {
  useEngineDocumentSync()
  useEffect(() => startValidation(), [])
  // 副本是新复制出来的：运行时图的缓存还没物化（`/api/runtime/preview` 回 404 cache_missing），画布上只有「双击即可编辑」的占位，
  // 产品对用户自己的脚本按约定不自动跑。随包示例是我们自己的脚本：接上引擎就立刻画一次，精修一站一进来就是真图
  useEffect(() => {
    const p = stagePanel()
    if (p) requestRender(p, true)
  }, [])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== 'z') return
      const t = e.target as HTMLElement | null
      if (t?.closest('input, textarea, [contenteditable="true"]')) return
      e.preventDefault()
      runUndoRedo(e.shiftKey)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  return (
    <>
      <EngineRenderSync />
      <PrewarmSync />
    </>
  )
}
