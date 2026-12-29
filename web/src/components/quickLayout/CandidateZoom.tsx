import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { CandidateName, PageHeight } from './CandidateName'
import type { LayoutCandidate } from './types'

/** 大图：放得下就整页看全；太高的页按宽度放大、纵向滚动；空格 / 双击 / Esc 退回 */
export function CandidateZoom({ candidate, w, h, onBack }: { candidate: LayoutCandidate; w: number; h: number; onBack: () => void }) {
  const { t } = useTranslation('workspace')
  const ref = useRef<HTMLButtonElement>(null)
  useEffect(() => ref.current?.focus({ preventScroll: true }), [])
  // 97 = 底部条与上下内边距；整页放进来仍有 4 px/mm 就看全，否则按宽度
  const whole = (h - 97) / candidate.page.h
  const width = candidate.page.w * Math.min(6, (w - 64) / candidate.page.w, whole >= 4 ? whole : Infinity)
  return (
    <div className="flex h-full flex-col">
      <div className="flex min-h-0 flex-1 flex-col items-center overflow-y-auto px-8 py-6">
        <button
          ref={ref}
          type="button"
          data-layout-zoomed
          aria-label={t('quickLayout.panel.back')}
          style={{ width }}
          className="my-auto block shrink-0 shadow-thumb outline-none focus-visible:focus-ring"
          onDoubleClick={onBack}
          onKeyDown={(e) => {
            if (e.key !== ' ') return
            e.preventDefault()
            onBack()
          }}
          onKeyUp={(e) => e.key === ' ' && e.preventDefault()}
        >
          {candidate.preview}
        </button>
      </div>
      <div className="flex shrink-0 items-center justify-center gap-3 border-t border-border py-2">
        <CandidateName candidate={candidate} />
        <PageHeight candidate={candidate} />
        <Button size="md" onClick={onBack}>
          {t('quickLayout.panel.back')}
        </Button>
      </div>
    </div>
  )
}
