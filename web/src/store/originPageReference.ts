import { create } from 'zustand'
import { onCurrentProjectChange } from '@/lib/session'
import type { PreviewOwner } from '@/lib/previewOwner'
import type { PanelObject } from '@/types/document'

type PageReference =
  | { kind: 'thumbnail'; name: string; png: Blob }
  | { kind: 'comparison'; panelId: string; source: NonNullable<PanelObject['originProject']>; owner: PreviewOwner }

export const useOriginPageReference = create<{ reference: PageReference | null }>(() => ({ reference: null }))
export const showOriginPageReference = (reference: PageReference | null) => useOriginPageReference.setState({ reference })
onCurrentProjectChange(() => showOriginPageReference(null))
