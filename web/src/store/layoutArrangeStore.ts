/**
 * 改图助手的「画布回合」（ADR 0235 第 1 期）：目标是整张画布时，一句话 → 后端算一份**只读**的画布级方案
 * （回答 / 排版建议文字 / 待办 / 选择题 / 逐图修改）→ 逐图修改**扇出**成现有的单图方案请求，一张图一张卡，共用一个批次号
 * （`PlanRequest.batch`，复用排版审阅那一套 `BatchGroup` / `BatchApplyBar`）。
 *
 * 不写文档；扇出的每一份请求照旧是各自的方案卡（应用 / 撤销都在卡上）。上限（≤ 8 张）只在后端，这里读回包的 `over_limit`。
 * 项目代际：每个 await 之后核 `guard.still()` 与回合还在；切项目整表清空，A 的方案绝不落进 B。
 */
import { create } from 'zustand'
import { EngineError, createLayoutArrangePlan, getLayoutArrangePlan, type LayoutArrangeResult } from '@/lib/api'
import { arrangeCanvasOf, arrangeGridOf } from '@/lib/layoutArrange'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { currentProjectId, onCurrentProjectChange } from '@/lib/session'
import { currentStandard } from '@/lib/changePlanStandard'
import { currentLocale, t as translate } from '@/i18n'
import { currentRunSelection, newRequestId, useAiStore } from './aiStore'
import { POLL_TIMEOUT, useChangePlanStore, type PlanFailure, type PlanPhase, type ScriptFallback } from './changePlanStore'
import { useDocumentStore } from './documentStore'
import { runQuickLayoutArrange, type ArrangedLayout, type QuickLayoutOutcome } from './quickLayoutActions'
import type { PanelObject } from '@/types/document'

const POLL_MS = 1200
const POLL_MAX_MS = 4 * 60 * 1000
const POLL_ERRORS_MAX = 3
const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))

export interface ArrangeTurn {
  key: string
  instruction: string
  createdAt: number
  documentId: string
  loadSeq: number
  canvasId: string
  status: 'generating' | 'ready' | 'failed'
  phase?: PlanPhase | string
  plan?: LayoutArrangeResult
  failure?: PlanFailure
  /** 逐图修改 / 勾选的待办已经扇出过了（不再重复） */
  fanned: boolean
  /** 扇出到一半换了项目 / 文档 / 画布：剩下的没发 */
  aborted?: boolean
  /** 选择题点过的选项（点过就不再给选） */
  chosen?: string
  /** 待办是否勾着（按待办在 `plan.todos` 里的序号；没有的键按勾着算） */
  unchecked: Record<number, boolean>
  /** 这一回合的范围（面板 id）：选择题点选项时按同一范围再发 */
  scope: string[]
  /** 「直接排」的结局（ADR 0235 第 3 期）：没有意图 / 没授权时不出现 */
  arranged?: QuickLayoutOutcome
  /** 「直接排」落地后按求解结果算的版面（回合里据它说一句；模型的 `reply` 不描述位置） */
  layout?: ArrangedLayout
  /** 排好了，但参与各图的位置与大小与排之前相同（回合里说一句，不再说「实际版面」） */
  unchanged?: boolean
}

/** 后端回的意图（面板用 P1..）→ 一键排版请求里的意图（面板用画布对象 id）；有不认识的短号 = 不排 */
export function intentForLayout(plan: LayoutArrangeResult): NonNullable<Parameters<typeof runQuickLayoutArrange>[1]> | null {
  const it = plan.layout_intent
  if (plan.intent !== 'arrange' || !it) return null
  const id = (ref: string): string | null => plan.refs[ref] ?? null
  const order = it.order.map(id)
  const compare = it.compare.map((g) => g.map(id))
  const emphasis = it.emphasis ? id(it.emphasis) : null
  if (order.includes(null) || compare.some((g) => g.includes(null)) || (it.emphasis && emphasis === null)) return null
  return {
    order: order as string[],
    compare: compare as string[][],
    emphasis,
    // 主图的大小与方位（ADR 0235 2026-12-09 修订）：用户说了才带，没说按自动规则
    ...(it.span ? { span: [it.span[0], it.span[1]] as [number, number] } : {}),
    ...(it.placement ? { placement: it.placement } : {}),
    rationale: it.rationale,
  }
}

interface ArrangeState {
  turns: Record<string, ArrangeTurn>
  order: string[]
  /** 在途的画布级请求数：同一时刻只允许一个 */
  run: (instruction: string, scope: readonly PanelObject[]) => string | null
  /** 待办卡上「按勾选的修改」：勾着的 `figure` 待办扇出（只做一次） */
  applyTodos: (key: string) => Promise<number>
  toggleTodo: (key: string, index: number) => void
  /** 选择题点了一个选项：原话 + 选项再发一次，范围不变 */
  choose: (key: string, option: string) => string | null
  clear: () => void
}

const contextNow = () => {
  const s = useDocumentStore.getState()
  return { documentId: s.documentId, loadSeq: s.loadSeq, canvasId: s.activeCanvasId }
}

/** 发请求那一刻的排版基线：参与面板的位置 / 大小 / 裁剪 + 页面尺寸。回来时对不上 = 用户在等待期间动过排法，模型结果已过期 */
const layoutBaselineOf = (scope: readonly PanelObject[], round = false): string => {
  const doc = useDocumentStore.getState().doc
  const ids = new Set(scope.map((p) => p.id))
  // `round`：判「排完与排之前是否一样」时抹掉浮点噪声（0.01 mm）；判「等待期间用户是否动过」仍用原值
  const r = (v: number): number => (round ? Math.round(v * 100) / 100 : v)
  return JSON.stringify([
    doc.objects.filter((o): o is PanelObject => o.type === 'panel' && ids.has(o.id)).map((p) => [p.id, r(p.x), r(p.y), r(p.w), r(p.h), p.crop ?? null]),
    round ? [r(doc.page.w), r(doc.page.h)] : doc.page,
  ])
}

const scriptFallbackOf = (panel: PanelObject, prompt: string): ScriptFallback => ({
  project: currentProjectId(),
  generation: useAiStore.getState().generation,
  prompt,
  fileId: panel.fileId,
  panelId: panel.id,
  gid: null,
  label: null,
  scope: 'figure',
  target: translate('scope.figure', { ns: 'ai' }),
  canvas: useDocumentStore.getState().activeCanvasId,
  script: panel.script ?? null,
})

export const useLayoutArrangeStore = create<ArrangeState>((set, get) => {
  const patch = (key: string, p: Partial<ArrangeTurn>) =>
    set((s) => (s.turns[key] ? { turns: { ...s.turns, [key]: { ...s.turns[key], ...p } } } : s))

  /** 扇出：每条一份单图方案请求，共用一个批次号；面板已不在画布上的跳过。→ 实际发出的张数 */
  const fanOut = async (canvasInstruction: string, edits: { panel_id: string; instruction: string }[], turnKey?: string): Promise<number> => {
    const batch = newRequestId()
    const guard = captureProjectEpoch()
    const ctx = contextNow()
    const same = () => {
      const c = contextNow()
      return guard.still() && c.documentId === ctx.documentId && c.loadSeq === ctx.loadSeq && c.canvasId === ctx.canvasId
    }
    // 同一张图的多条指令合并成一条（一张图同一时刻只能有一份在途请求，多发的会被拒掉）
    const merged = new Map<string, string[]>()
    for (const e of edits) {
      const list = merged.get(e.panel_id) ?? []
      if (!list.includes(e.instruction)) list.push(e.instruction)
      merged.set(e.panel_id, list)
    }
    let sent = 0
    for (const [panelId, list] of merged) {
      // 每次 await 之后（含第一轮之前）：切了项目 / 文档 / 画布就停，剩下的一个都不发
      if (!same()) {
        if (turnKey) patch(turnKey, { aborted: true })
        break
      }
      const e = { panel_id: panelId, instruction: list.join('；') }
      const panel = useDocumentStore.getState().doc.objects.find((o): o is PanelObject => o.id === e.panel_id && o.type === 'panel')
      if (!panel) continue
      const key = await useChangePlanStore.getState().requestFromCanvas(
        panel.id,
        { instruction: e.instruction, canvasInstruction, batch },
        scriptFallbackOf(panel, e.instruction),
      )
      if (key) sent += 1
    }
    return sent
  }

  const drive = async (key: string, guard: ReturnType<typeof captureProjectEpoch>, ctx: ReturnType<typeof contextNow>, scope: readonly PanelObject[]) => {
    const alive = () => {
      const c = contextNow()
      return guard.still() && get().turns[key]?.status === 'generating' && c.documentId === ctx.documentId && c.loadSeq === ctx.loadSeq && c.canvasId === ctx.canvasId
    }
    const fail = (code: string, params?: Record<string, unknown>) => {
      if (get().turns[key]) patch(key, { status: 'failed', failure: { code, params } })
    }
    const turn = get().turns[key]
    const ds = useDocumentStore.getState()
    const baseline = layoutBaselineOf(scope)
    let planId: string
    try {
      const standard = currentStandard(null)
      const grid = arrangeGridOf(ds.doc)
      const task = await createLayoutArrangePlan({
        canvas: arrangeCanvasOf(ds.doc, ctx.canvasId),
        instruction: turn.instruction,
        scope: scope.map((p) => p.id),
        ...(standard ? { standard: { name: standard.name, chosen: standard.chosen, ...(standard.journal_id ? { journal_id: standard.journal_id } : {}), rules: standard.rules, issues: [] } } : {}),
        ...(grid ? { grid } : {}),
        locale: currentLocale(),
        ...currentRunSelection(),
        client_request_id: key,
      })
      planId = task.plan_id
      if (task.phase && get().turns[key]) patch(key, { phase: task.phase })
    } catch (err) {
      if (guard.still() && get().turns[key]) fail(err instanceof EngineError && err.code ? err.code : 'change_plan_failed', err instanceof EngineError ? err.params : undefined)
      return
    }
    const t0 = Date.now()
    let errors = 0
    while (alive()) {
      await sleep(POLL_MS)
      if (!alive()) break
      if (Date.now() - t0 > POLL_MAX_MS) return fail(POLL_TIMEOUT)
      let view
      try {
        view = await getLayoutArrangePlan(planId)
      } catch (err) {
        if (++errors >= POLL_ERRORS_MAX && alive()) fail(err instanceof EngineError && err.code ? err.code : 'change_plan_failed', err instanceof EngineError ? err.params : undefined)
        continue
      }
      errors = 0
      if (!alive()) break
      if (view.state === 'failed') return fail(view.code)
      if (view.state === 'running') {
        if (view.phase) patch(key, { phase: view.phase })
        continue
      }
      const plan = view.plan
      // 待办默认全勾；逐图修改自动扇出（这就是用户要的「逐图修改」）
      patch(key, { status: 'ready', plan, phase: undefined })
      // 两路输出各管各的：逐图修改照出卡，排版意图照样交给「直接排」（回复可以同时带两样）
      if (plan.edits.length > 0) {
        patch(key, { fanned: true })
        await fanOut(turn.instruction, plan.edits, key)
      }
      // 「直接排」（高级版）：排版意图 → 一次 commit，⌘Z 撤销，自动检查点；没有授权只看建议（回答已在回合里）
      // 判成排版、没有在等选择题：意图缺失 / 不合规 / 有不认识的短号时不带意图，按当前位置排（回到 ADR 0235 原设计「退回按位置排」）
      const wantsArrange = plan.intent === 'arrange' && !(plan.choices?.length ?? 0)
      const intent = wantsArrange ? (intentForLayout(plan) ?? undefined) : null
      const c = contextNow()
      if (intent !== null && guard.still() && get().turns[key] && c.documentId === ctx.documentId && c.loadSeq === ctx.loadSeq && c.canvasId === ctx.canvasId) {
        // 等模型的这段时间里用户自己挪过面板 / 改过页面：结果已过期，不排（不覆盖用户的排法），回合记「排版已变」
        const stale = layoutBaselineOf(scope) !== baseline
        const before = layoutBaselineOf(scope, true)
        const outcome: QuickLayoutOutcome = stale
          ? 'stale'
          : await runQuickLayoutArrange(Object.values(plan.refs), intent, (layout) => {
              if (layout && guard.still() && get().turns[key]) patch(key, { layout })
            })
        if (guard.still() && get().turns[key]) patch(key, { arranged: outcome, ...(outcome === 'applied' && layoutBaselineOf(scope, true) === before ? { unchanged: true } : {}) })
      }
      return
    }
    // 途中换了项目 / 文档 / 画布：这份方案属于别处，丢掉
    if (guard.still() && get().turns[key]?.status === 'generating') {
      set((s) => {
        const { [key]: _gone, ...rest } = s.turns
        return { turns: rest, order: s.order.filter((k) => k !== key) }
      })
    }
  }

  const busy = (): boolean => {
    const c = contextNow()
    return Object.values(get().turns).some((t) => t.status === 'generating' && t.documentId === c.documentId && t.loadSeq === c.loadSeq && t.canvasId === c.canvasId)
  }

  return {
    turns: {},
    order: [],

    run: (instruction, scope) => {
      const text = instruction.trim()
      if (!text || scope.length < 2 || busy()) return null
      const ctx = contextNow()
      const key = newRequestId()
      const guard = captureProjectEpoch()
      const turn: ArrangeTurn = {
        key,
        instruction: text,
        createdAt: Date.now(),
        ...ctx,
        status: 'generating',
        fanned: false,
        unchecked: {},
        scope: scope.map((p) => p.id),
      }
      set((s) => ({ turns: { ...s.turns, [key]: turn }, order: [...s.order, key] }))
      void drive(key, guard, ctx, scope)
      return key
    },

    toggleTodo: (key, index) => {
      const t = get().turns[key]
      if (!t || t.fanned) return
      patch(key, { unchecked: { ...t.unchecked, [index]: !t.unchecked[index] } })
    },

    applyTodos: async (key) => {
      const t = get().turns[key]
      if (!t?.plan || t.fanned) return 0
      const picked = t.plan.todos.flatMap((x, i) => (x.kind === 'figure' && x.panel_id && x.instruction && !t.unchecked[i] ? [{ panel_id: x.panel_id, instruction: x.instruction }] : []))
      if (!picked.length) return 0
      patch(key, { fanned: true })
      return fanOut(t.instruction, picked, key)
    },

    choose: (key, option) => {
      const t = get().turns[key]
      if (!t || busy()) return null
      const panels = useDocumentStore.getState().doc.objects.filter((o): o is PanelObject => o.type === 'panel' && t.scope.includes(o.id))
      patch(key, { chosen: option })
      return get().run(`${t.instruction}；${option}`, panels)
    },

    clear: () => set({ turns: {}, order: [] }),
  }
})

onCurrentProjectChange(() => useLayoutArrangeStore.getState().clear())
