import { useState } from 'react'
import { Reveal } from '../ui/Field'
import { ChevronRight } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { t as translate } from '@/i18n'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { cn } from '@/lib/utils'
import { CopyButton } from './CopyButton'

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`settings.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/**
 * 设置页里显示一个目录（审计 T40）。
 *
 * 显示走 `ui/MiddleEllipsis(path)`——全应用显示路径的唯一一份实现，不许各写各的。
 *
 * 改动前是一行 `truncate` 的绝对路径：末尾被截掉，而末尾正是能认出「这是
 * 哪个目录」的那一段（`…/Application Support/Tavotto/tuto…`）。用户既看不出
 * 是哪儿，也没法核实。
 *
 * 现在：一行放得下就给整条，放不下**在中间省略、保开头与结尾**（2026-12-10 用户裁决，取代 T40 的
 * 「只给末级目录」：同名文件夹只看最后一截分不清）；完整路径按需展开，旁边
 * 一个复制按钮。展开是真的展开——`break-all` 全文可见，不再有第二次截断。
 *
 * 复制是**图标钮、且要指到这一行才浮出**（全面打磨 D09）：项目页一屏三行，
 * 三颗 67px 宽的「⧉ 复制」并排站在三个目录名旁边，比目录名本身还显眼，而它
 * 是这一页最低频的动作。键盘用户走到它时（`focus-within`）照样看得见。
 */
export function PathValue({
  path,
  name,
  className,
}: {
  path?: string | null
  /** 这是谁的路径（可达名用：「显示 <name> 的完整路径」） */
  name: string
  className?: string
}) {
  const [open, setOpen] = useState(false)
  if (!path) return <span className="text-xs text-ink-3">—</span>
  return (
    <span data-path-value className={cn('flex min-w-0 flex-col gap-0.5', className)}>
      <span className="group flex min-w-0 items-center gap-1">
        <button
          type="button"
          aria-expanded={open}
          aria-label={st('project.showFullPath', { name })}
          onClick={() => setOpen((v) => !v)}
          className={cn(
            // 28px：与旁边的 CopyButton（建在 Button 上）同高，一行里的东西在一条中线上
            'flex h-7 min-w-0 items-center gap-1 rounded-sm px-1 text-xs text-ink-2',
            'outline-none transition-colors duration-fast hover:bg-surface-hover hover:text-ink focus-visible:focus-ring',
          )}
        >
          <ChevronRight
            size={ICON_SIZE.xs}
            aria-hidden
            className={cn('shrink-0 text-ink-3 transition-transform', open && 'rotate-90')}
          />
          <MiddleEllipsis text={path} kind="path" title={false} className="flex-1 text-left" />
        </button>
        <CopyButton
          text={path}
          label={st('project.copyPath', { name })}
          appearance="icon"
          className="opacity-0 transition-opacity duration-fast group-hover:opacity-100 group-focus-within:opacity-100"
        />
      </span>
      <Reveal open={open}>
        <span className="break-all pl-1 font-mono text-xs leading-snug text-ink-3">{path}</span>
      </Reveal>
    </span>
  )
}
