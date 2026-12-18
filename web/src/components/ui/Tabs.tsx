import { useRef, type ButtonHTMLAttributes, type HTMLAttributes, type KeyboardEvent, type ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { useSlidingIndicator } from './slidingIndicator'
import { segmentedTabClass, tabClass } from './tabClass'
import { useBoldWidthLock } from './useBoldWidthLock'

/**
 * 下划线标签页：整行只有文字与一条 2px 的近黑下划线，没有框、没有底色。
 * 选中态 = ink 色 + 下划线（两重线索，不单靠颜色）；未选中 ink-3，hover 提到 ink-2。
 * 下划线是 **tablist 上唯一的一条**，切页签时滑到新位置（`useSlidingIndicator`，2026-09-14
 * 二审 E2）——此前每个页签自己画一条，切换是旧的消失、新的出现，中间没有轨迹。
 *
 * 右栏的「属性 / 改图助手 / 画布」与画布标签栏共用同一条下划线（`TAB_UNDERLINE`）；
 * 画布标签有拖拽 / 重命名 / 关闭钮，结构不同，只借用视觉，不借用组件。
 *
 * 键盘（WAI-ARIA tabs 模式；2026-09-14 审计 S4）：tablist 只占**一个** Tab 停靠点
 * （当前页），← → 换到相邻页并当场切换（自动激活——切视图不昂贵），Home / End 到
 * 首尾。此前每个页签都是一个停靠点、方向键不动。`Tab` 传 `panelId` 就同时得到
 * `id="<panelId>-tab"` 与 `aria-controls`，内容区用 `TabPanel` 包起来即可对上。
 */
export function TabList({
  label,
  className,
  children,
  onKeyDown,
  variant = 'underline',
  ...rest
}: HTMLAttributes<HTMLDivElement> & {
  label: string
  children: ReactNode
  /**
   * `segmented`（右栏页签行，2026-10-22 用户裁决）：灰槽 + 滑动的白色 thumb，各格等宽、整格可点；
   * 视觉与 `Segmented` 同形，语义仍是 tablist / tab（切视图，不是选值）。格数由 `children` 决定。
   */
  variant?: 'underline' | 'segmented'
}) {
  const handleKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    onKeyDown?.(e)
    if (e.defaultPrevented) return
    const tabs = [...e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]:not(:disabled)')]
    if (tabs.length === 0) return
    const cur = tabs.findIndex((t) => t === e.target || t.contains(e.target as Node))
    let next: number
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = Math.min(tabs.length - 1, cur + 1)
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = Math.max(0, cur - 1)
    else if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = tabs.length - 1
    else return
    e.preventDefault()
    const target = tabs[next]
    target.focus()
    // 自动激活：焦点到哪一页就切到哪一页（点击与键盘走同一个 onClick）
    if (target.getAttribute('aria-selected') !== 'true') target.click()
  }
  const rootRef = useRef<HTMLDivElement>(null)
  const indicator = useSlidingIndicator(rootRef, '[role="tab"][aria-selected="true"]')
  const thumbEl = indicator.style && (
    <span
      aria-hidden
      data-tab-indicator
      className={cn(
        'pointer-events-none absolute left-0',
        variant === 'segmented'
          ? 'inset-y-0.5 rounded-sm in-data-capsule:rounded-full bg-thumb shadow-thumb'
          : 'bottom-0 h-0.5 rounded-full bg-ink',
        indicator.animate && 'transition-[transform,width] duration-base ease-snap',
      )}
      style={indicator.style}
    />
  )
  return (
    <div
      {...rest}
      ref={rootRef}
      role="tablist"
      aria-label={label}
      onKeyDown={handleKeyDown}
      // 页签间 12：右栏最窄 320px 英文（Linux 的 DejaVu Sans）下三个页签按加粗宽度预留是 71 + 85 + 49 = 205，
      // tablist 只有 230 可用——两段 12 刚好 229；原语打磨那轮改成 16（两家参照都没量到这一格）多出的 8px 恰好撑破 7px
      className={cn(
        variant === 'segmented'
          ? // 列宽按字（minmax(1.5rem,auto)，最窄 24px 免得「AI」这种短字的格太窄；格内不再留左右内边距——Linux（DejaVu）英文五个页签在 320 档只余约 3px，实测）：放得下时各格 = 自己的字 + 均分余量（中文几格字数相近，看上去仍等宽）；
            // 放不下时先让短的格停在自己的字宽，余量给长的（英文五个页签等宽时「Properties」「Assistant」被截，
            // 2026-12-05 维护者反馈）。仍不撑开槽，实在放不下的字在格内省略号截断；外槽 md 8 = 内滑块 sm 6 + 内边距 2
            'relative grid h-7 auto-cols-[minmax(1.5rem,auto)] grid-flow-col items-stretch rounded-md in-data-capsule:rounded-full bg-surface-hover p-0.5'
          : 'relative flex h-full items-center gap-3',
        className,
      )}
    >
      {/* 分段式的 thumb 在各格**之前**渲染（同层 absolute 后画的盖在上面，会盖住选中格的字） */}
      {variant === 'segmented' && thumbEl}
      {children}
      {variant !== 'segmented' && thumbEl}
    </div>
  )
}

export function Tab({
  active,
  panelId,
  className,
  children,
  variant = 'underline',
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  active: boolean
  /** 与所在 `TabList` 的 variant 一致 */
  variant?: 'underline' | 'segmented'
  /** 对应内容区（`TabPanel`）的 id：给了它页签就带上 id 与 aria-controls */
  panelId?: string
  children: ReactNode
}) {
  const ref = useRef<HTMLButtonElement>(null)
  // 选中态 600 比 400 宽 2–3%：量一次加粗宽度当 min-width，切换时邻居不挪（画布页签共用同一个钩子）
  // 分段格靠省略号截断，不能被 min-width 撑开；加粗宽度改由 segmentedTabClass 的隐形 ::after（data-label）预留
  useBoldWidthLock(ref, variant === 'underline')
  return (
    <button
      {...rest}
      ref={ref}
      type="button"
      role="tab"
      id={panelId ? `${panelId}-tab` : rest.id}
      aria-selected={active}
      aria-controls={panelId}
      // roving tabindex：只有当前页在 Tab 顺序里，其余用方向键到达
      tabIndex={active ? 0 : -1}
      className={cn(variant === 'segmented' ? segmentedTabClass(active) : tabClass(active), className)}
    >
      {children}
    </button>
  )
}

/** 页签对应的内容区：`role="tabpanel"`，由同名页签命名。只是语义外壳，不带样式 */
export function TabPanel({
  id,
  className,
  children,
  ...rest
}: HTMLAttributes<HTMLDivElement> & { id: string; children: ReactNode }) {
  return (
    <div {...rest} id={id} role="tabpanel" aria-labelledby={`${id}-tab`} className={className}>
      {children}
    </div>
  )
}
