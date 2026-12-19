import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Popover } from '@/components/ui/Popover'
import { ChevronRight, Lock } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { usePrepareNoticeStore } from '@/store/prepareNoticeStore'

/**
 * 「发送给 AI 的内容」的隐私说明（维护者逐字批准的原文，在 `dataFigureV2.privacy.read` / `.send`，一个字不改）：
 *  - `send`：「让 AI 整理数据」，收在输入框下面的小入口里；这台机器上第一次看到它时自动展开（ADR 0215 2026-12-04 修订，默认开的配套条件），
 *    发送过一次整理要求或手动收起之后默认折叠（`prepareNoticeStore`，读不到按没看过算）；
 *  - `sendHosted`：走内置 AI（Tavotto Agent）时 `send` 换成这一句（`understanding.prepare_connection_kind === 'hosted'`，后端判）；
 *  - `sendCli`：走订阅登录（Codex / Claude Code）时换成这一句（`prepare_connection_kind === 'cli'`）。**用户 2026-12-07 已批，一字不改**（ADR 0215 修订 2026-12-07 第二节）；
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
  // 输入框下只留一行入口（锁 + 「发送给 AI 的内容」，与输入框文字同一条左缘）；原文在小浮层里，一字不改。
  // 第一次看到 / 自动启动时浮层自己打开（ADR 0215 「第一次自动展开」的条件照旧），不抢输入框焦点；点外面或再点入口收起 = 看过
  // 浮层与输入框同宽、同一条左缘：盖住下面整行表单，不把「期刊 / 横轴」的标签切成半个字
  const wrap = useRef<HTMLDivElement>(null)
  const [w, setW] = useState(320)
  useEffect(() => {
    if (open && wrap.current) setW(wrap.current.clientWidth)
  }, [open])
  return (
    <div ref={wrap} className="w-full">
    <Popover
      open={open}
      onOpenChange={(now) => {
        setOpen(now)
        if (!now) usePrepareNoticeStore.getState().markSeen()
      }}
      align="start"
      side="bottom"
      width={w}
      keepFocus
      className="px-4 py-3.5"
      trigger={
        <button
          type="button"
          data-prepare-privacy={kind}
          data-prepare-privacy-entry
          aria-expanded={open}
          className="inline-flex h-6 items-center gap-1 rounded text-xs text-ink-3 outline-none hover:text-ink-2 focus-visible:focus-ring"
        >
          <Lock size={ICON_SIZE.xs} aria-hidden />
          {t('dataFigureV2.privacy.entry')}
          <ChevronRight size={ICON_SIZE.xs} aria-hidden className={open ? 'rotate-90 transition-transform duration-base ease-standard' : 'transition-transform duration-base ease-standard'} />
        </button>
      }
    >
      <div
        data-prepare-privacy-text
        className="flex flex-col divide-y divide-border/70 text-sm leading-[1.6] text-ink-2"
      >
        {t(`dataFigureV2.privacy.${key}`)
          .split(/(?<=[。；])|(?<=[.;])\s/)
          .filter(Boolean)
          .map((line, i) => (
            <span key={i} className="py-1.5 first:pt-0 last:pb-0">
              {line}
            </span>
          ))}
      </div>
    </Popover>
    </div>
  )
}
