import { create } from 'zustand'

/**
 * 「复制修复说明」复制过没有（脚本出错卡，UX 3.1 第 3 条）。按**这一次尝试**记：同一次尝试里复制过，卡片就提示去粘贴、
 * 主按钮换成「重新运行」；重新运行出了新尝试（新 attempt id）自然是干净的一张卡。不落盘——只是卡片上的一小段进行中状态。
 */
interface FixPromptState {
  copied: Record<string, true>
  markCopied: (attemptId: string) => void
}

export const useFixPromptStore = create<FixPromptState>((set) => ({
  copied: {},
  markCopied: (attemptId) => set((s) => (s.copied[attemptId] ? s : { copied: { ...s.copied, [attemptId]: true } })),
}))

/** 这一次尝试的键：失败尝试都有 attempt id；极少数没有时退到会话 id（同一会话里最多误认「复制过」，不会跨会话） */
export const fixCopyKey = (report: { provider: { attempt_id: string | null }; session_id: string } | null | undefined): string | null =>
  report ? (report.provider.attempt_id ?? report.session_id) : null
