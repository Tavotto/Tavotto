import { useTranslation } from 'react-i18next'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useDataFeedbackAvailable } from './useDataFeedbackAvailable'

/**
 * 数据页的「反馈这次出图」（ADR 0231 一期）：与「仍然绘图」「取消」同一种行内文字按钮——没有底色块与图标、不撑高所在的行。
 * 点击只打开**现有**的「发送问题反馈」确认框：不预选任何一项、不另开窗口；发不发仍由用户在框里决定。
 * 后端开关关着、或「发送问题反馈」本身被关掉时整个不渲染。
 */
export function DataFeedbackLink() {
  const { t } = useTranslation('ai')
  const available = useDataFeedbackAvailable()
  const sendOn = useDiagSendStore((s) => s.capability !== null)
  if (!available || !sendOn) return null
  return (
    <button
      type="button"
      data-studio-feedback
      onClick={() => useDiagSendStore.getState().setOpen(true)}
      className="-my-0.5 h-6 shrink-0 rounded-full px-2.5 text-sm text-ink-2 outline-none hover:bg-surface-hover hover:text-ink focus-visible:focus-ring"
    >
      {t('dataFigureV2.feedback.entry')}
    </button>
  )
}
