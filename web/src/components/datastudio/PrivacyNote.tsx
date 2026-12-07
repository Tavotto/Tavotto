import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Details, Summary } from '@/components/ui/Details'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { usePrepareNoticeStore } from '@/store/prepareNoticeStore'

/**
 * 「发送给 AI 的内容」的隐私说明（维护者逐字批准的原文，在 `dataFigureV2.privacy.read` / `.send`，一个字不改）：
 *  - `send`：「让 AI 整理数据」，收在输入框下面的小入口里；这台机器上第一次看到它时自动展开（ADR 0215 2026-12-04 修订，默认开的配套条件），
 *    发送过一次整理要求或手动收起之后默认折叠（`prepareNoticeStore`，读不到按没看过算）；
 *  - `sendHosted`：走内置 AI（Tavotto Agent）时 `send` 换成这一句（`understanding.prepare_connection_kind === 'hosted'`，后端判）；
 *  - `sendCli`：走订阅登录（Codex / Claude Code）时换成这一句（`prepare_connection_kind === 'cli'`）。**待维护者批准的草稿**（ADR 0215 修订 2026-12-07 第二节），批准前不得当成已批文字发布；
 *  - `read`：「读懂数据」，放在选用哪个 AI 的菜单里（`DataAiChoice`，它自己做这一版，因为菜单里的入口要保持菜单开着）。
 */
export function PrivacyNote({ kind, auto = false }: { kind: 'send'; auto?: boolean }) {
  const { t } = useTranslation('ai')
  // 走内置 AI 时用另一句（维护者 2026-12-07 逐字批准）；种类由后端给，旧后端没有字段 = 原句
  const connKind = useDataFigureStore((st) => st.understandingChoice?.prepare_connection_kind)
  const key = kind === 'send' && connKind === 'hosted' ? 'sendHosted' : kind === 'send' && connKind === 'cli' ? 'sendCli' : kind
  // 只在挂载那一刻读「看过没有」：这次会话内发送后不会把用户正在看的说明突然收起，下次再进入才是折叠
  const [open, setOpen] = useState(() => kind === 'send' && !usePrepareNoticeStore.getState().seen)
  // 整理是自动启动的（用户没有自己点发送）：这次的外发说明必须摆在眼前，不管这台机器上看没看过；用户手动收起后不再展开
  useEffect(() => {
    if (auto) setOpen(true)
  }, [auto])
  return (
    <Details
      data-prepare-privacy={kind}
      open={open}
      onToggle={(e) => {
        const now = e.currentTarget.open
        setOpen(now)
        if (!now) usePrepareNoticeStore.getState().markSeen()
      }}
    >
      <Summary data-prepare-privacy-entry className="-ml-1 w-fit text-xs text-ink-3 hover:text-ink-2">
        {t('dataFigureV2.privacy.entry')}
      </Summary>
      <p className="mt-1 text-xs leading-[1.5] text-ink-3">{t(`dataFigureV2.privacy.${key}`)}</p>
    </Details>
  )
}
