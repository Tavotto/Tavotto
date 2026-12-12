import { create } from 'zustand'
import {
  ApiError,
  aiDataPrepareAvailable,
  aiDataPrepareCancel,
  aiDataPrepareContinue,
  aiDataPrepareDiscard,
  aiDataPrepareGet,
  aiDataPrepareStart,
  aiDataPrepareTranscript,
  backendErrorMsg,
  isLinkedDataPath,
  type AiDataUnderstandingChoice,
  type AiPrepareSession,
  type AiPrepareTranscriptItem,
} from '@/lib/api'
import { needsScriptByName } from '@/lib/prepareAuto'
import { armPrepareTimer, cancelPrepareTimer } from '@/lib/prepareTimer'
import { currentProjectId } from '@/lib/session'
import { useDataBatchStore } from '@/store/dataBatchStore'
import { dataFigureEpoch, useDataFigureStore } from '@/store/dataFigureStore'
import { useUiStore } from '@/store/uiStore'
import { currentLocale, type UiMessage } from '@/i18n'

/**
 * 「让 AI 整理数据」的页面状态（ADR 0215 接线第 1 期的接口 + 2026-12-01 修订「整理是一段对话」；界面是数据页右栏的一段对话，`PrepareThread`）。
 *
 * 每个（项目, 数据文件）一个会话。起 / 接着说 / 取消 / 弃用各一个动作，轮询只有一个计时器（有会话在跑才转）。
 * 整理好（`ready`）就用 `dataFigureStore.applyPrepared` 出备选——备选区原样显示，不在这里另造。
 * 对话（用户的话 / AI 的每一步与说的话）只在内存里：轮询只带整数 `transcript_rev`，它变了才 `GET …/transcript` 整份取一次
 * （后端会事后把最后一条 note 改成 summary / question，所以整份替换）。**不写任何持久化、不进遥测、不进 console。**
 * `question` = AI 在等用户回复（`asking`，或已有结果时的反问）：认它，不认 `state`。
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
  /** AI 在等用户回复 */
  question: boolean
  /** 服务器说的对话记录版本 / 手里这份的版本 */
  serverRev: number
  rev: number
  items: AiPrepareTranscriptItem[]
  /** 这个会话是自动启动的（文件格式需要脚本 / 读懂数据建议写脚本，ADR 0215 修订 2026-12-07）：右栏的隐私说明保持展开 */
  auto?: boolean
  /** 刚交出去的这一句（对话记录还没取回来时先画一个气泡；`''` = 没写、按默认要求；`null` = 没有在途的） */
  pending: string | null
}

interface PrepareStore {
  /** 这个后端有没有开：null = 还没探 */
  probed: { pj: string | null; ok: boolean } | null
  sessions: Record<string, PrepareSess>
  /** 某个文件上一次请求被拒的那句话与稳定码（起 / 接着说）；下一次提交清掉 */
  errors: Record<string, { msg: UiMessage; code: string } | null>
  probe: () => Promise<void>
  submit: (path: string, text: string, opts?: { auto?: boolean }) => Promise<boolean>
  /**
   * 选中一份文件时自动启动整理（ADR 0215 修订 2026-12-07）。`pick` = 用户在清单里点选（方向键漫游不算）：文件名属于需要脚本的格式才起；
   * `hint` = 「读懂数据」回了 `script.recommended`：只认用户点选的那份。两条路共同的条件：整理此刻可用、单份（不是合画 / 多选）、这份文件还没有任何整理会话、
   * 每个（项目, 文件）只自动起一次（用户放下 / 采用 / 失败之后也不再自动起）。
   */
  autoStart: (path: string, via: 'pick' | 'hint') => Promise<void>
  cancel: (path: string) => Promise<void>
  /** 放下这个文件上的会话（预算用完想重来 / 整理失败想清掉），读回原始文件 */
  restart: (path: string) => Promise<void>
  /** 对话记录落后于服务器就再取一次（界面挂载时补一次；取不到下一拍再来） */
  refreshTranscript: (path: string) => Promise<void>
  clear: () => void
  /** 「让 AI 整理数据」的子开关被切换并写成功之后：开 = 重新探测；关 = 放下全部本地会话、探测置为不可用。两种都使在途的探测作废 */
  syncSwitch: (on: boolean) => void
}

export const prepareKey = (path: string, pj: string | null = currentProjectId()): string => `${pj ?? ''}\u0000${path}`

/** 已经自动起过一次的（项目, 文件）：不论后来会话怎么了（放下 / 采用 / 失败 / 取消），都不再自动起 */
const autoStarted = new Set<string>()
/** 用户最近一次在清单里点选的文件（方向键漫游走到的不算）：读懂数据的建议只对它生效 */
let pickedPath: string | null = null
/** 测试用：清掉「自动起过」与「点选」记录 */
export function resetAutoPrepareForTests(): void {
  autoStarted.clear()
  pickedPath = null
}

/** 探测请求序号：只认最新一次 */
let probeSeq = 0
let rid = 0
const newRid = (): string => `prep-${Date.now().toString(36)}-${(rid++).toString(36)}-${Math.random().toString(36).slice(2, 8)}`
const POLL_MS = 1000

/** 这些状态下用户再说一句 = 同一个会话的下一轮（`continue`）；`adopted` / 没有会话 = 重新起 */
const CONTINUABLE: AiPrepareSession['state'][] = ['ready', 'asking', 'failed', 'cancelled']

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

  const fromServer = (cur: PrepareSess, s: AiPrepareSession): PrepareSess => ({
    ...cur,
    state: s.state,
    round: s.round,
    phase: s.phase,
    reason: s.reason,
    lastRound: s.last_round,
    result: s.result ?? null,
    question: s.question === true,
    serverRev: typeof s.transcript_rev === 'number' ? Math.max(cur.serverRev, s.transcript_rev) : cur.serverRev,
    pending: s.state === 'running' ? cur.pending : null,
  })

  /** 对话记录：同一个会话同一时刻只有一个请求在飞；落后就补，最多连取三次 */
  const loading = new Set<string>()
  const loadTranscript = async (key: string) => {
    if (loading.has(key)) return
    loading.add(key)
    try {
      for (let i = 0; i < 3; i++) {
        const cur = get().sessions[key]
        if (!cur || cur.serverRev <= cur.rev) return
        const r = await aiDataPrepareTranscript(cur.sid, cur.pj)
        if (cur.epoch !== dataFigureEpoch()) return
        patch(key, (c) => (c.sid === cur.sid && r.rev >= c.rev ? { ...c, rev: r.rev, serverRev: Math.max(c.serverRev, r.rev), items: r.items } : c))
      }
    } catch {
      // 没取到：版本号还是落后，下一拍轮询 / 界面挂载时再取
    } finally {
      loading.delete(key)
    }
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
          if (cur.epoch !== dataFigureEpoch() || get().sessions[key]?.sid !== cur.sid) return
          patch(key, (c) => fromServer(c, s))
          const next = get().sessions[key]
          // 已经采用：本地不留。第一轮被取消的会话留着——还能在同一个会话里接着说
          if (next && next.state === 'adopted') patch(key, () => null)
          else if (next) {
            applyIfShown(next)
            void loadTranscript(key)
          }
        } catch (e) {
          if (cur.epoch !== dataFigureEpoch() || get().sessions[key]?.sid !== cur.sid) return
          // 会话没了（过期 / 后端重启）：当没有过；别的失败下一拍再问
          const code = codeOfError(e)
          if (code === 'prepare_not_found') patch(key, () => null)
          // 这条路被关了（子开关 / 总开关）：不再每秒问一次——这条会话按「不可用」收起，输入框随探测一起收起
          else if (UNAVAILABLE_CODES.includes(code)) {
            patch(key, () => null)
            probeSeq += 1
            set({ probed: { pj: currentProjectId(), ok: false } })
          }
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
      probeSeq += 1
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
      const mine = ++probeSeq
      const ok = await aiDataPrepareAvailable(pj).catch(() => false)
      // 只认最新一次：开关每次切换（`syncSwitch`）与后来发出的探测都使它作废，先发后到的旧响应不许盖掉新的
      if (ep !== dataFigureEpoch() || mine !== probeSeq) return
      set({ probed: { pj, ok } })
    },

    syncSwitch: (on) => {
      probeSeq += 1
      if (on) {
        set({ probed: null })
        void get().probe()
        return
      }
      // 关了：本地全部整理会话（在跑的 / 整理好的 / 在等回复的 / 失败的 / 取消的）一起放下，整理对话随之消失；后端对应的在跑任务已被取消
      cancelPrepareTimer()
      const df = useDataFigureStore.getState()
      if (df.prepared && Object.values(get().sessions).some((s) => s.sid === df.prepared)) df.clearPrepared()
      set({ probed: { pj: currentProjectId(), ok: false }, sessions: {}, errors: {} })
    },

    autoStart: async (path, via) => {
      if (via === 'pick') pickedPath = path
      else if (pickedPath !== path) return
      if (via === 'pick' && !needsScriptByName(path)) return
      const key = prepareKey(path)
      if (autoStarted.has(key) || get().sessions[key]) return
      // 此刻看的还是这一份单个文件（异步等待之后再核一次：用户可能已经点了别的、合画或进了多选）
      // 并认发起时的项目、项目代际与选择对象：项目 A 点的、探测未回就切到项目 B 再点同名文件，A 的续走不许借 B 的探测结果发出
      const pj0 = currentProjectId()
      const ep0 = dataFigureEpoch()
      const sel0 = useDataFigureStore.getState().selected
      const stillMine = () => {
        const df = useDataFigureStore.getState()
        return currentProjectId() === pj0 && dataFigureEpoch() === ep0 && df.selected === sel0 && df.selected?.path === path && !df.group && df.drawingId == null && !useDataBatchStore.getState().pickMode
      }
      if (!stillMine()) return
      await get().probe()
      if (!stillMine() || autoStarted.has(key) || get().sessions[key]) return
      const probed = get().probed
      if (!prepareUsable(probed, useDataFigureStore.getState().understandingChoice)) return
      autoStarted.add(key)
      await get().submit(path, '', { auto: true })
    },

    submit: async (path, text, opts) => {
      const pj = currentProjectId()
      const ep = dataFigureEpoch()
      const key = prepareKey(path, pj)
      // 关联文件夹中途换了：这个请求说的是旧文件夹里的那份，回来不再登记
      const gen = useDataFigureStore.getState().linkGen
      const moved = () => isLinkedDataPath(path) && useDataFigureStore.getState().linkGen !== gen
      // 更换的请求已发出、还没回来：后端可能已经换了，不再为旧清单上的文件起新的整理
      const changing = () => isLinkedDataPath(path) && useDataFigureStore.getState().linkChanging
      if (changing()) return false
      let cur: PrepareSess | undefined = get().sessions[key]
      const instruction = text.trim()
      if (cur?.state === 'running') return false
      set((st) => ({ errors: { ...st.errors, [key]: null } }))
      try {
        let s: AiPrepareSession
        // 还有这份文件的会话（整理好 / AI 在问 / 没做成 / 取消了）= 同一段对话接着说；没有或已采用 = 重新起
        if (cur && CONTINUABLE.includes(cur.state)) {
          try {
            s = await aiDataPrepareContinue(cur.sid, { instruction, client_request_id: newRid(), locale: currentLocale() }, pj)
          } catch (e) {
            // 会话已经被后端清掉了：当没有过，退回重新起（旧记录一并丢）
            if (codeOfError(e) !== 'prepare_not_found') throw e
            // 找不到是因为换了文件夹（后端把旧会话作废了）：不重新起——那会在同名的新文件上开一个没人要的整理，还会删掉新文件的本地会话
            if (ep !== dataFigureEpoch() || moved() || changing()) return false
            patch(key, () => null)
            cur = undefined
            s = await aiDataPrepareStart({ data: path, ...(instruction ? { instruction } : {}), client_request_id: newRid(), locale: currentLocale() }, pj)
          }
        } else {
          cur = undefined
          s = await aiDataPrepareStart({ data: path, ...(instruction ? { instruction } : {}), client_request_id: newRid(), locale: currentLocale() }, pj)
        }
        if (ep !== dataFigureEpoch()) return false
        if (moved()) {
          // 后端在更换之后才处理到它：这个会话没人要。新文件上已经登记的同一个会话不动
          if (!Object.values(get().sessions).some((x) => x.sid === s.sid)) void aiDataPrepareCancel(s.sid, pj).catch(() => undefined)
          return false
        }
        set((st) => ({
          sessions: {
            ...st.sessions,
            [key]: {
              ...(cur ?? { rev: 0, items: [] }),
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
              question: s.question === true,
              serverRev: typeof s.transcript_rev === 'number' ? Math.max(cur?.sid === s.sid ? cur.serverRev : 0, s.transcript_rev) : (cur?.serverRev ?? 0),
              pending: s.state === 'running' ? instruction : null,
              ...(opts?.auto || cur?.auto ? { auto: true } : {}),
            } as PrepareSess,
          },
        }))
        schedule()
        void loadTranscript(key)
        return true
      } catch (e) {
        if (ep !== dataFigureEpoch() || moved()) return false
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
        // 取消的会话留着：第一轮取消 = 没有结果、可以在同一个会话里接着说；接着说的那一轮取消 = 回到 ready（上一张表还在）
        patch(key, (c) => (c.sid === cur.sid ? fromServer(c, s) : c))
        void loadTranscript(key)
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

    refreshTranscript: async (path) => {
      await loadTranscript(prepareKey(path))
    },

    clear: () => {
      cancelPrepareTimer()
      probeSeq += 1
      set({ probed: null, sessions: {}, errors: {} })
    },
  }
})

/** 失败原因的一句话键（闭集之外一律按「没成功」说，不猜原因） */
export const PREPARE_REASON_KNOWN = ['max_turns', 'budget', 'tool_error_loop', 'auth', 'quota', 'refused', 'network', 'internal', 'cancelled', 'timeout', 'check_not_passed']


/**
 * 「让 AI 整理数据」此刻有可用的连接吗：以后端为准（`understanding.prepare_connection`：Key / 账号登录 / 内置 AI / 用户指定的订阅命令行都算，
 * 不另在界面里写一套规则）。旧后端没有这个字段时退回旧判据：在用的连接是 `key`。
 */
export function hasPrepareConnection(choice: AiDataUnderstandingChoice | null): boolean {
  if (typeof choice?.prepare_connection === 'boolean') return choice.prepare_connection
  if (choice?.state !== 'on' || !choice.connection) return false
  return choice.options.find((o) => o.id === choice.connection)?.kind === 'key'
}

/** 「让 AI 整理数据」此刻可用吗（纯函数；`usePrepareAvailable` 与 `autoStart` 共用这一处）：探测是当前项目的、探测可用、且后端说有整理能用的连接 */
export function prepareUsable(probed: { pj: string | null; ok: boolean } | null, choice: AiDataUnderstandingChoice | null): boolean {
  return probed?.pj === currentProjectId() && probed.ok && hasPrepareConnection(choice)
}

// 读懂数据判「写脚本能得到更深结果」：对用户点选的那份文件自动起整理（`autoStart` 里核全部条件）
useDataFigureStore.subscribe((st, prev) => {
  if (st.scriptHint && st.scriptHint !== prev.scriptHint) void usePrepareStore.getState().autoStart(st.scriptHint, 'hint')
})

// 整理好的表被采用（提交落了盘）/ 读不了了：本地会话收掉——否则输入框还以为能「接着说」（后端会回「还没好」，那句话是错的）
useDataFigureStore.subscribe((st, prev) => {
  const e = st.preparedEnded
  if (!e || e === prev.preparedEnded) return
  const sessions = Object.fromEntries(Object.entries(usePrepareStore.getState().sessions).filter(([, s]) => s.sid !== e.sid))
  usePrepareStore.setState({ sessions })
})

// 关联文件夹换了：旧文件夹里那些文件的整理会话、报错、「自动起过」「点选过」的记录都作废（同名文件已是另一份数据；后端那头由 `POST / DELETE /api/ai/data-link` 一并收掉）
useDataFigureStore.subscribe((st, prev) => {
  if (st.linkGen === prev.linkGen || st.linkGen === 0) return
  const linked = (key: string) => isLinkedDataPath(key.slice(key.indexOf('\u0000') + 1))
  for (const k of [...autoStarted]) if (linked(k)) autoStarted.delete(k)
  if (pickedPath && isLinkedDataPath(pickedPath)) pickedPath = null
  usePrepareStore.setState((s) => ({
    sessions: Object.fromEntries(Object.entries(s.sessions).filter(([k]) => !linked(k))),
    errors: Object.fromEntries(Object.entries(s.errors).filter(([k]) => !linked(k))),
  }))
})
