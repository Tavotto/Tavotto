import { t as translate } from '@/i18n'
import type { LayoutCandidate } from './types'

/** 有专名的个数（「两列」「四图一行」）；更多的用带数字的通用说法 */
const NAMED = [2, 3, 4, 5] as const

export function candidateName(c: LayoutCandidate): string {
  switch (c.nameCode) {
    case 'columns':
    case 'rows':
    case 'one_row': {
      const count = c.nameCode === 'rows' ? c.rows : c.columns
      const named = NAMED.find((n) => n === count)
      return named ? translate(`quickLayout.panel.name.${c.nameCode}.${named}`, { ns: 'workspace' }) : translate(`quickLayout.panel.name.${c.nameCode}.other`, { ns: 'workspace', n: count })
    }
    case 'composite_right':
      return translate('quickLayout.panel.name.composite_right', { ns: 'workspace' })
    case 'fill':
      return translate('quickLayout.panel.name.fill', { ns: 'workspace' })
    case 'grouped':
      return translate('quickLayout.panel.name.grouped', { ns: 'workspace' })
    default:
      return ''
  }
}

/** 名称后的灰色小字：调换过先后的跟「重编序号」，推荐那张跟「推荐」（没有名称的不标推荐） */
export const noteKey = (c: LayoutCandidate) => (c.renumber ? 'relabeled' : c.recommended && candidateName(c) ? 'recommended' : null)

/** 读屏名称：名称、小字、页高 */
export function candidateLabel(c: LayoutCandidate): string {
  const note = noteKey(c)
  return [candidateName(c), note && translate(`quickLayout.panel.${note}`, { ns: 'workspace' }), c.preview && translate('quickLayout.panel.pageHeight', { ns: 'workspace', mm: Math.round(c.page.h) })]
    .filter(Boolean)
    .join(translate('quickLayout.panel.labelSep', { ns: 'workspace' }))
}
