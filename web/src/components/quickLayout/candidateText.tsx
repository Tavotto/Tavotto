import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import type { LayoutCandidate } from './types'

/** 有专名的个数（「两列」「四图一行」）；更多的用带数字的通用说法 */
const NAMED = [2, 3, 4, 5] as const

export function candidateName(t: TFunction<'workspace'>, c: LayoutCandidate): string {
  switch (c.nameCode) {
    case 'columns':
    case 'rows':
    case 'one_row': {
      const count = c.nameCode === 'rows' ? c.rows : c.columns
      const named = NAMED.find((n) => n === count)
      return named ? t(`quickLayout.panel.name.${c.nameCode}.${named}`) : t(`quickLayout.panel.name.${c.nameCode}.other`, { n: count })
    }
    default:
      return t(`quickLayout.panel.name.${c.nameCode}`)
  }
}

/** 名称后的灰色小字：调换过先后的跟「重编序号」，推荐那张跟「推荐」 */
const noteKey = (c: LayoutCandidate) => (c.renumber ? 'relabeled' : c.recommended ? 'recommended' : null)

/** 读屏名称：名称、小字、页高 */
export function candidateLabel(t: TFunction<'workspace'>, c: LayoutCandidate): string {
  const note = noteKey(c)
  return [candidateName(t, c), note && t(`quickLayout.panel.${note}`), c.preview && t('quickLayout.panel.pageHeight', { mm: Math.round(c.page.h) })]
    .filter(Boolean)
    .join(t('quickLayout.panel.labelSep'))
}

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
