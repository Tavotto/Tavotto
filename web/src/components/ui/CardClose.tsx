import { Button, type ButtonProps } from './Button'
import { ICON_SIZE, IconSlot } from './Icon'
import { X } from './icons'
import { t } from '@/i18n'
import { cn } from '@/lib/utils'

/**
 * 浮动卡片右上角的关闭钮（全产品一份）。
 *
 * 放在与标题**同一个 flex 行**的末尾（行容器 `items-start`，或默认 stretch）：外层是 `IconSlot`（高 = 标题行的
 * 行高 `1lh`，缺省 `text-sm`），20px 的钮在槽里居中，于是 × 的中心 = 标题首行的中心——标题折行、换语言都不用调；
 * 钮比行高大出的那点向上下各让一半，不撑高卡片。不要再用 `absolute top-* right-*` 或 `-mt-*` 去凑。
 *
 * `-mr-1`：20px 的钮里 × 的图形离钮边约 6px，向外收 4px 后，卡片右侧看到的留白与左侧图标的留白相等（px-3 / px-3.5 都成立）。
 */
export function CardClose({
  className,
  slotClassName,
  ...props
}: Omit<ButtonProps, 'size' | 'children'> & {
  /** 标题行不是 `text-sm` 时给槽换行高 */
  slotClassName?: string
}) {
  return (
    <IconSlot className={cn('text-sm', slotClassName)}>
      <Button
        size="icon-xs"
        aria-label={t('actions.close')}
        {...props}
        className={cn('-mr-1 text-ink-3 hover:text-ink', className)}
      >
        <X size={ICON_SIZE.sm} />
      </Button>
    </IconSlot>
  )
}
