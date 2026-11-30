import { create } from 'zustand'
import {
  ApiError,
  aiDataPrepareAvailable,
  aiDataPrepareCancel,
  aiDataPrepareContinue,
  aiDataPrepareDiscard,
  aiDataPrepareGet,
  aiDataPrepareStart,
  backendErrorMsg,
  type AiDataUnderstandingChoice,
  type AiPrepareSession,
} from '@/lib/api'
import { armPrepareTimer, cancelPrepareTimer } from '@/lib/prepareTimer'
import { currentProjectId } from '@/lib/session'
import { dataFigureEpoch, useDataFigureStore } from '@/store/dataFigureStore'
import { useUiStore } from '@/store/uiStore'
import type { UiMessage } from '@/i18n'

/**
 * 「让 AI 整理数据」的页面状态（ADR 0215 接线第 1 期的接口；界面是数据页右栏的一个输入框，`PrepareBox`）。
 *
 * 每个（项目, 数据文件）一个会话。起 / 接着说 / 取消 / 弃用各一个动作，轮询只有一个计时器（有会话在跑才转）。
 * 整理好（`ready`）就用 `dataFigureStore.applyPrepared` 出备选——备选区原样显示，不在这里另造。
 * 用户说过的话只在内存里（后端的轮询不回话）：`said` 是成功的那几轮的话，`pending` 是在跑的这一句。
 * 项目代际：会话带着发起时的 `pj` 与 `dataFigureEpoch()`，回来对不上就丢（同 `dataFigureStore`）。
 */
export interface PrepareSess {
  sid: string
  path: string
  pj: string | null
  epoch: number
  state: AiPrepareSession['state']
  round: number
  phase: AiPrepareSession['phase']
  reason: string
  lastRound: AiPrepareSession['last_round']
  result: AiPrepareSession['result'] | null
  /** 成功的那几轮用户说的话（空话 = 用默认要求，不记） */
  said: string[]
  /** 正在跑的这一句（成功才并进 `said`） */
  pending: string
}

interface PrepareStore {
  /** 这个后端有没有开：null = 还没探 */
  probed: { pj: string | null; ok: boolean } | null
  sessions: Record<string, PrepareSess>
  /** 某个文件上一次请求被拒的那句话与稳定码（起 / 接着说）；下一次提交清掉 */
  errors: Record<string, { msg: UiMessage; code: string } | null>
  probe: () => Promise<void>
  submit: (path: string, text: string) => Promise<boolean>
  cancel: (path: string) => Promise<void>
  /** 放下这个文件上的会话（预算用完想重来 / 整理失败想清掉），读回原始文件 */
  restart: (path: string) => Promise<void>
  clear: () => void
}

export const prepareKey = (path: string, pj: string | null = currentProjectId()): string => `${pj ?? ''}\u0000${path}`

let rid = 0
const newRid = (): string => `prep-${Date.now().toString(36)}-${(rid++).toString(36)}-${Math.random().toString(36).slice(2, 8)}`
const POLL_MS = 1000

/** 后端说这条路根本不可用：输入框要收起来（不是一次性的失败） */
const UNAVAILABLE_CODES = ['prepare_no_connection', 'prepare_disabled', 'taf_disabled']
const codeOfError = (e: unknown): string => (e instanceof ApiError && typeof e.body?.code === 'string' ? e.body.code : '')

export const usePrepareStore = create<PrepareStore>((set, get) => {
  const patch = (key: string, fn: (s: PrepareSess) => PrepareSess | null) =>
    set((st) => {
      const cur = st.sessions[key]
      if (!cur) return st
      const next = fn(cur)
      const sessions = { ...st.sessions }
      if (next) sessions[key] = next
      else delete sessions[key]
      return { sessions }
    })

  const fromServer = (cur: PrepareSess, s: AiPrepareSession): PrepareSess => {
    let said = cur.said
    let pending = cur.pending
    // 一轮收场（回到 ready / 失败）：成功的并进说过的话；失败的丢掉这一句
    const roundOver = s.state !== 'running' && cur.pending !== ''
    const okRound = s.state === 'ready' && (s.round === 1 || s.last_round?.ok === true)
    if (roundOver) {
      if (okRound) said = [...said, cur.pending]
      pending = ''
    }
    return { ...cur, state: s.state, round: s.round, phase: s.phase, reason: s.reason, lastRound: s.last_round, result: s.result ?? null, said, pending }
  }

  /** 整理好的表出备选：这份文件此刻就是右栏在看的那份才做；不是（或出图中）留给 `PrepareBox` 回来时补 */
  const applyIfShown = (cur: PrepareSess) => {
    const df = useDataFigureStore.getState()
    if (cur.state !== 'ready' || !df.draftActive || df.group || df.selected?.path !== cur.path) return
    df.applyPrepared(cur.sid, cur.round)
  }

  const tick = async () => {
    // 换过项目的会话不再轮询：丢掉（后端那头按 24 小时清）
    for (const [key, cur] of Object.entries(get().sessions)) if (cur.epoch !== dataFigureEpoch()) patch(key, () => null)
    const running = Object.entries(get().sessions).filter(([, s]) => s.state === 'running')
    if (running.length === 0) return
    await Promise.all(
      running.map(async ([key, cur]) => {
        try {
          const s = await aiDataPrepareGet(cur.sid, cur.pj)
          if (cur.epoch !== dataFigureEpoch()) return
          patch(key, (c) => fromServer(c, s))
          const next = get().sessions[key]
          // 第一轮被取消 / 已经采用：本地不留（接着说的那一轮被取消会回到 ready，不在这里）
          if (next && (next.state === 'cancelled' || next.state === 'adopted')) patch(key, () => null)
          else if (next) applyIfShown(next)
        } catch (e) {
          if (cur.epoch !== dataFigureEpoch()) return
          // 会话没了（过期 / 后端重启）：当没有过；别的失败下一拍再问
          if (codeOfError(e) === 'prepare_not_found') patch(key, () => null)
        }
      }),
    )
    schedule()
  }
  const schedule = () => {
    if (Object.values(get().sessions).some((s) => s.state === 'running')) armPrepareTimer(() => void tick(), POLL_MS)
  }

  /** 起 / 接着说被拒：不可用的收起输入框并用状态胶囊说一句；其余留在输入框下面一行 */
  const refuse = (key: string, e: unknown) => {
    const code = codeOfError(e)
    if (UNAVAILABLE_CODES.includes(code)) {
      set({ probed: { pj: currentProjectId(), ok: false } })
      useUiStore.getState().setStatus(backendErrorMsg(e), 'info')
      return
    }
    set((st) => ({ errors: { ...st.errors, [key]: { msg: backendErrorMsg(e), code } } }))
  }

  return {
    probed: null,
    sessions: {},
    errors: {},

    probe: async () => {
      const pj = currentProjectId()
      const ep = dataFigureEpoch()
      if (get().probed?.pj === pj && get().probed?.ok != null) return
      const ok = await aiDataPrepareAvailable(pj).catch(() => false)
      if (ep !== dataFigureEpoch()) return
      set({ probed: { pj, ok } })
    },

    submit: async (path, text) => {
      const pj = currentProjectId()
      const ep = dataFigureEpoch()
      const key = prepareKey(path, pj)
      const cur = get().sessions[key]
      const instruction = text.trim()
      set((st) => ({ errors: { ...st.errors, [key]: null } }))
      try {
        let s: AiPrepareSession
        if (cur && cur.state === 'ready') {
          s = await aiDataPrepareContinue(cur.sid, { instruction, client_request_id: newRid() }, pj)
        } else {
          s = await aiDataPrepareStart({ data: path, ...(instruction ? { instruction } : {}), client_request_id: newRid() }, pj)
        }
        if (ep !== dataFigureEpoch()) return false
        set((st) => ({
          sessions: {
            ...st.sessions,
            [key]: {
              ...(cur && cur.state === 'ready' ? cur : { said: [] }),
              sid: s.sid,
              path,
              pj,
              epoch: ep,
              state: s.state,
              round: s.round,
              phase: s.phase,
              reason: s.reason,
              lastRound: s.last_round,
              result: s.result ?? null,
              pending: instruction,
            } as PrepareSess,
          },
        }))
        schedule()
        return true
      } catch (e) {
        if (ep !== dataFigureEpoch()) return false
        refuse(key, e)
        return false
      }
    },

    cancel: async (path) => {
      const key = prepareKey(path)
      const cur = get().sessions[key]
      if (!cur || cur.state !== 'running') return
      try {
        const s = await aiDataPrepareCancel(cur.sid, cur.pj)
        if (cur.epoch !== dataFigureEpoch()) return
        patch(key, (c) => fromServer(c, s))
        // 第一轮取消 = 会话没了；接着说的那一轮取消 = 回到 ready（上一张表还在）
        const next = get().sessions[key]
        if (next && next.state === 'cancelled') patch(key, () => null)
      } catch {
        // 没取消成：轮询会照常反映真实状态
      }
      schedule()
    },

    restart: async (path) => {
      const key = prepareKey(path)
      const cur = get().sessions[key]
      set((st) => ({ errors: { ...st.errors, [key]: null } }))
      if (!cur) return
      patch(key, () => null)
      await aiDataPrepareDiscard(cur.sid, cur.pj).catch(() => undefined)
      const df = useDataFigureStore.getState()
      if (df.prepared === cur.sid) df.clearPrepared()
    },

    clear: () => {
      cancelPrepareTimer()
      set({ probed: null, sessions: {}, errors: {} })
    },
  }
})

/** 失败原因的一句话键（闭集之外一律按「没成功」说，不猜原因） */
export const PREPARE_REASON_KNOWN = ['max_turns', 'budget', 'tool_error_loop', 'auth', 'quota', 'refused', 'network', 'internal', 'cancelled', 'timeout', 'check_not_passed']


/**
 * 「让 AI 整理数据」此刻有 AI 可用吗：后端判「读懂数据」有没有在用 AI（`state === 'on'`），而整理只认 Key / 账号登录的连接、不认订阅 CLI——
 * 所以还要看在用的那个连接是不是 `key`。**演示版的近似**：正式版该由后端在清单 / 能力接口里直接给一个「整理可用」的字段（见汇报）。
 */
export function usesKeyConnection(choice: AiDataUnderstandingChoice | null): boolean {
  if (choice?.state !== 'on' || !choice.connection) return false
  return choice.options.find((o) => o.id === choice.connection)?.kind === 'key'
}


// 整理好的表被采用（提交落了盘）/ 读不了了：本地会话收掉——否则输入框还以为能「接着说」（后端会回「还没好」，那句话是错的）
useDataFigureStore.subscribe((st, prev) => {
  const e = st.preparedEnded
  if (!e || e === prev.preparedEnded) return
  const sessions = Object.fromEntries(Object.entries(usePrepareStore.getState().sessions).filter(([, s]) => s.sid !== e.sid))
  usePrepareStore.setState({ sessions })
})
