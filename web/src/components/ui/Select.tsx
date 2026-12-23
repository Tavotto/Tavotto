import * as RS from '@radix-ui/react-select'
import { Check, ChevronDown } from './icons'
import { ICON_SIZE } from './Icon'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { FIELD_BOX, FIELD_OPEN } from './fieldBox'

export interface SelectOption<T extends string = string> {
  value: T
  label: ReactNode
  hint?: string
  /** 选项前的小图标（下拉里和收起的触发器里都显示）；不带 = 行为不变 */
  icon?: ReactNode
  /** 分组标题；相邻且同名的选项归一组，组标题不可选。全部不带 group = 平铺 */
  group?: string
  /** 搜索时比对的文字（`SearchSelect` 用）；`label` 不是纯文字时必须给 */
  searchText?: string
  /** 这一行的额外类名（`cn` 合并，可覆盖行高）：带小样张 / 摘要的两行选项用 */
  rowClass?: string
}

interface SelectProps<T extends string> {
  value: T
  onChange: (v: T) => void
  options: SelectOption<T>[]
  className?: string
  placeholder?: string
  disabled?: boolean
  ariaLabel?: string
  /** 当前取值的一句解释（原生 title）；逐项的解释放 `SelectOption.hint` */
  title?: string
  /** 收起时触发器里显示的内容（默认是选中项的完整标签）；下拉列表不受影响 */
  triggerLabel?: ReactNode
  /** 触发器里值前面的灰色小标记（与数字框的单位后缀同一套：ink-3、同字号）；装饰性，读屏跳过 */
  prefix?: ReactNode
  /** 菜单相对触发器的对齐（不给 = Radix 默认居中）；行尾的小下拉用 `end` 让菜单右缘对齐触发器 */
  contentAlign?: 'start' | 'center' | 'end'
  /** 下拉收起、焦点即将还给触发器时：紧接着要开别的浮层的，在这里 `preventDefault` 并打开（早开会被这次归还当成焦点离开而关掉） */
  onCloseAutoFocus?: (e: Event) => void
}

/** 收起时的触发器外观：`Select` 与 `SearchSelect` 同一副 */
export const SELECT_TRIGGER = cn(
  // `group`：箭头方向要跟着 Trigger 的 data-state 走，而 data-state 挂在
  // Trigger 自己身上，子元素上的 data-[state=open]: 是读不到的。
  'group flex h-7 w-full items-center justify-between gap-1 px-2 outline-none',
  // 框与输入框同一副（fieldBox，S8 甲）；打开时与聚焦同色
  FIELD_BOX,
  FIELD_OPEN,
  // **弹层关着的时候键盘用户也得看得见焦点在哪。** `outline-none` 只是
  // 关掉浏览器默认那圈，不补一个替代品就是把焦点指示整个删掉——本仓库
  // 别的可聚焦控件（Button / Toggle / Segmented / Field）一律配这条。
  // 原生 `<select>` 自带默认焦点环，迁到这里时缺了它就是一条 a11y 回归。
  'focus-visible:focus-ring',
  // 不用 pointer-events-none：禁用时 title 里的原因还要能悬停读到（宪法第五节）
  'disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-field',
)

/** 收起时的箭头：见 `Select` 里的说明 */
export const SELECT_CHEVRON = 'shrink-0 text-ink-3 transition-transform duration-fast group-data-[state=open]:rotate-180'

/** 下拉列表的一行（不含高亮 / 选中态的写法，两种下拉各自给） */
export const SELECT_ROW = 'relative flex h-7 cursor-default select-none items-center gap-2 rounded-md pl-6 pr-2 text-sm text-ink outline-none'

/** 相邻且同名 `group` 的选项并成一组（保持原顺序）；没有 group 的各自并成无标题的一组。 */
function groupOptions<T extends string>(options: SelectOption<T>[]) {
  const out: { title?: string; items: SelectOption<T>[] }[] = []
  for (const opt of options) {
    const last = out[out.length - 1]
    if (last && last.title === opt.group) last.items.push(opt)
    else out.push({ title: opt.group, items: [opt] })
  }
  return out
}

export function Select<T extends string>({
  value,
  onChange,
  options,
  className,
  placeholder,
  disabled,
  ariaLabel,
  title,
  triggerLabel,
  prefix,
  contentAlign,
  onCloseAutoFocus,
}: SelectProps<T>) {
  return (
    <RS.Root value={value} onValueChange={(v) => onChange(v as T)} disabled={disabled}>
      <RS.Trigger
        data-select-trigger
        aria-label={ariaLabel}
        title={title}
        className={cn(SELECT_TRIGGER, className)}
      >
        {/* 值可能是用户起的名字（接口标签后端允许 60 字）：**必须能被截断**，
            否则一个长名字会把它撑出所在的那一行。`min-w-0` 是让 flex 子项真的
            缩得下去的那一半，少了它 truncate 不生效 */}
        {prefix != null && (
          <span aria-hidden data-select-prefix className="shrink-0 select-none whitespace-nowrap text-ink-3">
            {prefix}
          </span>
        )}
        <span className="min-w-0 flex-1 truncate text-left">
          <RS.Value placeholder={placeholder}>{triggerLabel}</RS.Value>
        </span>
        {/* 下拉的记号只有 chevron-down（Design Constitution 第六节）：收起时朝下，
            展开时同一枚转到朝上——不做图标互换（两枚字形的视觉重心难对齐，切换
            会「跳」），也**不再**收起时转成朝左：那看起来是「<」，读作后退 / 折叠，
            不是下拉（2026-09-11 收敛前正是这样）。
            时长/缓动取动效 token，与浮层 pop-in 同拍；reduced-motion 由
            index.css 全局兜底压到 0.01ms，方向照常正确，只是不播过程。 */}
        <ChevronDown
          size={ICON_SIZE.xs}
          className={SELECT_CHEVRON}
        />
      </RS.Trigger>
      <RS.Portal>
        <RS.Content
          position="popper"
          sideOffset={6}
          align={contentAlign}
          onCloseAutoFocus={onCloseAutoFocus}
          className={cn(
            'z-popover min-w-[var(--radix-select-trigger-width)] overflow-hidden rounded-lg',
            'bg-surface p-1 shadow-pop',
            'origin-[var(--radix-select-content-transform-origin)]',
            'data-[state=open]:animate-pop-in data-[state=closed]:animate-pop-out',
          )}
        >
          <RS.Viewport className="max-h-72">
            {groupOptions(options).map((g, gi) => {
              const items = g.items.map((opt) => (
                <RS.Item
                  key={opt.value}
                  data-select-option={opt.value}
                  value={opt.value}
                  className={cn(
                    SELECT_ROW,
                    opt.rowClass,
                    'data-[highlighted]:bg-surface-hover data-[state=checked]:font-medium data-[state=checked]:text-ink',
                  )}
                >
                  <RS.ItemIndicator className="absolute left-1.5 flex items-center">
                    <Check size={ICON_SIZE.sm} />
                  </RS.ItemIndicator>
                  <RS.ItemText>
                    {opt.icon ? (
                      <span className="flex items-center gap-1.5">
                        {opt.icon}
                        {opt.label}
                      </span>
                    ) : (
                      opt.label
                    )}
                  </RS.ItemText>
                  {/* 说明是正文（中英混排的一句话），不用等宽字：等宽字体里的中文字宽与字形都不对；数字走 tabular-nums 照样对得齐 */}
                  {opt.hint && <span className="ml-auto pl-2 text-xs tabular-nums text-ink-3">{opt.hint}</span>}
                </RS.Item>
              ))
              return g.title ? (
                <RS.Group key={`${gi}-${g.title}`}>
                  <RS.Label className="px-2 pb-0.5 pt-1.5 text-xs text-ink-3">{g.title}</RS.Label>
                  {items}
                </RS.Group>
              ) : (
                <RS.Group key={`${gi}-`}>{items}</RS.Group>
              )
            })}
          </RS.Viewport>
        </RS.Content>
      </RS.Portal>
    </RS.Root>
  )
}
