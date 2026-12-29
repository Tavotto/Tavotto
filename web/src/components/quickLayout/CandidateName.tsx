import { useTranslation } from 'react-i18next'
import { candidateName, noteKey } from './candidateText'
import type { LayoutCandidate } from './types'

export function CandidateName({ candidate }: { candidate: LayoutCandidate }) {
  const { t } = useTranslation('workspace')
  const note = noteKey(candidate)
  return (
    <span className="flex min-w-0 items-baseline gap-1.5 whitespace-nowrap">
      <span className="truncate text-base font-medium text-ink">{candidateName(t, candidate)}</span>
      {note && <span className="type-meta text-ink-2">{t(`quickLayout.panel.${note}`)}</span>}
    </span>
  )
}

export function PageHeight({ candidate }: { candidate: LayoutCandidate }) {
  const { t } = useTranslation('workspace')
  return (
    <span className="whitespace-nowrap text-xs tabular-nums text-ink-3">
      {t('quickLayout.gap', { mm: Math.round(candidate.page.h) })}
    </span>
  )
}
