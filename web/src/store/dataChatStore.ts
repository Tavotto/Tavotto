import { create } from 'zustand'
import {
  aiDataChatAvailability,
  aiDataChatCancel,
  aiDataChatGet,
  aiDataChatReply,
  aiDataChatStart,
  ApiError,
  type AiDataChat,
  type AiDataChatAvailability,
} from '@/lib/api'
import { armDataChatTimer, cancelDataChatTimer } from '@/lib/dataChatTimer'
import { currentProjectId } from '@/lib/session'
import { newRequestId } from '@/store/aiStore'

/** 轮询间隔（测试可改） */
export const DATA_CHAT_POLL_MS = 700

/**
 * 助手面板「从数据出图」的会话（ADR 0236 第 3b 期）：一次只有一段对话，界面只翻译后端的 `state` / `items` / `handoff`，不判断。
 * 会话按项目隔离（后端也是）：换了项目，这里的会话与在飞的轮询一律作废。
 */
interface DataChatState {
  /** 此刻能不能用（探测结果，按项目记）；还没探测 = null */
  availability: (AiDataChatAvailability & { pj: string | null }) | null
  session: AiDataChat | null
  pj: string | null
  /** 正在发一句话（请求还没回来） */
  sending: boolean
  /** 发不出去的稳定码（`data_chat_no_connection` / `data_chat_busy` / …）；没有 = null */
  error: string | null
  probe: () => Promise<void>
  /** 发一句；返回后端收没收下（没发出去 / 被拒 = false：调用方把这句话放回输入框，见 `AiPanel.sendData`） */
  send: (text: string) => Promise<boolean>
  cancel: () => Promise<void>
  /** 新对话：放下当前这段（后端会话按保留时间自己过期） */
  reset: () => void
  /**
   * 最近一次「去处由 AI 判断」的结果（只留最近一次）：结果旁边一句很淡的「想改当前这张图？/ 想从数据出新图？」，点了就把这句话转过去。
   * 规则说得清的不记；下一次从输入框发送、结束对话、换项目都清掉。`to` = 这句话被送去了哪；`target` = 当时输入框对着的目标（换了目标就不显示）
   */
  hint: { to: 'edit' | 'data'; text: string; target: string; pj: string | null } | null
  setHint: (hint: { to: 'edit' | 'data'; text: string; target: string } | null) => void
  /** 对话里的备选卡片已经新建出图的那几次交接（`会话 id:第几项`）：卡片收成一行「已新建」，不再出备选。换项目 / 结束对话清掉 */
  made: Record<string, true>
  markMade: (key: string) => void
}

let seq = 0

const stopPoll = cancelDataChatTimer

export const useDataChatStore = create<DataChatState>()((set, get) => {
  const fresh = (pj: string | null) => get().pj === pj && currentProjectId() === pj

  function poll(sid: string, pj: string | null, mine: number): void {
    armDataChatTimer(async () => {
      if (mine !== seq || !fresh(pj)) return
      try {
        const s = await aiDataChatGet(sid, pj)
        if (mine !== seq || !fresh(pj)) return
        set({ session: s })
        if (s.state === 'running') poll(sid, pj, mine)
      } catch (e) {
        if (mine !== seq || !fresh(pj)) return
        // 会话在后端已经不在（过期 / 后端重启）：不再轮询，这一轮按失败收场（用户可以「新对话」或接着说——接着说会自动开新会话）
        if (e instanceof ApiError && e.body?.code === 'data_chat_not_found') {
          const cur = get().session
          if (cur && cur.id === sid) set({ session: { ...cur, state: 'failed', reason: 'internal' } })
          return
        }
        poll(sid, pj, mine) // 一次没取到（网络抖动）：下一拍再来
      }
    }, DATA_CHAT_POLL_MS)
  }

  return {
    availability: null,
    session: null,
    pj: null,
    sending: false,
    error: null,
    hint: null,
    made: {},
    markMade: (key) => set((s) => ({ made: { ...s.made, [key]: true } })),

    setHint: (hint) => set({ hint: hint ? { ...hint, pj: currentProjectId() } : null }),

    probe: async () => {
      const pj = currentProjectId()
      // 换了项目：上一个项目的会话、在飞的请求与轮询一律作废（不留卡住的「发送中 / 进行中」，也不把 A 项目的表交给 B 项目）
      if (get().pj !== pj) {
        stopPoll()
        seq += 1
        set({ session: null, sending: false, error: null, hint: null, made: {}, pj })
      }
      try {
        const a = await aiDataChatAvailability(pj)
        if (currentProjectId() === pj) set({ availability: { ...a, pj } })
      } catch {
        if (currentProjectId() === pj) set({ availability: { available: false, connection: null, reason: null, pj } })
      }
    },

    send: async (text) => {
      const said = text.trim()
      if (!said || get().sending || get().session?.state === 'running') return false
      const pj = currentProjectId()
      if (get().pj !== pj) {
        stopPoll()
        seq += 1
        set({ session: null, pj })
      }
      const mine = ++seq
      set({ sending: true, error: null })
      const cur = get().session
      try {
        const rid = newRequestId()
        const s = cur ? await aiDataChatReply(cur.id, { text: said, client_request_id: rid }, pj) : await aiDataChatStart({ text: said, client_request_id: rid }, pj)
        if (mine !== seq || !fresh(pj)) return true
        set({ session: s, sending: false })
        if (s.state === 'running') poll(s.id, pj, mine)
        return true
      } catch (e) {
        if (mine !== seq || !fresh(pj)) return false
        const code = e instanceof ApiError && typeof e.body?.code === 'string' ? e.body.code : 'data_chat_failed'
        // 会话在后端已经不在（过期 / 后端重启）：这句话当新对话的第一句再发一次
        if (cur && code === 'data_chat_not_found') {
          set({ session: null, sending: false })
          return get().send(said)
        }
        set({ sending: false, error: code })
        return false
      }
    },

    cancel: async () => {
      const s = get().session
      if (!s || s.state !== 'running') return
      const pj = get().pj
      try {
        const out = await aiDataChatCancel(s.id, pj)
        if (fresh(pj)) set({ session: out })
      } catch {
        /* 轮询会带回结局 */
      }
    },

    reset: () => {
      stopPoll()
      seq += 1
      set({ session: null, sending: false, error: null, made: {}, pj: currentProjectId(), hint: get().hint?.to === 'data' ? null : get().hint })
    },
  }
})
