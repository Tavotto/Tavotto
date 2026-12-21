import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { Dialog } from '@/components/ui/Dialog'
import { ICON_SIZE } from '@/components/ui/Icon'
import { FileCodeCorner } from '@/components/ui/icons'
import { listRowClass } from '@/components/ui/listRow'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { t as translate } from '@/i18n'
import { panelSrc } from '@/lib/api'
import { formatCm } from '@/lib/units'
import { cn } from '@/lib/utils'
import { welcomeItemKey, type WelcomeItem } from '@/lib/welcomeItems'
import { addWelcomeItems } from '@/store/welcomeActions'

const pk = (key: string, values?: Record<string, unknown>) =>
  translate(`stage.${key}`, { ns: 'workspace', ...(values ?? {}) })

/**
 * 欢迎状态上的「选择要添加的图…」：行形态与多 Figure 选择器一致（缩略图 + 名称 + 尺寸 ‖ 复选框），勾选后「添加所选图」。
 * 勾选的与「全部添加到画布」走同一个动作（`addWelcomeItems`）：已有的图一次加入，未生成的在后台生成。
 */
export function WelcomePickDialog({ items, onClose }: { items: readonly WelcomeItem[]; onClose: () => void }) {
  useTranslation('workspace')
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set())
  const toggle = (k: string) =>
    setPicked((s) => {
      const n = new Set(s)
      if (!n.delete(k)) n.add(k)
      return n
    })
  const chosen = items.filter((it) => picked.has(welcomeItemKey(it)))
  // 全是待生成项：一句统一的说明放在标题下，行里不再逐行重复；已有图与待生成混在一起时才在行内标出区别
  const allPending = items.length > 0 && items.every((it) => it.kind === 'script')
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v) onClose()
      }}
      onEscape={onClose}
      title={pk('welcomeChooseTitle')}
      description={allPending ? pk('welcomePendingNote') : undefined}
      size="md"
      anchor="welcome-pick"
      footer={{
        primary: (
          <Button
            variant="primary"
            size="lg"
            data-welcome-add-chosen
            disabled={chosen.length === 0}
            onClick={() => {
              addWelcomeItems(chosen)
              onClose()
            }}
          >
            {pk('welcomeAddChosen')}
          </Button>
        ),
      }}
    >
      <ul className="-mx-1 flex flex-col gap-0.5" data-welcome-pick-list>
        {items.map((it) => {
          const k = welcomeItemKey(it)
          const name = it.kind === 'figure' ? (it.panel.id.split('/').pop() ?? it.panel.id) : (it.script.split('/').pop() ?? it.script)
          return (
            <li key={k} data-welcome-pick-row={k}>
              <label className={cn(listRowClass({ size: 'md' }), 'min-h-10 gap-3 px-2 py-1')}>
                <Checkbox checked={picked.has(k)} onChange={() => toggle(k)} />
                <Thumb item={it} />
                <span className="min-w-0 flex-1">
                  <span className="block min-w-0 text-sm text-ink" title={name}>
                    <MiddleEllipsis text={name} title={false} />
                  </span>
                  {(it.kind === 'figure' || !allPending) && (
                    <span className="type-meta mt-0.5 block tabular-nums">
                      {it.kind === 'figure'
                        ? translate('measure.cmSize', { w: formatCm(it.panel.native_w_mm), h: formatCm(it.panel.native_h_mm) })
                        : pk('pendingFigure')}
                    </span>
                  )}
                </span>
              </label>
            </li>
          )
        })}
      </ul>
    </Dialog>
  )
}

/** 40×30 的一小格：行里的识别记号，不是看图器。底是图自己的白（纸），不是界面色 */
function Thumb({ item }: { item: WelcomeItem }) {
  const box = 'aspect-[4/3] w-10 shrink-0 rounded-xs ring-1 ring-inset ring-border'
  if (item.kind === 'script')
    return (
      // 待生成的脚本：只留一个小的脚本图标，不加圆角矩形底框（宽度与有缩略图的行对齐）
      <span className="flex aspect-[4/3] w-10 shrink-0 items-center justify-center text-ink-3" aria-hidden>
        <FileCodeCorner size={ICON_SIZE.sm} />
      </span>
    )
  const src = panelSrc(item.panel.id, item.panel.kind, 320, item.panel.mtime)
  if (!src) return <span className={cn(box, 'bg-surface-2')} aria-hidden />
  return <img src={src} alt="" className={cn(box, 'bg-paper object-contain')} />
}
