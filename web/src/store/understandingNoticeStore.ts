import { create } from 'zustand'

/**
 * 「读懂数据」隐私说明「这台机器上已经显示并确认过」的本机便利状态（本机级，不属于项目：不随换项目清）。
 * 只记一个 0 / 1，不含任何用户数据；读写都不假设存储可用——存储不可用时只在这次会话内记住。
 */
export const UNDERSTANDING_NOTICE_KEY = 'tavotto.data-understanding-notice'

export function readUnderstandingNoticeAcked(): boolean {
  try {
    return window.localStorage.getItem(UNDERSTANDING_NOTICE_KEY) === '1'
  } catch {
    return false
  }
}

interface UnderstandingNoticeStore {
  acked: boolean
  /** 确认（「已了解」或「停用」之后）：这次会话内立刻不再显示，能写本机就写 */
  ack: () => void
}

export const useUnderstandingNoticeStore = create<UnderstandingNoticeStore>((set) => ({
  acked: readUnderstandingNoticeAcked(),
  ack: () => {
    set({ acked: true })
    try {
      window.localStorage.setItem(UNDERSTANDING_NOTICE_KEY, '1')
    } catch {
      /* 存不下：这次会话内不再显示即可 */
    }
  },
}))
