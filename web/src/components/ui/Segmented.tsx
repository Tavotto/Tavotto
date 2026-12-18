import { Fragment, useRef, type KeyboardEvent, type ReactElement, type ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { useSlidingIndicator } from './slidingIndicator'
import { Tip } from './Tooltip'

export interface SegmentedItem<T extends string> {
  value: T
  icon?: ReactNode
  label?: ReactNode
  tip?: string
  /**
   * 只有图标的分段项的**可达名**。tooltip 不是可达名——屏幕阅读器读到的是
   * 一个没有名字的 radio。缺省时退回 `tip`，两者都没有才真的无名。
   */
  ariaLabel?: string
  /**
   * 这一档此刻选不了（「当前图」没有正在编辑的图时）。留在原位、灰掉、
   * 不响应点击；原因走 `title`——原生 title 在禁用按钮上也出得来，tooltip 不行。
   */
  disabled?: boolean
  title?: string
  /**
   * 给这一格套一层外壳（付费功能的锁 `PremiumLock`：没解锁时整格置灰、悬停一句话、点击不选中）。
   * 收到的是这一格的按钮，返回包好的元素；不给就是原样。
   */
  wrap?: (btn: ReactElement) => ReactElement
}

interface SegmentedProps<T extends string> {
  value: T | null
  onChange: (v: T) => void
  items: SegmentedItem<T>[]
  className?: string
  /** 整组的可达名（「方向」「作用范围」…）——无名的 radiogroup 说不清在选什么 */
  ariaLabel?: string
  /** 紧凑变体：矮一点（24）、托盘更淡、字 11——给「视图里的子切换」用，与主切换拉开层级 */
  compact?: boolean
  /** 落在 radiogroup 根上的稳定锚点（onboarding coachmark / e2e） */
  'data-onboarding-anchor'?: string
  'data-testid'?: string
}

/**
 * radiogroup 的键盘契约（WAI-ARIA radio group 模式；2026-09-14 审计 S3）：
 * 整组只占**一个** Tab 停靠点（选中项，没有选中就是第一个可用项），
 * ← → 换到相邻可用项并**当场选中**，Home / End 到首尾。此前每一格都是一个
 * Tab 停靠点、方向键不动——一个四档分段把 Tab 顺序拉长四倍，读屏念出
 * 「N 之 K」却换不了值。与 `OptionGrid` 同一套约定（那边是二维漫游）。
 */
const KEY_DELTA: Record<string, number> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }

/**
 * 分段选择器（segmented control）：一组**互斥的取值**排成 28px 的一行，灰容器
 * （surface-active）里一枚白色 thumb 滑到选中项下面（shadow-thumb，批次 A T6），
 * 选中项 600 + ink、未选中 ink-3。整组默认撑满容器宽度，各档按字宽起步再平分多出的空间（字一样宽时就是等分）；`value` 为 null
 * （多选取值不一）时没有一档被标成选中。
 *
 * 它与 `Tabs` 的分工（2026-09-13 审计 §6「控件语法」）：**页签负责切换视图，
 * 不负责属性取值**——对齐、刻度方向、纵横比、作用范围这些「值」用它；版本对比
 * 的「版本 / 当前」、问题面板的「当前图 / 整份排版」、刻度卡的「X / Y」那种
 * 「看哪一页」用 `Tabs`。此前两边都是下划线页签，值与视图长得一样，选边 /
 * 选方向像在切换页面（B45 / B52）。
 */
export function Segmented<T extends string>({
  value,
  onChange,
  items,
  className,
  ariaLabel,
  compact = false,
  ...rest
}: SegmentedProps<T>) {
  const rootRef = useRef<HTMLDivElement>(null)
  // 选中底是整组唯一的一块，换值时滑到新的一格（2026-09-14 二审 E2）；此前每格自己的
  // bg-selected 一亮一灭，中间没有轨迹。多选取值不一（value 为 null）时没有选中项，也就没有它
  const thumb = useSlidingIndicator(rootRef, '[role="radio"][aria-checked="true"]')
  const enabled = items.filter((it) => !it.disabled)
  // Tab 落点：选中项；多选取值不一（value 为 null）或选中项不可用时退到第一个可用项
  const tabStop = enabled.find((it) => it.value === value) ?? enabled[0]

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    let next: SegmentedItem<T> | undefined
    if (e.key === 'Home') next = enabled[0]
    else if (e.key === 'End') next = enabled[enabled.length - 1]
    else {
      const delta = KEY_DELTA[e.key]
      if (delta == null || enabled.length === 0) return
      const cur = enabled.findIndex((it) => it.value === value)
      // 没有选中项时从「焦点所在」那一格起步，否则从选中项起步
      const from =
        cur >= 0
          ? cur
          : enabled.findIndex(
              (it) =>
                it.value ===
                (e.target as HTMLElement).closest('[role="radio"]')?.getAttribute('data-value'),
            )
      next = enabled[Math.max(0, Math.min(enabled.length - 1, (from < 0 ? 0 : from) + delta))]
    }
    if (!next) return
    e.preventDefault()
    if (next.value !== value) onChange(next.value)
    // 焦点跟着选中走：连续按方向键才能继续漫游；用 data-value 找，label 可能是图标
    rootRef.current
      ?.querySelector<HTMLButtonElement>(`[data-value="${CSS.escape(next.value)}"]`)
      ?.focus()
  }

  return (
    <div
      ref={rootRef}
      role="radiogroup"
      aria-label={ariaLabel}
      onKeyDown={onKeyDown}
      className={cn(
        // 精密仪器外槽（md 8 = 滑块 sm 6 + 内边距 2，与 OptionGrid 同心圆角法则一致）
        // min-w-fit：整组至少与各档文字一样宽——放进按内容收缩的格子里（设置行的控件格）也不把字挤出去
        'relative flex w-full min-w-fit items-stretch rounded-md in-data-capsule:rounded-full p-0.5',
        compact ? 'h-6 bg-surface-hover/60' : 'h-7 bg-surface-hover',
        className,
      )}
      {...rest}
    >
      {thumb.style && (
        <span
          aria-hidden
          data-segmented-thumb
          className={cn(
            'pointer-events-none absolute inset-y-0.5 left-0 rounded-sm in-data-capsule:rounded-full bg-thumb shadow-thumb',
            thumb.animate && 'transition-[transform,width] duration-base ease-snap',
          )}
          style={thumb.style}
        />
      )}
      {items.map((item) => {
        const active = item.value === value
        const btn = (
          <button
            key={item.value}
            type="button"
            onClick={() => {
              if (!item.disabled) onChange(item.value)
            }}
            role="radio"
            aria-checked={active}
            aria-disabled={item.disabled || undefined}
            disabled={item.disabled}
            data-value={item.value}
            tabIndex={item === tabStop ? 0 : -1}
            title={item.title}
            aria-label={item.label == null ? (item.ariaLabel ?? item.tip) : undefined}
            className={cn(
              // relative：压在滑动的选中底之上；每格不再自己画 bg-selected
              // flex-auto（起点 = 自己的字宽，再分多出的空间），不用 flex-1（起点 0、硬等分）：等分时最长的一档
              // 被压到与最短的一样窄，「跟随系统」加粗后溢出格子（2026-10-13 用户截图）。图标档同宽，照旧等分
              'relative flex min-w-7 flex-auto items-center justify-center gap-1 whitespace-nowrap px-2 outline-none',
              compact ? 'text-xs' : 'text-sm',
              // 每格同形（与滑块同为 sm 档圆角）：此前首尾限定落在滑块上失效，只剩键盘焦点环末格圆角、其余方角
              'rounded-sm in-data-capsule:rounded-full',
              'transition-colors duration-fast focus-visible:z-sticky focus-visible:focus-ring',
              active
                ? 'font-semibold text-ink'
                : item.disabled
                  ? 'cursor-default text-ink-faint'
                  : // 未选中的标签是要读的字：ink-2（2026-09-30 起槽是 ink 5% 叠在灰桌面上，ink-3 只剩
                    // 4.14:1——e2e 的 axe 在问题面板里量到）；不用 opacity 淡化
                    'text-ink-2 hover:text-ink',
            )}
          >
            {item.icon}
            {item.label}
          </button>
        )
        const tipped = item.tip ? <Tip label={item.tip}>{btn}</Tip> : btn
        return <Fragment key={item.value}>{item.wrap ? item.wrap(tipped) : tipped}</Fragment>
      })}
    </div>
  )
}
