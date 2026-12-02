import { useEffect, useLayoutEffect, useRef, useState } from 'react'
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
import { prefersReducedMotion } from '@/lib/motion'
import { figureTextCodec } from '@/lib/richEditor'
import { parseRuns } from '@/lib/richText'
import { setCurrentProjectId } from '@/lib/session'
import { useProjectStore } from '@/store/projectStore'
import { useRenderStore } from '@/store/renderStore'
import { startValidation, useValidationStore } from '@/store/validationStore'
import { createStageExample, exampleKey, showStageExample, type StageExample } from './example'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import { useViewportStore } from '@/store/viewportStore'
import { fitStageNow } from '@/store/zoomToSelection'
import { applyMoment, candidateIdFor, loadStory, STORY_MOMENTS } from './seed'
import { stageLive } from './isolation'
import {
  commandFrom,
  postToParent,
  STAGE_PROGRESS,
  STAGE_READY,
  STAGE_RECTS,
  STAGE_SETTLED,
  type DemoPhase,
  type Moment,
  type StageCommand,
  type StageLiveState,
  type StageProgress,
  type StageRects,
  type StageTarget,
  type SuggestState,
} from './protocol'

/**
 * 新手引导右侧舞台里的那一扇窗：**真工作台本身**（`WorkspaceFrame`），喂从真工作台抓下来、脱了敏的 store 状态（`fixtures/`），
 * 出口由隔离层接管（`isolation.ts`）。精修、助手、导出三站对随包示例的副本跑真引擎（ADR 0229 §3a）。
 *
 * 外层（引导的舞台画框）只发一种消息（`protocol.ts` 的 `StageCommand`）：此刻是哪个时刻、预览哪一张、哪一块压淡、指示落在哪里。
 * 这里对真组件只做四件事：换 store 状态（真动作 `selectPreview` 换预览）、按区域压淡（`stage.css`）、在目标的真实位置上画一圈指示、
 * 在接引擎的几站上做真界面上的动作（像用户那样点真按钮）。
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
}

/** 指示落点：选择器，或「在某块里、文字是这一句的按钮」（真组件里没有稳定锚点的几颗按钮，按界面原文找，不改组件） */
const TARGET_SELECTOR: Record<Exclude<StageTarget, null>, string | { within: string; text: string | RegExp }> = {
  'rail-data': '[data-rail="data"]',
  'rail-assets': '[data-rail="assets"]',
  'drawer-file': '[data-left-drawer] [data-stage-file]',
  candidate: '[data-candidate-switch] [aria-checked="true"]',
  create: '[data-candidate-create]',
  content: '[data-inspector-panel] [contenteditable="true"]',
  'prep-run': { within: '[data-prep-card]', text: '打开并运行' },
  'legend-0': '[data-inspector-panel] button[aria-label="右下"]',
  'legend-1': '[data-inspector-panel] button[aria-label="下中"]',
  'card-apply': { within: '[data-inspector-panel]', text: /^改这/ },
  'export-run': { within: '[role="dialog"]', text: /^开始导出/ },
  'tool-text': '[data-canvas-toolbar] [data-tool="text"]',
  'tool-select': '[data-canvas-toolbar] [data-tool="select"]',
  'export-button': '[data-onboarding-anchor="export"]',
  figure: '[data-canvas-stage] [data-object-id]',
  'text-field': '[data-inspector-panel] [data-text-content]',
  ylabel: '[data-canvas-stage] g[id="axes_0.ylabel"]',
  legend: '[data-canvas-stage] g[id="axes_0.legend"]',
  // 助手站演示：输入框
  'ai-input': '[data-ai-input]',
  // 两条坐标轴标题各一个圈：主圈在纵轴标题，第二个圈（FollowRing）跟着横轴标题——合成一个大框会把整张图都圈进去
  'axis-titles': '[data-canvas-stage] g[id="axes_0.ylabel"]',
}

type Measurable = { getBoundingClientRect(): DOMRect }
function findTarget(t: Exclude<StageTarget, null>): Measurable | null {
  const sel = TARGET_SELECTOR[t]
  if (typeof sel === 'string') return document.querySelector(sel)
  const host = document.querySelector(sel.within)
  if (!host) return null
  return (
    [...host.querySelectorAll('button')].find((b) => {
      const text = b.textContent?.trim() ?? ''
      return typeof sel.text === 'string' ? text === sel.text : sel.text.test(text)
    }) ?? null
  )
}

export function StageApp({ initial }: { initial: StageCommand }) {
  const [cmd, setCmd] = useState<StageCommand>(initial)
  const applied = useRef<string | null>(null)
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
  const canvasMoment = story != null && (!['S0', 'H', 'I', 'J'].includes(cmd.moment) || cmd.finale)
  // 接真引擎时（精修起直到收尾）只放一次那一站的起点快照（数据路 C / 脚本路 S1），之后几站不再放快照：
  // 文档、渲染、检查都是这份副本的真状态，换站只做真界面上的动作（`LiveStations`）
  const liveBase: Moment | null = cmd.live ? (cmd.live === 'script' ? 'S1' : 'C') : null
  useLayoutEffect(() => {
    // 收尾也算一刻（从收尾退回导出时，导出对话框按快照重新放回来）
    const key = liveBase ? `live|${liveBase}|${cmd.reset}` : `${cmd.moment}|${story ?? ''}|${cmd.reset}|${cmd.finale ? 'f' : ''}`
    if (story && loaded !== story) return
    if (applied.current !== key) {
      applyMoment(liveBase ?? cmd.moment, story)
      // 快照里的 AI 连接状态是新用户的；助手那一站起换回用户此刻真的连接状态（已读到的话当帧就换，不闪）
      if (cmd.realCaps && realCaps.current) useAiStore.setState({ caps: realCaps.current })
      // 画布按舞台这扇窗重新取景（与「适应」同一个动作）：快照是在另一个窗口高度下抓的
      if (story) fitStageNow()
      // 点中纵轴标题 / 图例都是在元素树里点的：焦点在树上，右栏不抢焦点、不出浮动格式条。舞台里没有那次点击，
      // 右栏会按「选中即可打字」把焦点放进内容框——这里和抓取时一样让它失焦，格式条收起；之后选中仍是文字的几刻同理
      if (story && ['D', 'E', 'F', 'G', 'S2', 'S3'].includes(cmd.moment))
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
      requestAnimationFrame(() => requestAnimationFrame(() => postToParent({ type: STAGE_SETTLED, moment: m })))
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

  // 精修：把画布上那张图平移（必要时缩小）进镜头里画布那一段，贴着右栏；和用户拖动 / 缩放画布是同一组动作
  useLayoutEffect(() => {
    if (!canvasMoment || loaded !== story || cmd.refineLeft == null) return
    // 取景（适应）可能在之后的几帧才按视口尺寸落定：这几帧里一直对齐，直到图停在框里（已在框里就什么都不做）
    let n = 0
    let id = 0
    const tick = () => {
      placeFigure(cmd.refineLeft!)
      // 摆了约半秒（图已到位）就告诉外面这一刻落定了：换视口时外面一直盖着旧画面，等到这时才淡入新画面
      if (n === 30) postToParent({ type: STAGE_SETTLED, moment: cmd.moment })
      if (++n < 90) id = requestAnimationFrame(tick) // 约 1.5 s：镜头与窗口宽度的过渡（620ms）走完之后再落定一次
    }
    id = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(id)
  }, [canvasMoment, loaded, story, cmd.moment, cmd.refineLeft, cmd.reset, cmd.finale, liveState])

  // 精修那一站接真引擎：建一份随包示例的临时副本并打开（只这一站、只这份副本放行引擎请求），快照里的项目换成这份副本。
  // 离开这一站 / 「重来」：放行收回、引擎出口换回不出门的那一份，下一次进来重建副本
  const storyReady = loaded != null
  useEffect(() => {
    if (!cmd.live || !storyReady) {
      if (wasLive.current) {
        wasLive.current = false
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
    void fetch('/api/onboarding-stage/open', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ template: cmd.live }) })
      .then(async (r) => {
        live.arming = false
        if (!alive) return
        if (!r.ok) throw new Error(`open ${r.status}`)
        const { project } = (await r.json()) as { project: { id: string } }
        if (!alive) return
        live.pj = project.id
        setCurrentProjectId(project.id)
        useProjectStore.setState({ project: project as never, phase: 'open' })
        restoreTransport = setEngineTransport(null)
        setLiveState('ready')
      })
      .catch(() => {
        live.arming = false
        if (alive) setLiveState('failed')
      })
    return () => {
      alive = false
      live.arming = false
      live.pj = null
      restoreTransport?.()
      setCurrentProjectId(null)
    }
  }, [cmd.live, cmd.reset, storyReady])

  // 接真引擎之后的几站（助手 / 连接 AI / 导出）：在这份副本的真界面上做真动作，每样只做一次
  const [liveFlags, setLiveFlags] = useState<LiveFlags>(NO_FLAGS)
  const done = useRef({ suggest: false, apply: false, export: false })
  useEffect(() => {
    if (liveState !== 'ready') {
      done.current = { suggest: false, apply: false, export: false }
      setLiveFlags(NO_FLAGS)
    }
  }, [liveState, cmd.reset])
  useEffect(() => {
    if (liveState !== 'ready') return
    const m = cmd.moment
    const ui = useUiStore.getState()
    // 精修时留在内容框里的焦点放掉（选中与浮动格式条照快照版这几刻保留）
    const box = document.activeElement
    if (box instanceof HTMLElement && box.closest('[data-inspector-panel], [data-canvas-stage]')) box.blur()
    // 从助手退回精修：右栏回到「属性」页签（往前走时精修就在这一页上），对话框收起
    if (!['F', 'G', 'H', 'I', 'J'].includes(m)) {
      if (ui.exportOpen) ui.setExportOpen(false)
      if (ui.rightTab !== 'properties') ui.setRightTab('properties')
    }
    if (m === 'F' || m === 'G') {
      if (ui.exportOpen) ui.setExportOpen(false)
      if (ui.rightTab !== 'assistant') ui.setRightTab('assistant')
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
        const btn = document.querySelector<HTMLButtonElement>('[data-export-start]')
        if (btn && !btn.disabled && !done.current.export) {
          done.current.export = true
          btn.click()
        }
        if (done.current.export || ++n > 60) window.clearInterval(id)
      }, 250)
      return () => window.clearInterval(id)
    }
  }, [liveState, cmd.moment, cmd.finale])

  // 助手站右边的示例演示（你说一句，它来改）：在真组件上播一遍，停在结果上。
  // 接真引擎时：输入框里打出一句示例指令 → 清空（像发出去了）→ 后端对副本出一份写死的示例方案（不经模型）、真窗口的方案发现
  // 把它读成卡 → 在卡上点「改这 1 项」→ 真引擎重画。没接引擎（快照版）时：打字 → 卡出现（快照 F）→ 改好的图（快照 G）。
  // 重播：先在已改好的卡上点「撤销」（真按钮），再播一遍
  const [demoPhase, setDemoPhaseState] = useState<DemoPhase>('idle')
  // 上报用的是同步记下的这一份：店里的变化（点「改这 1 项」）会在 React 重渲染之前就触发上报，读 state 会报出上一拍
  const setDemoPhase = (v: DemoPhase) => {
    demoPhaseNow = v
    setDemoPhaseState(v)
  }
  // 演示进行中指示圈落在哪（依次：输入框 → 方案卡上的「改这 1 项」→ 图上被改的那处），优先于外面给的指示
  const [demoTarget, setDemoTarget] = useState<StageTarget>(null)
  const demoRun = useRef(0)
  // 每个「演示号 + 播法（接引擎 / 快照）」只播一次：进出这一站、引擎状态变化都不会再起一份方案；
  // 接引擎那一遍播不成（方案出不来）外面会退回快照，播法变了，这一号会按快照版再播一遍——不会静默跳过
  const demoPlayed = useRef('')
  const live = liveState === 'ready'
  // 接引擎时副本迟迟没开好（或开失败）：最多等 4 s，这一遍按快照版播，不让左边那句「右侧为一段示例」悬空
  const [liveSlow, setLiveSlow] = useState(false)
  useEffect(() => {
    setLiveSlow(false)
    if (cmd.moment !== 'F' || !cmd.live || live) return
    const id = window.setTimeout(() => setLiveSlow(true), 4000)
    return () => window.clearTimeout(id)
  }, [cmd.moment, cmd.live, live])
  const snapDemo = !cmd.live || liveState === 'failed' || liveSlow
  const canDemo = cmd.moment === 'F' && (live || (snapDemo && loaded === story))
  const demoKey = `${cmd.demo}|${live ? 'live' : 'snap'}`
  // 精修做完那一刻外面就让这里先把示例方案备好（出方案要跑一遍真引擎，进了助手站再请，中间会空等好几秒）
  const prefetched = useRef<{ key: string; plan: Promise<StageExample> } | null>(null)
  useEffect(() => {
    if (!cmd.prefetch || !live) return
    const key = exampleKey()
    if (!key || prefetched.current?.key === key) return
    const plan = createStageExample()
    plan.catch(() => {
      if (prefetched.current?.plan === plan) prefetched.current = null
    })
    prefetched.current = { key, plan }
  }, [cmd.prefetch, live])
  useEffect(() => {
    if (!cmd.demo || !canDemo || demoPlayed.current === demoKey) return
    demoPlayed.current = demoKey
    // 一开播就离开「播完」：外面的「重播示例」随即收起，不会在撤销上一遍的那一拍里被再点一次
    setDemoPhase('typing')
    const run = ++demoRun.current
    const alive = () => demoRun.current === run
    const reduce = prefersReducedMotion()
    const wait = (ms: number) => new Promise<void>((ok) => window.setTimeout(ok, reduce ? 0 : ms))
    const root = document.documentElement
    const useLive = live
    void (async () => {
      const ui = useUiStore.getState()
      if (ui.exportOpen) ui.setExportOpen(false)
      if (ui.rightTab !== 'assistant') ui.setRightTab('assistant')
      // 重播 / 再次进站：撤掉上一遍改的
      const undo = findButton('[data-change-plan-card="suggestion-done"]', '撤销')
      if (undo) {
        undo.click()
        await wait(900)
      }
      // 上一遍留下的卡（撤销后对不上原图的、没采用的）一并收起：助手栏里只留这一遍的结果
      for (const label of ['收起', '先不改']) {
        document.querySelectorAll<HTMLElement>('[data-change-plan-card]').forEach((card) => {
          ;[...card.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent?.trim() === label)?.click()
        })
      }
      if (!useLive) applyMoment('F', story)
      // 方案先请着（精修做完时备好的那份对得上就直接用），打字慢、出方案快慢不定，谁后到等谁；失败自动再请一次
      const ask = (): Promise<StageExample> => {
        const key = exampleKey()
        const pre = prefetched.current
        prefetched.current = null
        return pre && pre.key === key ? pre.plan : createStageExample()
      }
      let plan = useLive ? ask() : null
      plan?.catch(() => undefined)
      // 第 0 拍：进站先停一下，让人读完左边那句话；方案还没出来就在输入框上停着等一会儿（最多约 4 s），
      // 让打字 → 出卡 → 改图连成一气，等待尽量落在开头，而不是打完字之后右边长时间什么都不发生
      setDemoTarget('ai-input')
      await wait(900)
      if (plan) {
        let ready = false
        plan.then(
          () => (ready = true),
          () => (ready = true),
        )
        for (let i = 0; i < 20 && !ready && alive(); i++) await wait(150)
      }
      if (!alive()) return
      // 第 1 拍：在助手输入框里打出一句要求（看得清的速度）
      setDemoPhase('typing')
      root.dataset.stageDemo = 'typing'
      setDemoTarget('ai-input')
      await typeInto(DEMO_INSTRUCTION, reduce, alive, 95)
      await wait(800)
      if (!alive()) return
      typeInto('', true, alive)
      setDemoPhase('thinking')
      setDemoTarget(null)
      let info: StageExample | null = null
      if (plan) {
        try {
          info = await plan
          await showSuggestion(info)
        } catch {
          try {
            if (!alive()) return
            plan = createStageExample()
            info = await plan
            await showSuggestion(info)
          } catch {
            // 两次都出不来：报给外面，外面退回快照；播法一变，这一号按快照版重播
            if (alive()) setLiveFlags((f) => ({ ...f, suggest: 'failed' }))
            delete root.dataset.stageDemo
            return
          }
        }
      } else await wait(700)
      if (!alive()) return
      delete root.dataset.stageDemo
      if (useLive) setLiveFlags((f) => ({ ...f, suggest: 'ready', todo: info?.todo ?? null }))
      // 第 2 拍：方案卡出来，圈落在「改这 1 项」上停一拍
      setDemoPhase('card')
      setDemoTarget('card-apply')
      await wait(2000)
      if (!alive()) return
      // 第 3 拍：点「改这 1 项」，图重画
      setDemoPhase('applying')
      setDemoTarget(null)
      if (useLive) {
        findButton('[data-inspector-panel]', /^改这/)?.click()
        await wait(600)
        for (let i = 0; i < 40 && alive(); i++) {
          if (!Object.values(useRenderStore.getState().byKey).some((x) => x?.status === 'rendering')) break
          await wait(150)
        }
      } else {
        applyMoment('G', story)
        await wait(600)
      }
      if (!alive()) return
      // 第 4 拍：圈在图上被改的那处停一拍（示例改的是坐标轴标题；万一挑中的是别的一条，就圈整张图）
      setDemoTarget(!info?.todo || /标题/.test(info.todo) ? 'axis-titles' : 'figure')
      await wait(1700)
      if (!alive()) return
      setDemoTarget(null)
      setDemoPhase('done')
    })()
    return () => {
      demoRun.current++
      setDemoTarget(null)
      delete root.dataset.stageDemo
    }
  }, [cmd.demo, canDemo, demoKey]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!cmd.demo) setDemoPhase('idle')
  }, [cmd.demo])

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
      const box = document.querySelector('[data-export-preview-mode]')
      if (!document.querySelector('[data-export-result]')) return
      if (!resultAt) {
        resultAt = performance.now()
        timer = window.setTimeout(settle, 2000)
      }
      if (box?.getAttribute('data-export-preview-mode') === 'manuscript') return settle()
      const btn = [...(box?.querySelectorAll<HTMLButtonElement>('button') ?? [])].find((b) => b.textContent?.trim() === '版面预览')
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
      <Indicator target={demoTarget ?? cmd.target} pressing={cmd.pressing} />
      {(demoTarget ?? cmd.target) === 'axis-titles' && <FollowRing selector='[data-canvas-stage] g[id="axes_0.xlabel"]' />}
      <RectReporter />
      {(cmd.interactive || cmd.live || cmd.demo > 0) && <ProgressReporter live={liveState} flags={liveFlags} demoPhase={demoPhase} />}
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

/** 跟着某个元素的第二个指示圈（与主圈同一外观；每帧贴目标，目标不在就藏着） */
function FollowRing({ selector }: { selector: string }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let raf = 0
    const place = () => {
      const r = document.querySelector(selector)?.getBoundingClientRect()
      const box = ref.current
      if (box) {
        const found = !!r && r.width > 0
        if (found) {
          box.style.left = `${r.left - 5}px`
          box.style.top = `${r.top - 5}px`
          box.style.width = `${r.width + 10}px`
          box.style.height = `${r.height + 10}px`
        }
        box.style.visibility = found ? '' : 'hidden'
      }
      raf = requestAnimationFrame(place)
    }
    place()
    return () => cancelAnimationFrame(raf)
  }, [selector])
  return <div ref={ref} aria-hidden data-stage-indicator="" data-ring-follow="" className="pointer-events-none fixed z-onboarding rounded-lg border-2 border-warn" style={{ visibility: 'hidden' }} />
}

/** 把镜头要用的几块位置报给外面（变了才报）：外面据此把镜头对准这一站要用的那一块 */
function RectReporter() {
  useEffect(() => {
    let raf = 0
    let last = ''
    const tick = () => {
      const out: StageRects = {}
      for (const [k, sel] of Object.entries(RECT_SELECTOR) as [keyof StageRects, string][]) {
        const r = document.querySelector(sel)?.getBoundingClientRect()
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

/** 让画布上那张图（连同贴在选中元素旁边的那条浮动工具条）落在 [left + 28, 右栏左边界 − 28] 里、贴右、竖直居中
 * （只用视口的平移与缩放，和用户拖动 / 缩放画布一样） */
function placeFigure(left: number) {
  const stage = document.querySelector('[data-canvas-stage]')?.getBoundingClientRect()
  const insp = document.querySelector('[data-inspector-panel]')?.getBoundingClientRect()
  const panel = () => {
    const r = document.querySelector('[data-canvas-stage] [data-object-id]')?.getBoundingClientRect()
    return r && r.width > 0 ? r : null
  }
  if (!stage || !insp) return
  const boxL = left + 28
  const boxR = insp.left - 28
  const vp = useViewportStore.getState()
  let p = panel()
  if (!p) return
  // 精修到收尾每一刻同一个倍率、同一个位置（换站时图不缩放抖动）：只按这张图自己的外框算，不随浮动格式条有没有、宽窄变。
  // 图宽取框宽的 82%，大屏上不超过 720（画布很宽时图不被放得过大），在框里水平居中、垂直居中
  const want = Math.min((boxR - boxL - 40) * 0.82, 720)
  if (Math.abs(p.width - want) > 1) vp.zoomAt(want / p.width, p.left + p.width / 2 - stage.left, p.top + p.height / 2 - stage.top)
  p = panel()
  if (!p) return
  const dx = (boxL + boxR) / 2 - (p.left + p.width / 2)
  const dy = stage.top + stage.height / 2 - (p.top + p.height / 2)
  if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5) vp.panBy(dx, dy)
}

/** 演示此刻在哪一拍（同步记下，上报读它） */
let demoPhaseNow: DemoPhase = 'idle'

/** 导出站切到「版面预览」完成的时刻（0 = 还没切好）；之后再等这么久才报「导出完成」 */
let previewDoneAt = 0
const PREVIEW_SETTLE_MS = 450

/** 用户亲手操作时把进展报给外面（变了才报）：外面据此换左边那句话、决定主按钮能不能按 */
function ProgressReporter({ live, flags, demoPhase }: { live: StageLiveState; flags: LiveFlags; demoPhase: DemoPhase }) {
  useEffect(() => {
    let last = ''
    // 最近一次画好（status = ready 且 rev 变了）的时刻：真检查要在这之后跑完一轮，结论才算这张图的
    const report = () => {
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
        render: r ? { status: r.status, error: r.error != null, rev: r.rev } : null,
        selected: useUiStore.getState().selectedGids,
        issues: useValidationStore.getState().issues.map((x) => ({ rule: x.ruleCode, gid: x.objectRef.gid })),
        // 图内文字存成 mathtext：报给外面的是用户看到的那串字（同一个解析器还原，`\$` 不会原样露出来）
        ylabel: typeof ylabel === 'string' ? figureTextCodec.parse(ylabel).map((r) => r.text).join('') : null,
        legendMoved: ov.some((x) => x.gid === 'axes_0.legend'),
        suggest: flags.suggest,
        todo: flags.todo,
        // 卡上真点过之后右栏显示「已按建议改了…」；导出完成后对话框里显示「已导出…」（按界面原文判，不改组件）
        applied: /已按建议改了/.test(document.querySelector('[data-inspector-panel]')?.textContent ?? ''),
        // 「导出完成」= 结果行在 + 已切到「版面预览」并停了一小段（镜头跟上），见上面 moment J 那段
        exported: document.querySelector('[data-export-result]') != null && previewDoneAt > 0 && performance.now() - previewDoneAt >= PREVIEW_SETTLE_MS,
        demo: demoPhaseNow,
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
      subs.forEach((u) => u())
      window.clearInterval(poll)
    }
  }, [live, flags, demoPhase])
  return null
}

/**
 * 精修那一站的真引擎：与真工作台同一组同步器——文档变了就向后端要权威渲染（`useEngineDocumentSync` + `EngineRenderSync`）、
 * 打开时预热渲染会话（`PrewarmSync`）、统一检查（`startValidation`，「做完」的判据就是它不再报那一条）；
 * ⌘Z / ⇧⌘Z 走真产品的撤销 / 重做（只这一个快捷键，别的工作台快捷键不挂）。
 */
function LiveEngine() {
  useEngineDocumentSync()
  useEffect(() => startValidation(), [])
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

/** 接真引擎之后几站的进展：示例方案出没出来、出的是哪一条 */
interface LiveFlags {
  suggest: SuggestState
  todo: string | null
}
const NO_FLAGS: LiveFlags = { suggest: 'idle', todo: null }

function findButton(within: string, text: string | RegExp): HTMLButtonElement | null {
  const host = document.querySelector(within)
  if (!host) return null
  return (
    [...host.querySelectorAll<HTMLButtonElement>('button')].find((b) => {
      const t = b.textContent?.trim() ?? ''
      return typeof text === 'string' ? t === text : text.test(t)
    }) ?? null
  )
}


/** 演示里打进输入框的那句示例指令（与写死的第一条示例方案同一件事） */
const DEMO_INSTRUCTION = '把坐标轴标题改为常规字重'

/** 往助手输入框里一个字一个字地打（走输入框自己的 onChange，和用户打字同一条路）；`text` 为空 = 清空 */
async function typeInto(text: string, instant: boolean, alive: () => boolean, perChar = 55): Promise<void> {
  const box = () => document.querySelector<HTMLTextAreaElement>('[data-ai-input]')
  const set = (v: string) => {
    const el = box()
    if (!el) return
    // 没连 AI 时输入框是禁用的（产品行为）：演示打字那几拍临时放开，打完照旧禁用（React 的 disabled 属性没变，不会被重置）
    const was = el.disabled
    el.disabled = false
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(el, v)
    el.dispatchEvent(new Event('input', { bubbles: true }))
    el.disabled = was
  }
  if (instant || !text) return set(text)
  const chars = Array.from(text)
  for (let i = 1; i <= chars.length && alive(); i++) {
    set(chars.slice(0, i).join(''))
    await new Promise((ok) => setTimeout(ok, perChar))
  }
}

/** 示例方案入列成卡，等卡上的「改这 1 项」出现（最多约 6 s）；没入列 / 没出现就抛（演示改走快照版） */
async function showSuggestion(ex: StageExample): Promise<void> {
  if (!showStageExample(ex)) throw new Error('example not shown')
  for (let i = 0; i < 40; i++) {
    if (findButton('[data-inspector-panel]', /^改这/)) return
    await new Promise((ok) => setTimeout(ok, 150))
  }
  throw new Error('card not shown')
}
