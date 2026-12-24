import type { ReactNode } from 'react'
import { t as translate } from '@/i18n'
import { cn } from '@/lib/utils'
import { Dialog } from '../ui/Dialog'

export interface FeatureCardProps {
  open: boolean
  /** 关掉：×、Esc、点外面同一个出口 */
  onClose: () => void
  /** 这一页必须作答（隐私同意）：没有 ×，Esc / 点外面不算表态 */
  locked?: boolean
  /** 给读屏念的标题与说明；画面上的由内容自己画 */
  title: string
  body: string
  /** 左下角的页点；只有一页时不画 */
  pages: { index: number; count: number; onSelect: (index: number) => void }
  /** 右下角的按钮，从左到右 */
  buttons: ReactNode
  children: ReactNode
}

/**
 * 「新功能」卡的外壳（ADR 0254）：一页内容 + 左下页点 + 右下按钮。每次介绍只换内容，不改版式。
 * 就是共用的 `Dialog`（split）；示意图铺在画布灰上，图是白纸，与工作台同一副样子。
 */
export function FeatureCard({ open, onClose, locked, title, body, pages, buttons, children }: FeatureCardProps) {
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => !v && !locked && onClose()}
      blockDismiss={locked}
      chrome="split"
      size="md"
      anchor="feature-card"
      title={title}
      description={body}
    >
      {children}
      {/* 不走 Dialog 的页脚槽：split 外壳会在页脚上方画一条贯通的线，这张卡从图到按钮是一整块 */}
      <div className="flex shrink-0 items-center justify-end gap-2 px-6 pb-5 pt-5">
        {pages.count > 1 && (
          <div className="-ml-2 mr-auto flex">
            {Array.from({ length: pages.count }, (_, i) => (
              <button
                key={i}
                type="button"
                data-feature-card-page={i}
                aria-label={translate('announcement.page', { ns: 'dialogs', index: i + 1, count: pages.count })}
                aria-current={i === pages.index ? 'true' : undefined}
                onClick={() => pages.onSelect(i)}
                className="group grid h-6 w-4 place-items-center rounded-full outline-none focus-visible:focus-ring"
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
        {buttons}
      </div>
    </Dialog>
  )
}

/** 介绍一项功能的那一页：上面一幅会动的示意（铺满 480 × 270），下面一个标题、一句话 */
export function FeatureSheet({ scene, title, body, badge }: { scene: ReactNode; title: string; body: string; badge?: string }) {
  return (
    <>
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
    </>
  )
}
