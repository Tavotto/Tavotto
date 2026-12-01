import { useTranslation } from 'react-i18next'
import { Details, Summary } from '@/components/ui/Details'

/**
 * 「发送给 AI 的内容」的隐私说明（维护者逐字批准的原文，在 `dataFigureV2.privacy.read` / `.send`，一个字不改）：
 *  - `send`：「让 AI 整理数据」，收在输入框下面的小入口里，点开才见；
 *  - `read`：「读懂数据」，放在选用哪个 AI 的菜单里（`DataAiChoice`，它自己做这一版，因为菜单里的入口要保持菜单开着）。
 */
export function PrivacyNote({ kind }: { kind: 'send' }) {
  const { t } = useTranslation('ai')
  return (
    <Details data-prepare-privacy={kind}>
      <Summary data-prepare-privacy-entry className="-ml-1 w-fit text-xs text-ink-3 hover:text-ink-2">
        {t('dataFigureV2.privacy.entry')}
      </Summary>
      <p className="mt-1 text-xs leading-[1.5] text-ink-3">{t(`dataFigureV2.privacy.${kind}`)}</p>
    </Details>
  )
}
