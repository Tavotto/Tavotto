import { useTranslation } from 'react-i18next'
import type { DiagDataContext } from '@/lib/api'
import { dataContextOf } from '@/lib/dataFeedbackContext'
import { currentProjectId } from '@/lib/session'
import { cn } from '@/lib/utils'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useDataFeedbackAvailable } from './useDataFeedbackAvailable'

/** 行内文字按钮的样式（「仍然绘图」与「反馈绘图问题」共用这一组 class，两者在同一行时间距、字号、基线必然一致）：不换行、不被挤走 */
export const INLINE_TEXT_BUTTON =
  'h-6 shrink-0 whitespace-nowrap rounded-full px-2.5 text-sm text-ink-2 outline-none hover:bg-surface-hover hover:text-ink focus-visible:focus-ring'

/**
 * 数据页的「反馈绘图问题」（ADR 0231 一期）：与「仍然绘图」「取消」同一种行内文字按钮——没有底色块与图标、不撑高所在的行。
 * 点击只打开**现有**的「发送问题反馈」确认框：不预选任何一项、不另开窗口；发不发仍由用户在框里决定。二期起它同时把「项目 + 这张表」交给确认框
 * （`diagSendStore.openForData`），确认框才提供「数据文件」与「与 AI 的对话和整理脚本」两个勾选项——别的入口打开的窗口没有这两项。
 * 后端开关关着、或「发送问题反馈」本身被关掉时整个不渲染。
 */
/** `context`：入口不在「一张表的结果旁」时由调用方指名上下文（整理失败 / 取消的那一轮给 `{ prepared: 会话号 }`）；不给就取屏幕上这张表（`dataContextOf`）。
 * `flush`：按钮在一行的**右端**时，用 `-mr-2.5` 抵消按钮自带的右内边距，让文字的右缘与同一行里实心按钮（「创建可编辑图」）的右缘对齐 */
export function DataFeedbackLink({ flush, context }: { flush?: boolean; context?: DiagDataContext }) {
  const { t } = useTranslation('ai')
  const available = useDataFeedbackAvailable()
  const sendOn = useDiagSendStore((s) => s.capability !== null)
  if (!available || !sendOn) return null
  return (
    <button
      type="button"
      data-studio-feedback
      onClick={() => {
        const ctx = context ?? dataContextOf()
        if (ctx) useDiagSendStore.getState().openForData(currentProjectId(), ctx)
        else useDiagSendStore.getState().setOpen(true)
      }}
      className={cn('-my-0.5', INLINE_TEXT_BUTTON, flush && '-mr-2.5')}
    >
      {t('dataFigureV2.feedback.entry')}
    </button>
  )
}
