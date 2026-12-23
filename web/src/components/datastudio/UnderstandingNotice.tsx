import { useTranslation } from 'react-i18next'
import { msg } from '@/i18n'
import { ApiError, backendErrorMsg } from '@/lib/api'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useUiStore } from '@/store/uiStore'
import { useUnderstandingNoticeStore } from '@/store/understandingNoticeStore'

/** 句末的行内文字按钮（无底、无内边距，悬停变深并加下划线，随句子折行） */
const INLINE_BTN = 'rounded-sm text-xs font-medium text-ink-2 outline-none hover:text-ink hover:underline hover:underline-offset-2 focus-visible:focus-ring'

/**
 * 数据页右栏的一次性隐私说明：「读懂数据」这一轮真的起过（`understandingSent`，来自出备选的响应）、这台机器上还没确认过时，
 * 在文件名下面显示一次已批准的原文（`dataFigureV2.privacy.read`，与 AI 菜单里的是同一条键）；
 * 「已了解」收起、以后不再显示；「停用」走 AI 菜单里选「关闭」的同一个动作，成功后同样不再显示（失败就留着、用一句状态说明）。
 */
export function UnderstandingNotice() {
  const { t } = useTranslation('ai')
  const sent = useDataFigureStore((s) => s.understandingSent)
  const acked = useUnderstandingNoticeStore((s) => s.acked)
  if (!sent || acked) return null
  const ack = () => useUnderstandingNoticeStore.getState().ack()
  const stop = async () => {
    try {
      await useDataFigureStore.getState().setUnderstandingChoice({ mode: 'off' })
      ack()
    } catch (e) {
      useUiStore.getState().setStatus(e instanceof ApiError ? backendErrorMsg(e) : msg('dataFigureV2.aiChoice.unavailable', undefined, 'ai'), 'error')
    }
  }
  return (
    <p data-data-understanding-notice className="mb-3 text-xs leading-[1.5] text-ink-3">
      {t('dataFigureV2.privacy.read')}
      {' '}
      <span className="whitespace-nowrap">
        <button type="button" data-data-understanding-ack title={t('dataFigureV2.understandingNotice.ackHint')} onClick={ack} className={INLINE_BTN}>
          {t('dataFigureV2.understandingNotice.ack')}
        </button>
        <button type="button" data-data-understanding-stop title={t('dataFigureV2.understandingNotice.stopHint')} onClick={() => void stop()} className={`ml-3 ${INLINE_BTN}`}>
          {t('dataFigureV2.understandingNotice.stop')}
        </button>
      </span>
    </p>
  )
}
