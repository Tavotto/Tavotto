import type { ReactNode } from 'react'
import { t as translate } from '@/i18n'
import { cn } from '@/lib/utils'
import { Button } from '../ui/Button'
import { Dialog } from '../ui/Dialog'

export interface FeatureCardProps {
  open: boolean
  /** 关掉：×、Esc、点外面、末页的「暂不」同一个出口 */
  onClose: () => void
  /** 上半张的示意：铺满 480 × 270，自己给动画与减少动效时的定格 */
  scene: ReactNode
  title: string
  /** 一句话 */
  body: string
  action: string
  onAction: () => void
  /** 标题旁的小标，如「Pro」 */
  badge?: string
  /** 多于一页时给：左下角的页点；不是末页时「暂不」换成「下一项」 */
  pages?: { index: number; count: number; onSelect: (index: number) => void }
}

/**
 * 「新功能」卡的模板（ADR 0254）：上面一幅会动的示意，下面一个标题、一句话、两颗按钮。每次介绍只换内容，不改版式。
 * 外壳就是共用的 `Dialog`（split）；示意图铺在画布灰上，图是白纸，与工作台同一副样子。
 */
export function FeatureCard({ open, onClose, scene, title, body, action, onAction, badge, pages }: FeatureCardProps) {
  const next = pages && pages.index < pages.count - 1 ? pages.index + 1 : null
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => !v && onClose()}
      chrome="split"
      size="md"
      anchor="feature-card"
      title={title}
      description={body}
    >
      <div aria-hidden data-feature-card-scene className="aspect-video shrink-0 overflow-hidden bg-canvas">
        {scene}
      </div>
      {/* 读屏念的是 Dialog 的标题与说明，这里只给眼睛看 */}
      <div aria-hidden className="flex min-h-0 flex-col gap-2 overflow-y-auto px-6 pt-5">
        <p className="type-display text-balance">
          {title}
          {badge && <span className="ml-2 inline-block rounded-full bg-surface-active px-2 py-0.5 align-middle text-xs font-medium tracking-normal text-ink-2">{badge}</span>}
        </p>
        <p className="type-reading text-ink-2">{body}</p>
      </div>
      {/* 不走 Dialog 的页脚槽：split 外壳会在页脚上方画一条贯通的线，这张卡从图到按钮是一整块 */}
      <div className="flex shrink-0 items-center justify-end gap-2 px-6 pb-5 pt-5">
        {pages && pages.count > 1 && (
          <div className="-ml-2 mr-auto flex">
            {Array.from({ length: pages.count }, (_, i) => (
              <button
                key={i}
                type="button"
                data-feature-card-page={i}
                aria-label={translate('announcement.page', { ns: 'dialogs', index: i + 1, count: pages.count })}
                aria-current={i === pages.index ? 'true' : undefined}
                onClick={() => pages.onSelect(i)}
                className="group grid size-6 place-items-center rounded-full outline-none focus-visible:focus-ring"
              >
                <span
                  className={cn(
                    'size-1.5 rounded-full transition-colors duration-fast',
                    i === pages.index ? 'bg-ink' : 'bg-border-strong group-hover:bg-ink-3',
                  )}
                />
              </button>
            ))}
          </div>
        )}
        {next === null ? (
          <Button key="secondary" variant="secondary" size="lg" data-feature-card-dismiss onClick={onClose}>
            {translate('announcement.dismiss', { ns: 'dialogs' })}
          </Button>
        ) : (
          <Button key="secondary" variant="secondary" size="lg" data-feature-card-next onClick={() => pages?.onSelect(next)}>
            {translate('announcement.next', { ns: 'dialogs' })}
          </Button>
        )}
        <Button variant="primary" size="lg" data-feature-card-action onClick={onAction}>
          {action}
        </Button>
      </div>
    </Dialog>
  )
}
