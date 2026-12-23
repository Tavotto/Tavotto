/**
 * 「✦ 使用你的 AI 来修复」（智能修复主线，ADR 0148 / 0149）的前端状态：按准备卡条目记「这张卡点过修复之后走到哪了」。
 *
 * 流程（维护者裁决：每次失败都出这颗按钮，点它——）：
 * * 没连 AI：打开设置的 AI 页（`setSettingsOpen(true, 'ai')`），记成 `awaiting_connect`；连好回来
 *   （`aiStore.caps` 里出现可用的 AI）就自动接着进入修复，用户不用再点一次；设置关了还没连上就放弃等待；
 * * 已连 AI：调 `startAiFix`（`POST /api/ai/fix`）。后端回 `{ok:true, fix_id}` 就进入 `running`；
 *   `ai_fix_unavailable`（没有内置执行器能用的 API 连接，例如只连了命令行 AI）→ `unavailable`：卡片说
 *   「这个问题 AI 暂时还不会修」+ 主按钮「发送反馈」；`ai_fix_busy`（已有别的修复在跑）→ `busy`；
 * * `running` / `waiting`：后端修复会话在跑。SSE `ai.fix` 只是「重读」提示，状态以 `GET /api/ai/fix/<id>` 为准，
 *   另有轻量轮询兜底（SSE 丢了也不会卡）。`waiting` 带一张要用户点的卡（`card`）：回答走 `answer`，取消走 `cancel`；
 * * 结束（`finished`）：`fixed` → 清掉条目并**重跑准备会话**验证（不信 AI 的一面之词）；`not_fixed` / `failed` →
 *   `done`，卡片说结果、用户点「知道了」回到原来的失败卡；`cancelled` → 直接清掉。
 *
 * * `convert`（AI 判断脚本能跑、只是用位图库画的图）：清掉修复条目，把「这张卡交接给了哪个脚本 / 库」记进 `handoffs`，
 *   并启动既有的「生成可编辑版本」流程（`convertStore.start`，ADR 0143）；准备卡据 `handoffs` 把同一张卡接上它的进度 / 对照 / 采用；
 *   那条转换记录一消失（放弃 / 采用后清掉）交接记录随之清，卡片回到原来的失败卡。
 *
 * 不存任何用户内容以外的东西：卡片文字只在内存里（后端已脱敏），不持久化。
 */
import { create } from 'zustand'
import {
  ApiError,
  answerAiFix,
  cancelAiFix,
  fetchAiFix,
  requestAiFix,
  requestAiFixR,
  type AiFixRRequest,
  hasConnectionView,
  hasUsableAi,
  type AiFixCard,
  type AiFixState,
} from '@/lib/api'
import { hostedFailureOfFix, hostedFallbackOfFix, type HostedFallback } from '@/lib/hostedAi'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { onCurrentProjectChange } from '@/lib/session'
import { useAiStore } from '@/store/aiStore'
import { useConvertStore } from '@/store/convertStore'
import { requestConnectAi, useConnectAiStore } from '@/store/connectAiStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { announceHostedFailure } from '@/store/hostedAiNotice'
import { scriptTarget, useProjectPreparationStore } from '@/store/projectPreparationStore'
import { useScriptArgvStore } from '@/store/scriptArgvStore'
import { useUiStore } from '@/store/uiStore'

export type AiFixPhase =
  | 'awaiting_connect'
  | 'starting'
  | 'unavailable'
  | 'busy'
  | 'running'
  | 'waiting'
  | 'done'

export interface AiFixRef {
  session_id: string
  script: string
  /** 点的那一刻报告里当前尝试的 id：之后又跑了一次（新尝试）就不再沿用旧的「暂时不会修」 */
  attemptId: string | null
  /**
   * R 修复会话（「用 R 运行」失败，ADR 0221 修订 §十二）：原样发给 `/api/ai/fix/r`。此时 `session_id` 是后端给这次修复记的
   * 引用 `r:<脚本>`（执行记录按它查），`nativeSession` 是失败的那条 R 会话——修好后按原参数重新运行它
   */
  r?: Omit<AiFixRRequest, 'script'>
  nativeSession?: string
}

/** 「用 R 运行」对话框里发起的 R 修复（还没有会话卡）结束时交回对话框的东西：修好没有、AI 记住的 Rscript / 包库 */
export interface AiFixRDialogResult {
  fixed: boolean
  runtime?: { rscript: string | null; library: string | null }
}

export interface AiFixEntry {
  phase: AiFixPhase
  ref: AiFixRef
  fixId?: string
  /** 发起修复时的项目：切项目之后取消 / 重读都认它，不认当前项目 */
  pj?: string | null
  /** `waiting` 时要用户点的那张卡 */
  card?: AiFixCard
  /** `done` 时：AI 的结局与它说的一句话；`failed` 带 runner 的原因码 */
  outcome?: 'not_fixed' | 'failed'
  summary?: string
  reason?: string
  /** `done` 且没修好、最后的错误是项目外文件夹读不了（Windows）：结果卡「修复权限」的令牌 */
  repairToken?: string
  /** 「发送」卡：用户点过「查看并发送」那一刻的发送计数；之后计数增加 = 真的发出去了 */
  sendBase?: number
  /** 这张卡在本页点过批准、被拒：它是别的浏览器里发起的。卡片按钮下方写一句，换卡即不再显示 */
  otherPageCard?: string
  /** 回答请求在途（按钮置忙，防连点） */
  answering?: boolean
  /** 内置 AI 因额度没开成、这次用的是自己的 Key（卡片里一行灰字） */
  hostedFallback?: HostedFallback
  /** 进度与卡住（后端公开状态原样带过来；界面按它说一句话） */
  activity?: AiFixState['activity']
  stalled?: AiFixState['stalled']
  stage?: AiFixState['stage']
}

/** 一张准备卡（entry key）交接给「生成可编辑版本」的脚本与库 */
export interface AiFixHandoff {
  script: string
  library: string
  /** 报告里的原输出图（项目相对）；对照视图左侧的参考图，可缺 */
  path: string | null
}

interface AiFixStoreState {
  entries: Record<string, AiFixEntry>
  /** 准备卡 entry key → 交接记录；对应的转换记录消失 / 切项目时清掉 */
  handoffs: Record<string, AiFixHandoff>
  /** 对话框发起的 R 修复（`ref.r` 且没有 `nativeSession`）结束：entry key → 结果，对话框取走（`takeRDialogResult`） */
  rDialogResults: Record<string, AiFixRDialogResult>
  takeRDialogResult: (key: string) => AiFixRDialogResult | undefined
  /** 点「✦ 使用你的 AI 来修复」：没连 AI 去设置里连，已连就开始修复 */
  request: (key: string, ref: AiFixRef) => Promise<void>
  /** 已连 AI：开始修复（`ai_fix_available === false` 或端点回 `ai_fix_unavailable` 都落成 `unavailable`） */
  startAiFix: (key: string, ref: AiFixRef) => Promise<void>
  /** 重读修复会话的状态并落地 */
  refresh: (key: string) => Promise<void>
  /** SSE `ai.fix`：只是「重读」提示 */
  onHint: (fixId: string) => void
  /** 回答当前卡片 */
  answer: (key: string, answer: string, text?: string) => Promise<void>
  /** 取消修复 */
  cancel: (key: string) => Promise<void>
  /** 「发送」卡：用户点了「查看并发送」（打开发送对话框，预填 AI 起草的说明；源码默认不勾） */
  openSend: (key: string) => void
  clear: (key: string) => void
  reset: () => void
}

/** 轮询兜底的间隔：SSE 提示正常到达时几乎用不上 */
const POLL_MS = 2000
const timers = new Map<string, ReturnType<typeof setTimeout>>()

const stop = (key: string) => {
  const t = timers.get(key)
  if (t !== undefined) clearTimeout(t)
  timers.delete(key)
}

/** 每个条目的代数：`clear` 加一。在途的 `request` / `startAiFix` 回来时代数变了 = 这次点击已被收起（对话框关了 / 停止了），不再落条目 */
const generations = new Map<string, number>()
const generationOf = (key: string) => generations.get(key) ?? 0

export const useAiFixStore = create<AiFixStoreState>((set, get) => {
  const put = (key: string, patch: (e: AiFixEntry) => AiFixEntry | null) =>
    set((s) => {
      const cur = s.entries[key]
      if (!cur) return s
      const next = patch(cur)
      if (next === null) {
        const { [key]: _drop, ...rest } = s.entries
        return { entries: rest }
      }
      return { entries: { ...s.entries, [key]: next } }
    })

  const schedule = (key: string) => {
    stop(key)
    const e = get().entries[key]
    if (!e || (e.phase !== 'running' && e.phase !== 'waiting')) return
    timers.set(
      key,
      setTimeout(() => void get().refresh(key), POLL_MS),
    )
  }

  /** 结束：fixed → 清掉并重跑准备会话验证；cancelled → 清掉；其余落成 `done` */
  const settle = (key: string, st: AiFixState, still: () => boolean) => {
    stop(key)
    const entry = get().entries[key]
    if (!entry) return
    // R 修复会话记住了另一个 Rscript / 包库（set_r_runtime）：不论修没修好、停没停，这张卡之后的「重试」「重新运行」都用它
    if (entry.ref.r && entry.ref.nativeSession && st.r_runtime) {
      if (still()) useNativeSessionStore.getState().setGgplotRuntime(entry.ref.nativeSession, st.r_runtime)
    }
    // 对话框里发起的（还没有会话卡）：修好没有与记住的 R 交回对话框，由它改写表单、修好了接着运行
    if (entry.ref.r && !entry.ref.nativeSession && still() && (st.outcome === 'fixed' || st.r_runtime)) {
      const result: AiFixRDialogResult = { fixed: st.outcome === 'fixed', ...(st.r_runtime ? { runtime: st.r_runtime } : {}) }
      set((s) => ({ rDialogResults: { ...s.rDialogResults, [key]: result } }))
    }
    if (st.outcome === 'cancelled') return get().clear(key)
    if (st.outcome === 'convert' && st.handoff) {
      const { script, library } = st.handoff
      const path = st.handoff.path ?? null
      get().clear(key)
      if (!still()) return
      set((s) => ({ handoffs: { ...s.handoffs, [key]: { script, library, path } } }))
      void useConvertStore.getState().start(script, library, path, 'python')
      return
    }
    if (st.outcome === 'fixed' && entry.ref.r) {
      // R 环境修好了（R 自检通过）：按原来的启动参数重新运行那条 R 会话，图照常回到画布（对话框发起的由对话框接着运行）
      get().clear(key)
      if (still() && entry.ref.nativeSession) void useNativeSessionStore.getState().rerunGgplot(entry.ref.nativeSession)
      return
    }
    if (st.outcome === 'fixed') {
      get().clear(key)
      // 重跑准备会话：这一次是验证，不是用户新点的「运行」之外的东西——只重新检查并按报告说话
      const prep = useProjectPreparationStore.getState()
      let target = prep.entries[key]?.target
      if (st.run_argv && target && !('id' in target) && still()) {
        // AI 定下了运行参数：填进这个脚本的「运行参数」（用户之后看得见、改得了），按它重跑验证
        useScriptArgvStore.getState().setTokens(target.script, st.run_argv)
        target = scriptTarget(target.script)
      }
      // 验证重跑是同一个意图的延续：拖到画布上发起的，修好后照样放进那张画布
      if (target && still()) void prep.open(target, { run: true, rerun: true, placeIn: prep.entries[key]?.placeIn ?? null })
      return
    }
    put(key, (e) => ({
      ...e,
      phase: 'done',
      card: undefined,
      outcome: st.outcome === 'not_fixed' ? 'not_fixed' : 'failed',
      summary: st.summary,
      reason: st.reason,
      repairToken: st.repair_token || undefined,
    }))
  }

  return {
    entries: {},
    handoffs: {},
    rDialogResults: {},

    takeRDialogResult: (key) => {
      const result = get().rDialogResults[key]
      if (result) {
        set((s) => {
          const { [key]: _drop, ...rest } = s.rDialogResults
          return { rDialogResults: rest }
        })
      }
      return result
    },

    request: async (key, ref) => {
      const guard = captureProjectEpoch()
      const generation = generationOf(key)
      let caps = useAiStore.getState().caps
      if (!caps) {
        // 还没探测过本机的 AI：先探测一次再判断（失败当作没连）
        try {
          await useAiStore.getState().loadCaps()
        } catch {
          /* 探测失败：按没连处理 */
        }
        caps = useAiStore.getState().caps
        // 探测在途时用户切走了项目（A→B→A 也算作废）或已收起这次修复：不落 store、不起修复
        if (!guard.still() || generationOf(key) !== generation) return
      }
      if (!hasUsableAi(caps)) {
        set((s) => ({ entries: { ...s.entries, [key]: { phase: 'awaiting_connect', ref } } }))
        requestConnectAi({ reason: 'fix' })
        return
      }
      await get().startAiFix(key, ref)
    },

    startAiFix: async (key, ref) => {
      const setPhase = (phase: AiFixPhase, extra: Partial<AiFixEntry> = {}) =>
        set((s) => ({ entries: { ...s.entries, [key]: { phase, ref, ...extra } } }))
      const guard = captureProjectEpoch()
      const generation = generationOf(key)
      setPhase('starting')
      if (useAiStore.getState().caps?.ai_fix_available === false) {
        setPhase('unavailable')
        return
      }
      try {
        const res = ref.r
          ? await requestAiFixR({ script: ref.script, ...ref.r })
          : await requestAiFix({ session_id: ref.session_id, script: ref.script })
        if (!guard.still() || generationOf(key) !== generation) {
          // 请求在途时用户切走了项目 / 收起了这次修复（关对话框、点停止）：结果绝不落进 store；已经起来的修复取消掉（别在后台白跑）
          if (res.ok) void cancelAiFix(res.fix_id, guard.pj).catch(() => {})
          return
        }
        if (res.ok) {
          // 内置 AI 因额度没开成、已静默退到自己的 Key：不弹胶囊、不给按钮，卡片里记一笔（一行灰字，见 `AiFixFlow`）
          const fallback = hostedFallbackOfFix(res)
          setPhase('running', { fixId: res.fix_id, pj: guard.pj ?? undefined, ...(fallback ? { hostedFallback: fallback } : {}) })
          schedule(key)
          void get().refresh(key)
        } else if (hostedFailureOfFix(res)) {
          // 「Tavotto Agent」（内置 AI）没能开任务（额度 / 每日上限 / 授权 / 暂时连不上）：不是「AI 不会修」。
          // 卡片原样退回失败卡（用户还可以再点），一条安静的状态胶囊说原因 + 「改用我自己的 Key」
          get().clear(key)
          announceHostedFailure(hostedFailureOfFix(res)!)
        } else setPhase(res.reason === 'ai_fix_busy' ? 'busy' : 'unavailable')
      } catch {
        if (!guard.still() || generationOf(key) !== generation) return
        // 请求本身失败（断线 / 老后端没有这个端点）：同样落到反馈，不让用户卡在一个转圈的按钮上
        setPhase('unavailable')
      }
    },

    refresh: async (key) => {
      const cur = get().entries[key]
      const fixId = cur?.fixId
      if (!fixId) return
      const guard = captureProjectEpoch()
      try {
        const st = await fetchAiFix(fixId, cur.pj)
        // 读的期间条目被清掉 / 换了一次修复 / 切了项目：丢弃
        if (get().entries[key]?.fixId !== fixId || !guard.still()) return
        if (st.state === 'finished') return settle(key, st, guard.still)
        put(key, (e) => ({
          ...e,
          phase: st.state === 'waiting' && st.card ? 'waiting' : 'running',
          // 同一张卡不重置「发送」卡的计数基线
          card: st.card ?? undefined,
          activity: st.activity ?? undefined,
          stalled: st.stalled ?? undefined,
          stage: st.stage ?? undefined,
          sendBase: st.card && e.card?.id === st.card.id ? e.sendBase : undefined,
        }))
      } catch (e) {
        // 读不到：断线就下一轮再试；会话没了（404，后端重启丢了它）就放弃，回到原来的失败卡
        if (!guard.still()) return
        if (e instanceof ApiError && e.status === 404) return get().clear(key)
      }
      schedule(key)
    },

    onHint: (fixId) => {
      for (const [key, e] of Object.entries(get().entries)) if (e.fixId === fixId) void get().refresh(key)
    },

    answer: async (key, answer, text) => {
      const e = get().entries[key]
      if (!e?.fixId || !e.card || e.answering) return
      const { fixId, card } = e
      put(key, (x) => ({ ...x, answering: true }))
      try {
        await answerAiFix(fixId, { card_id: card.id, answer, ...(text ? { text } : {}) }, e.pj)
      } catch (err) {
        // 别的浏览器登录发起的修复：卡片不会变，不说一句就成了点了没反应
        if (err instanceof ApiError && err.body.code === 'fix_confirm_other_page') {
          put(key, (x) => ({ ...x, otherPageCard: card.id }))
        }
        /* 卡片已过期 / 回答被拒：下面的重读会把真实状态摆出来 */
      }
      put(key, (x) => ({ ...x, answering: false }))
      await get().refresh(key)
    },

    cancel: async (key) => {
      const cur = get().entries[key]
      const fixId = cur?.fixId
      if (!fixId) return get().clear(key)
      try {
        await cancelAiFix(fixId, cur.pj)
      } catch {
        /* 会话已经没了：照样收起 */
      }
      await get().refresh(key)
    },

    openSend: (key) => {
      const e = get().entries[key]
      if (!e?.card || e.card.kind !== 'send') return
      const diag = useDiagSendStore.getState()
      put(key, (x) => ({ ...x, sendBase: diag.sentCount }))
      diag.openWithNote(e.card.summary)
    },

    clear: (key) => {
      stop(key)
      generations.set(key, generationOf(key) + 1)
      put(key, () => null)
    },

    reset: () => {
      for (const key of [...timers.keys()]) stop(key)
      set({ entries: {}, handoffs: {}, rDialogResults: {} })
    },
  }
})

/** 此刻还在等用户连 AI 的条目 */
const waiting = () => Object.entries(useAiFixStore.getState().entries).filter(([, e]) => e.phase === 'awaiting_connect')

// 连好 AI 回来自动接着修：caps 里出现可用的 AI，就把所有在等的条目接着走 startAiFix
useAiStore.subscribe((s, prev) => {
  if (s.caps === prev.caps || !hasUsableAi(s.caps)) return
  for (const [key, e] of waiting()) void useAiFixStore.getState().startAiFix(key, e.ref)
})

// 老后端（没有连接视图）走的是设置页：设置关了还没连上同样放弃等待
useUiStore.subscribe((s, prev) => {
  if (!prev.settingsOpen || s.settingsOpen) return
  if (hasConnectionView(useAiStore.getState().caps)) return
  for (const [key] of waiting()) useAiFixStore.getState().clear(key)
})

// 连接弹窗关了还没连上：放弃等待（之后偶然连上 AI 不该冷不丁开始修）。连上了的那条已由上面的订阅接走
// （连好时 caps 先于弹窗关闭刷新，那条已离开 `awaiting_connect`）
useConnectAiStore.subscribe((s, prev) => {
  if (!prev.open || s.open) return
  if (hasUsableAi(useAiStore.getState().caps)) return
  for (const [key] of waiting()) useAiFixStore.getState().clear(key)
})

// 交接出去的转换记录一消失（放弃 / 采用后清掉）：交接记录随之清，准备卡回到原来的失败卡
useConvertStore.subscribe((s, prev) => {
  const { handoffs } = useAiFixStore.getState()
  const gone = Object.entries(handoffs).filter(([, h]) => prev.entries[h.script] && !s.entries[h.script])
  if (gone.length === 0) return
  const next = { ...handoffs }
  for (const [key] of gone) delete next[key]
  useAiFixStore.setState({ handoffs: next })
})

// 「发送」卡：用户在发送对话框里真的点了「发送」并成功（发送计数增加）→ 回答 `sent`
useDiagSendStore.subscribe((s, prev) => {
  if (s.sentCount === prev.sentCount) return
  for (const [key, e] of Object.entries(useAiFixStore.getState().entries)) {
    if (e.card?.kind === 'send' && e.sendBase !== undefined && s.sentCount > e.sendBase) {
      void useAiFixStore.getState().answer(key, 'sent')
    }
  }
})

// 切项目：属于旧项目的条目一律丢掉（A 的卡片绝不出现在 B 的同名脚本上），在跑的修复取消（带发起时的项目 id，
// 不然会打到 B 上）；在途请求靠 `captureProjectEpoch` 作废
onCurrentProjectChange(() => {
  const { entries } = useAiFixStore.getState()
  for (const e of Object.values(entries)) {
    if (e.fixId && e.phase !== 'done') void cancelAiFix(e.fixId, e.pj).catch(() => {})
  }
  useAiFixStore.getState().reset()
})
