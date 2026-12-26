import * as RP from '@radix-ui/react-popover'
import {
  createContext,
  useCallback,
  useContext,
  useState,
  type MouseEventHandler,
  type PointerEventHandler,
  type ReactElement,
  type ReactNode,
} from 'react'
import { cn } from '@/lib/utils'
import { focusMovedOutside } from './focusOrigin'

interface PopoverProps {
  trigger: ReactElement
  children: ReactNode
  align?: 'start' | 'center' | 'end'
  side?: 'top' | 'bottom' | 'left' | 'right'
  /**
   * 像素宽，或 'trigger' = 与触发器同宽（Radix 落在 Content 上的 --radix-popover-trigger-width；样张选择器用它，弹层宽跟着触发器走），
   * 或 `{ min }` = 至少这么宽、触发器更宽时跟触发器
   */
  width?: number | 'trigger' | { min: number }
  open?: boolean
  onOpenChange?: (v: boolean) => void
  /**
   * 打开时不把焦点搬进浮层。悬停 / 聚焦即开的帮助气泡必须传 true——
   * 否则鼠标划过一个小问号就会把键盘焦点抢走，Tab 顺序当场错乱。
   * 内容仍可 Tab 进入，Esc 仍然关闭（Radix 挂在 document 上）。
   */
  keepFocus?: boolean
  /** 浮层内容的可达名（帮助气泡用；不给的话屏幕阅读器只念到正文） */
  ariaLabel?: string
  /** 内容自己出血到边（无内边距、裁圆角、一条发丝边）：出处卡这类整卡浮层用 */
  flush?: boolean
  /** 带一个指向触发器的小尖角（锚在图上某个元素的批注框用） */
  arrow?: boolean
  /** 碰撞 / 翻转以这个元素的边为界（不给就是视口）：批注框不许跨出图卡的边 */
  boundary?: HTMLElement | null
  /** 与触发器的间距（缺省 6，带尖角 8）；紧挨着下一行控件的浮层收小它 */
  offset?: number
  /** 追加到浮层外壳的类名（`cn` 合并，可覆盖圆角） */
  className?: string
  /** 浮层关闭后把焦点交给谁（给了就不再回到触发器）：输入框下的模型菜单收起后，焦点回到输入框 */
  returnFocusTo?: () => HTMLElement | null
  /** 焦点落到层外时先问调用方：`preventDefault()` = 这次不因此收起（缺省照旧收起） */
  onFocusOutside?: (e: Event) => void
  /** 挂在整块浮层外壳（含内边距与箭头）上的指针 / 点击 / 双击事件，用于隔离底层画布手势 */
  onPointerDown?: PointerEventHandler<HTMLDivElement>
  onClick?: MouseEventHandler<HTMLDivElement>
  onDoubleClick?: MouseEventHandler<HTMLDivElement>
}

const PopoverCloseContext = createContext<(() => void) | null>(null)

/** 浮层里的内容自己收起所在的浮层（选中一项就收起这类场景）；不在浮层里 = null */
export const usePopoverClose = (): (() => void) | null => useContext(PopoverCloseContext)

const stopAtPopover = (e: Event) => e.stopPropagation()

/**
 * 浮层经 Portal 挂在 body 下，在模态对话框的 DOM 之外；对话框的滚动锁（react-remove-scroll）在 document 上
 * `preventDefault` 一切目标不在对话框内的 wheel / touchmove，浮层里的列表就滚不动（滚动条拖得动，滚轮不行）。
 * 让这两种事件停在浮层上、到不了 document；被动监听，不干预浏览器原生滚动。React 的 `onWheel` 挂在根上，拦不住原生监听。
 */
const keepScrollInPopover = (el: HTMLElement | null) => {
  el?.addEventListener('wheel', stopAtPopover, { passive: true })
  el?.addEventListener('touchmove', stopAtPopover, { passive: true })
}

export function Popover({
  trigger,
  children,
  align = 'end',
  side = 'bottom',
  width = 220,
  open,
  onOpenChange,
  keepFocus,
  ariaLabel,
  flush,
  arrow,
  boundary,
  offset,
  className,
  returnFocusTo,
  onFocusOutside,
  onPointerDown,
  onClick,
  onDoubleClick,
}: PopoverProps) {
  // 自己也记着开合：不受控时内容才有办法让它收起（`usePopoverClose`）；受控时开合仍由调用方说了算
  const [inner, setInner] = useState(false)
  const controlled = open !== undefined
  const change = useCallback(
    (v: boolean) => {
      if (!controlled) setInner(v)
      onOpenChange?.(v)
    },
    [controlled, onOpenChange],
  )
  const close = useCallback(() => change(false), [change])
  return (
    <PopoverCloseContext.Provider value={close}>
    <RP.Root open={controlled ? open : inner} onOpenChange={change}>
      <RP.Trigger asChild>{trigger}</RP.Trigger>
      <RP.Portal>
        <RP.Content
          data-popover
          ref={keepScrollInPopover}
          align={align}
          side={side}
          sideOffset={offset ?? (arrow ? 8 : 6)}
          collisionBoundary={boundary ?? undefined}
          collisionPadding={boundary ? 8 : undefined}
          style={{
            width:
              width === 'trigger'
                ? 'var(--radix-popover-trigger-width)'
                : typeof width === 'object'
                  ? `max(var(--radix-popover-trigger-width), ${width.min}px)`
                  : width,
          }}
          aria-label={ariaLabel}
          onFocusOutside={onFocusOutside}
          onPointerDown={onPointerDown}
          onClick={onClick}
          onDoubleClick={onDoubleClick}
          onOpenAutoFocus={keepFocus ? (e) => e.preventDefault() : undefined}
          onCloseAutoFocus={(e) => {
            // FocusScope 卸载后才延迟归还；此时用户可能已打开另一个浮层。
            // 与 Dialog 相同：焦点已交给层外有效元素就不抢回，否则保留 Radix 的正常归还。
            const content = e.currentTarget
            if (!(content instanceof HTMLElement)) return
            if (focusMovedOutside(content)) {
              e.preventDefault()
              return
            }
            const target = returnFocusTo?.()
            if (target) {
              e.preventDefault()
              target.focus()
            }
          }}
          onKeyDown={(e) => e.stopPropagation()}
          className={cn(
            'z-popover rounded-lg bg-surface shadow-pop',
            flush ? 'overflow-hidden border border-border' : 'p-2',
            arrow && 'inset-ring inset-ring-border',
            'origin-[var(--radix-popover-content-transform-origin)]',
            'data-[state=open]:animate-pop-in data-[state=closed]:animate-pop-out',
            className,
          )}
        >
          {children}
          {arrow && <RP.Arrow className="fill-surface stroke-border" width={12} height={6} />}
        </RP.Content>
      </RP.Portal>
    </RP.Root>
    </PopoverCloseContext.Provider>
  )
}
