import type { ReactNode } from 'react'
import { t as translate } from '@/i18n'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { nameTail } from '@/lib/assetCardText'
import { cn } from '@/lib/utils'

/**
 * 图卡的两块共用外观：缩略图区（3:2 满幅、底边一条细线）与文字区（名字一行、元数据一行）。
 * 左栏素材卡与空画布上的选图卡都用这两块——同一张图在两处必须长得一样（11-25 用户：两处卡片不一样）。
 */

export function CardPreview({ children, empty = false }: { children: ReactNode; empty?: boolean }) {
  return (
    <div
      className={cn(
        'relative flex aspect-[3/2] items-center justify-center overflow-hidden border-b border-border/55',
        empty ? 'bg-surface-2' : 'bg-paper',
      )}
    >
      {children}
    </div>
  )
}

/** 元数据行里的一段：纯文字，或带 title（悬停看完整解释）的文字；`path` = 这段是路径，放不下时中间省略 */
type MetaPart = string | { text: string; title?: string; path?: boolean } | null | undefined

/**
 * 卡片文字区：只有一行——名字（+ 一个 16px 的标记位）与右端的使用次数。
 * 格式 / 尺寸 / 来源这些元数据不再单占一行（2026-12-17 维护者：这一行可以省掉），收进名字的悬停提示与可达名；
 * 扩展名本来就在文件名里。名字单行截断，长文件名不会把卡片撑高。
 */
export function CardMeta({
  name,
  selected,
  marker,
  parts,
  used,
  extra,
}: {
  name: string
  selected: boolean
  marker?: ReactNode
  parts: MetaPart[]
  used: number
  extra?: ReactNode
}) {
  const shown = parts.filter((p): p is Exclude<MetaPart, null | undefined> => p != null)
  const details = shown.map((p) => (typeof p === 'string' ? p : p.title ?? p.text))
  const usedText = used > 0 ? translate('assets.cardUsed', { ns: 'workspace', count: used }) : null
  const title = [name, ...details, usedText].filter(Boolean).join(' · ')
  return (
    <div className="flex flex-col gap-0.5 px-1.5 py-1.5">
      <p className="flex items-center gap-1 text-sm" title={title}>
        <span className={cn('min-w-0 flex-1', selected ? 'font-medium text-ink' : 'text-ink')}>
          {/* 截断时保留扩展名和结尾几位（Fig2_corr…ation.pdf）：用户靠结尾的编号与扩展名区分文件 */}
          <MiddleEllipsis text={name} tail={nameTail(name)} title={false} />
        </span>
        {/* 元数据只给读屏念（视觉上收进 title），不占行 */}
        {details.length > 0 && <span className="sr-only">{details.join(' · ')}</span>}
        {marker}
        {used > 0 && (
          <span className={cn('shrink-0 pl-1 type-meta tabular-nums', selected && 'text-ink-2')} aria-label={usedText ?? undefined}>
            ×{used}
          </span>
        )}
      </p>
      {extra}
    </div>
  )
}

