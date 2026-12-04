import { create } from 'zustand'

/**
 * 「让 AI 整理数据」的隐私说明（`PrivacyNote`）「这台机器上已经看过」的本机便利状态：没看过时第一次自动展开，
 * 发送过一次整理要求或手动收起之后，以后默认折叠。与 `understandingNoticeStore` 同一机制：本机级（不随换项目清）、
 * 只记一个 0 / 1、不含任何用户数据；读写都不假设存储可用——读不到按「没看过」处理（宁可多展开一次），存不下只在这次会话内记住。
 */
export const PREPARE_NOTICE_KEY = 'tavotto.data-prepare-notice'

export function readPrepareNoticeSeen(): boolean {
  try {
    return window.localStorage.getItem(PREPARE_NOTICE_KEY) === '1'
  } catch {
    return false
  }
}

interface PrepareNoticeStore {
  seen: boolean
  /** 记为已看过（手动收起、或成功发出一次整理要求之后）：这次会话内立刻生效，能写本机就写 */
  markSeen: () => void
}

export const usePrepareNoticeStore = create<PrepareNoticeStore>((set) => ({
  seen: readPrepareNoticeSeen(),
  markSeen: () => {
    set({ seen: true })
    try {
      window.localStorage.setItem(PREPARE_NOTICE_KEY, '1')
    } catch {
      /* 存不下：这次会话内记住即可 */
    }
  },
}))
