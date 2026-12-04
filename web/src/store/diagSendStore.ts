import { create } from 'zustand'
import { fetchDiagSendCapability, type DiagDataContext, type DiagSendCapability } from '@/lib/api'

/**
 * 「发送问题反馈」此刻可不可用（ADR 0118）。**没取到即关**（引擎侧发行版默认开启，`TAVOTTO_NO_DIAG_UPLOAD=1` 可关）：没取到 / 关着 / 回了别的东西都是 `null`，
 * 界面就不画入口、隐私摘要也不多说那一句。事实在后端（`engine/diagsend.enabled()`：两个关闭开关 + 白名单主机），
 * 这里只是它的一份只读镜像；取这一份是本机请求，**不联网**。
 */
interface DiagSendState {
  capability: DiagSendCapability | null
  /** 「发送问题反馈」对话框是否开着（全应用唯一一个，由 `DiagnosticsSendHost` 挂载；入口只是把它打开） */
  open: boolean
  /** 普通打开 / 关闭：**一律清掉表上下文**——设置、右下角反馈卡、「联系作者」等没有表上下文的入口不会带着上一次数据页的表 */
  setOpen: (open: boolean) => void
  /** 数据页「反馈绘图问题」打开时带来的「项目 + 表」上下文（ADR 0231 二期）：只有它才让发送窗口提供「数据文件」与「与 AI 的对话和整理脚本」。
   *  `pj` 是点击那一刻的项目；窗口只在它仍是当前项目时才采用 */
  dataContext: { pj: string | null; ctx: DiagDataContext } | null
  openForData: (pj: string | null, ctx: DiagDataContext) => void
  /** AI 修复会话替用户起草的说明：只预填进说明框，由用户看过、改过、点「发送」才发（ADR 0118 / 0149）；打开时被对话框取走并清空 */
  presetNote: string
  /** 带着 AI 起草的说明打开对话框（仍是本机备包，不发送） */
  openWithNote: (note: string) => void
  /** 取走预填的说明（对话框打开时调） */
  takePresetNote: () => string
  /** 本页累计发送成功的次数：AI 修复的「发送」卡据此知道用户真的点了发送 */
  sentCount: number
  markSent: () => void
  load: () => Promise<void>
}

export const useDiagSendStore = create<DiagSendState>((set, get) => ({
  capability: null,
  open: false,
  setOpen: (open) => set({ open, dataContext: null }),
  dataContext: null,
  openForData: (pj, ctx) => set({ open: true, dataContext: { pj, ctx } }),
  presetNote: '',
  openWithNote: (note) => set({ open: true, presetNote: note, dataContext: null }),
  takePresetNote: () => {
    const note = get().presetNote
    if (note) set({ presetNote: '' })
    return note
  },
  sentCount: 0,
  markSent: () => set((s) => ({ sentCount: s.sentCount + 1 })),
  load: async () => {
    try {
      const c = await fetchDiagSendCapability()
      set({ capability: c?.enabled === true ? c : null })
    } catch {
      set({ capability: null })
    }
  },
}))
