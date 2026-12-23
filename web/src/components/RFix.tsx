import { useState } from 'react'
import { ChevronDown, ChevronUp, CircleAlert, Sparkles, X } from '@/components/ui/icons'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { t as translate } from '@/i18n'
import type { AiFixEntry } from '@/store/aiFixStore'
import type { AiFixFlowUi } from './AiFixFlow'
import { Button } from './ui/Button'

/**
 * R 环境类的失败（ADR 0221 修订 §十二-1）：缺包 / 包库打不开 / Rscript 起不来 / 装包失败——这些给「让 AI 修复」，
 * 开一次 R 修复会话；脚本自己的问题（找不到对象、没画图、R 报错）不给。与后端 `nativeggplot_setup.R_ENVIRONMENT_FAILURES` 严格同源（`tests/test_fix_rtools.py` 对拍）。
 */
export const R_ENV_FAILURES = new Set([
  'r_packages_missing',
  'r_package_missing',
  'r_library_unavailable',
  'r_cairo_unavailable',
  'interpreter_not_executable',
  'r_install_failed',
  'r_install_timeout',
  'r_install_offline',
  'r_package_unavailable',
  'r_setup_timeout',
])

export type RFailure = { code: string; message?: string; params?: Record<string, string> }

/** R 修复会话进行中 / 等用户 / 结束：同一张卡换成修复流程的内容（与准备卡的修复同一套 `aiFixFlow`） */
/** `onClose` 缺省（「用 R 运行」对话框里）：不画自己的 ×，由对话框的关闭按钮负责，免得一屏两个 × */
export function RFixBody({ fix, ui, onClose }: { fix: AiFixEntry; ui: AiFixFlowUi; onClose?: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <div data-ai-fix-phase={fix.phase} data-ai-fix-card={fix.card?.kind ?? ''}>
      <header className="flex items-start gap-2.5">
        {/* 进行中的转圈由下面的任务清单负责，标题这里不再转第二个；没修好 / 修复出错与失败卡同一颗提示图标 */}
        <IconSlot className="text-sm">
          {fix.phase === 'done' || fix.phase === 'busy' || fix.phase === 'unavailable'
            ? <CircleAlert size={ICON_SIZE.sm} className="shrink-0 text-danger" />
            : <Sparkles size={ICON_SIZE.sm} className="shrink-0 text-accent" />}
        </IconSlot>
        <p className="min-w-0 flex-1 break-words text-sm font-medium text-ink" aria-live="polite">{ui.title}</p>
        {onClose && (
          <Button variant="ghost" size="icon-sm" className="-mr-1.5 -mt-1" aria-label={translate('actions.close')} onClick={onClose}>
            <X size={ICON_SIZE.sm} />
          </Button>
        )}
      </header>
      {ui.slot && <div className="mt-2 pl-[26px]">{ui.slot}</div>}
      {ui.details && open && <div className="mt-2 flex flex-col gap-1.5 border-t border-border pt-2 pl-[26px] text-xs text-ink-2">{ui.details}</div>}
      {(ui.details || ui.ghost || ui.primary) && (
        <div className="mt-2 flex items-center gap-2 pl-[26px]">
          {ui.details && (
            // 与准备卡的「详情」同一副：与右侧按钮同字号，带展开箭头
            <button
              type="button"
              className="flex items-center gap-0.5 rounded-sm text-sm text-ink-3 outline-none hover:text-ink-2 focus-visible:focus-ring"
              aria-expanded={open}
              onClick={() => setOpen((v) => !v)}
            >
              {translate('prep.card.details', { ns: 'workspace' })}
              {open ? <ChevronUp size={ICON_SIZE.sm} /> : <ChevronDown size={ICON_SIZE.sm} />}
            </button>
          )}
          <span className="flex-1" />
          {ui.ghost}
          {ui.primary}
        </div>
      )}
      {ui.note && <div className="mt-2 pl-[26px]">{ui.note}</div>}
    </div>
  )
}
