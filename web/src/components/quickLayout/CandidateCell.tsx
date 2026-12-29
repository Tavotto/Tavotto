import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Maximize2 } from '@/components/ui/icons'
import { cn } from '@/lib/utils'
import { PAD, type CellBox } from './arrange'
import { CandidateName, PageHeight } from './CandidateName'
import { candidateLabel } from './candidateText'
import type { LayoutCandidate } from './types'

/** 一个候选的卡格：页面居中，名称行在格底；选中 = 贴着圆角的细黑框；键盘焦点另有焦点环 */
export function CandidateCell({
  candidate,
  box: { s, cellW, cellH },
  checked,
  onSelect,
  onZoom,
  onApply,
}: {
  candidate: LayoutCandidate
  box: CellBox
  checked: boolean
  onSelect: () => void
  onZoom: () => void
  onApply: () => void
}) {
  const { t } = useTranslation('workspace')
  const ready = candidate.preview != null
  const zoom = () => {
    if (!ready) return
    onSelect()
    onZoom()
  }
  return (
    <div className="group relative shrink-0" style={{ width: cellW, height: cellH }}>
      <button
        type="button"
        aria-pressed={checked}
        aria-label={candidateLabel(candidate)}
        aria-busy={!ready || undefined}
        tabIndex={checked ? 0 : -1}
        data-layout-candidate={candidate.id}
        onClick={onSelect}
        onDoubleClick={zoom}
        onKeyDown={(e) => {
          if (e.key !== ' ' && e.key !== 'Enter') return
          e.preventDefault()
          if (e.key === ' ') zoom()
          else if (ready) onApply()
        }}
        onKeyUp={(e) => e.key === ' ' && e.preventDefault()}
        style={{ padding: PAD }}
        className={cn(
          'flex h-full w-full flex-col gap-2 rounded-lg bg-canvas transition-colors duration-fast',
          'focus-visible:focus-ring',
          // 选中框用内阴影画：指针打开时的程序化聚焦会去掉 outline（index.css 的 data-pointer-focus）
          checked ? 'shadow-[inset_0_0_0_1.5px_var(--color-ink)]' : 'hover:bg-canvas/50',
        )}
      >
        <span className="flex min-h-0 w-full flex-1 items-center justify-center">
          {ready ? (
            <span className="relative block animate-fade-in overflow-hidden shadow-thumb" style={{ width: candidate.page.w * s }}>
              {candidate.preview}
            </span>
          ) : (
            <span
              data-layout-skeleton
              className="block rounded-md bg-surface-active"
              style={{ width: candidate.page.w * s, height: candidate.page.h * s }}
            />
          )}
        </span>
        <span className="flex h-6 w-full items-center px-0.5">
          <CandidateName candidate={candidate} />
          {/* 放大图标的位置（它是另一颗按钮，叠在这里） */}
          <span aria-hidden className="ml-auto w-8 shrink-0" />
          <span className="w-14 shrink-0 text-right">{ready && <PageHeight candidate={candidate} />}</span>
        </span>
      </button>
      {ready && (
        <IconButton
          label={t('quickLayout.panel.viewLarger')}
          data-layout-zoom={candidate.id}
          style={{ bottom: PAD, right: PAD + 50 }}
          className={cn('absolute transition-opacity', checked ? 'opacity-100' : 'opacity-0 focus-visible:opacity-100 group-hover:opacity-100')}
          onClick={zoom}
        >
          <Maximize2 size={ICON_SIZE.sm} />
        </IconButton>
      )}
    </div>
  )
}
