import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Sketch, type SketchName } from './Sketch'
import { Button } from './Button'
import type { Variant } from './buttonClass'

/**
 * 统一空状态（v3，2026-10-28 手帐线稿）：一幅 54×42 的线稿（`ui/Sketch`，ink-faint，无底座无底色）+
 * 标题（type-title 15 / 600）+ 至多一句说明（type-caption，限宽 42ch）+ 至多一个主动作（32px `lg`）
 * （+ 至多一个次级链接，只给画布这种「起步」空态用），在可用区域内水平垂直居中。
 * 不套卡片——全站空状态只此一种形态。线稿从 `Sketch` 的封闭集里按意思选，同义复用。
 *
 * 主动作默认 `secondary`：空态常常与本屏真正的主按钮同屏（顶栏的导出），一个上下文只有一颗填色主按钮；
 * 空态就是这一屏唯一的行动时（首页、空画布）传 `variant: 'primary'`。
 */
export function EmptyState({
  art,
  figure,
  title,
  hint,
  action,
  actionAlt,
  secondary,
  secondaryAlt,
  ...rest
}: {
  art: SketchName
  /** 代替线稿画的图形。唯一的用处是改图助手的空白面板：64px 思考小球（ADR 0165，`ui-visual-discipline` ④） */
  figure?: ReactNode
  title: string
  hint?: string
  action?: {
    label: string
    onClick: () => void
    variant?: Extract<Variant, 'primary' | 'secondary'>
    /** 按钮自己的稳定锚点（选择器认 `data-*`，不认文案） */
    data?: Record<`data-${string}`, string | boolean>
  }
  /** 与主动作同级的另一个动作（同一行并排，同款按钮）：画布空态里「用数据画一张」，只在有数据文件时给 */
  actionAlt?: { label: string; onClick: () => void }
  /** 次级入口，画成文字链接而不是第二颗按钮：一屏只有一个主要行动 */
  secondary?: { label: string; onClick: () => void }
  /** 与次级链接同一行、排在它前面的另一条链接：只给画布空态的「绘制机理图」 */
  secondaryAlt?: { label: string; onClick: () => void }
} & Record<`data-${string}`, string | number | boolean | undefined>) {
  const ref = useRef<HTMLDivElement>(null)
  const padTop = useDrawerAnchor(ref)
  return (
    <div
      {...rest}
      ref={ref}
      data-empty-state
      data-empty-anchor={padTop !== null ? 'drawer' : undefined}
      style={padTop !== null ? { paddingTop: padTop } : undefined}
      className={
        padTop !== null
          ? 'flex min-h-32 flex-col items-center justify-start gap-1.5 px-6 pb-8 text-center'
          : 'flex h-full min-h-32 flex-1 flex-col items-center justify-center gap-1.5 px-6 py-8 text-center'
      }
    >
      {/* 线稿是这一屏唯一的图形线索：与标题同一条竖中线（容器 items-center，svg 宽 54 → 无半像素） */}
      <span aria-hidden className="mb-2 flex text-ink-faint">
        {figure ?? <Sketch name={art} className="block" />}
      </span>
      <p className="type-title">{title}</p>
      {hint && <p className="type-caption max-w-[42ch]">{hint}</p>}
      {action && !actionAlt && (
        <Button {...action.data} variant={action.variant ?? 'secondary'} size="lg" className="mt-3" onClick={action.onClick}>
          {action.label}
        </Button>
      )}
      {action && actionAlt && (
        <div className="mt-3 flex items-center gap-2">
          <Button {...action.data} variant={action.variant ?? 'secondary'} size="lg" onClick={action.onClick}>
            {action.label}
          </Button>
          <Button variant="secondary" size="lg" data-empty-from-data onClick={actionAlt.onClick}>
            {actionAlt.label}
          </Button>
        </div>
      )}
      {(secondary || secondaryAlt) && (
        <div className="mt-0.5 flex items-center gap-4">
          {[secondaryAlt, secondary].map(
            (link, i) =>
              link && (
                <button
                  key={i}
                  type="button"
                  data-empty-alt-link={i === 0 || undefined}
                  onClick={link.onClick}
                  className="rounded-sm text-sm text-ink-3 underline-offset-2 outline-none hover:text-ink-2 hover:underline focus-visible:focus-ring"
                >
                  {link.label}
                </button>
              ),
          )}
        </div>
      )}
    </div>
  )
}

/**
 * 左栏抽屉里的空态线稿离抽屉顶边一个固定距离（2026-12-17 维护者：切换左栏各页时插画有的在顶部、有的在中间，高度不一）。
 * 各页标题下面的东西高矮不一（问题页的「检查依据」行、大纲的画布行、素材的区头），所以不按父容器居中，
 * 而是量出自己离抽屉顶边多远，补足到同一条线；上面的东西已经比这条线还高时只留最小间距。抽屉之外（画布中央、对话框）照旧居中。
 */
export const DRAWER_EMPTY_TOP = 168
const DRAWER_EMPTY_MIN_PAD = 24

function useDrawerAnchor(ref: React.RefObject<HTMLDivElement | null>): number | null {
  const [pad, setPad] = useState<number | null>(null)
  useLayoutEffect(() => {
    const el = ref.current
    const drawer = el?.closest<HTMLElement>('[data-left-drawer]')
    if (!el || !drawer) {
      setPad(null)
      return
    }
    // 只量自身上缘（不含自己的内边距）离抽屉上缘多远：补的内边距不会挪动上缘，量出来的值不随补法变，不会来回抖
    const measure = () => {
      const offset = el.getBoundingClientRect().top - drawer.getBoundingClientRect().top + (el.closest('[data-asset-scroll], .overflow-y-auto')?.scrollTop ?? 0)
      setPad(Math.max(DRAWER_EMPTY_MIN_PAD, Math.round(DRAWER_EMPTY_TOP - offset)))
    }
    measure()
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    ro?.observe(drawer)
    // 上面的东西晚到 / 变高（问题页的「检查依据」行、提示条）时自己的上缘会动：盯住自己与各层祖先前面的兄弟
    for (let n: Element | null = el; n && n !== drawer; n = n.parentElement) {
      for (let sib = n.previousElementSibling; sib; sib = sib.previousElementSibling) ro?.observe(sib)
    }
    // 上面有一行出现 / 消失（「正在刷新」、提示条）不是尺寸变化，ResizeObserver 收不到：抽屉里增删节点时也重量一次（下一帧合并）
    let frame = 0
    const mo =
      typeof MutationObserver === 'undefined'
        ? null
        : new MutationObserver(() => {
            cancelAnimationFrame(frame)
            frame = requestAnimationFrame(measure)
          })
    mo?.observe(drawer, { childList: true, subtree: true })
    return () => {
      ro?.disconnect()
      mo?.disconnect()
      cancelAnimationFrame(frame)
    }
  }, [ref])
  return pad
}
