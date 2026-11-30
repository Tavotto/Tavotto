import { useTranslation } from 'react-i18next'
import { Details, Summary } from '@/components/ui/Details'
import { privacyStyle } from './prepareVariant'

/**
 * 「发给 AI 什么」的两句隐私说明（维护者逐字批准的原文，在 `dataFigureV2.privacy.read` / `.send`，一个字不改）：
 *  - `send`：「让 AI 整理数据」，放在输入框下面（用户第一次提交之前看得到）；
 *  - `read`：「读懂数据」，放在选用哪个 AI 的菜单里（`DataAiChoice`，它自己做那一版，因为菜单里的入口要保持菜单开着）。
 * 两个放置方案由 `prepareVariant.privacyStyle()` 切换：常显的一行小字（`line`）/ 收在「发给 AI 什么」小入口里点开才见（`entry`）。
 */
export function PrivacyNote({ kind, used }: { kind: 'send'; used: boolean }) {
  const { t } = useTranslation('ai')
  const text = t(`dataFigureV2.privacy.${kind}`)
  if (privacyStyle() === 'line') {
    // 常显的一行：第一次提交之前看得到，之后收起（入口方案则一直在）
    if (used) return null
    return (
      <p data-prepare-privacy={kind} data-privacy-style="line" className="text-xs leading-[1.5] text-ink-3">
        {text}
      </p>
    )
  }
  return (
    <Details data-prepare-privacy={kind} data-privacy-style="entry">
      <Summary data-prepare-privacy-entry className="-ml-1 w-fit cursor-pointer text-xs text-ink-3/80 hover:text-ink-2">
        {t('dataFigureV2.privacy.entry')}
      </Summary>
      <p className="mt-1 text-xs leading-[1.5] text-ink-3">{text}</p>
    </Details>
  )
}
