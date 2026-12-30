import { describe, expect, it } from 'vitest'
import type { PanelInfo } from '@/lib/api'
import { sourceOverridesOf, userEditCount } from '@/lib/overrideCounts'
import { addPanel } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { emptyProject, type PanelObject } from '@/types/document'

const OWN = [{ gid: 'axes_0', prop: 'spine_top_color', value: '#111111' }]
const EDIT = { gid: 'axes_0.lines_0', prop: 'color', value: '#c0392b' }
const info = (source?: typeof OWN): PanelInfo => ({
  id: 'back.svg', name: 'back', folder: '', kind: 'svg', native_w_mm: 80, native_h_mm: 60,
  imported_chart: {
    chart: { model: { scene_digest: 'a'.repeat(64) }, binding: {} } as never,
    overrides: [...OWN, EDIT],
    omissions: [],
    ...(source ? { source_overrides: source } : {}),
  },
} as unknown as PanelInfo)
const added = (source?: typeof OWN) => {
  useDocumentStore.setState({ doc: emptyProject().canvases[0] } as never)
  addPanel(info(source))
  return useDocumentStore.getState().doc.objects[0] as PanelObject
}

describe('可编辑 SVG 带回来的图自带样式', () => {
  it('只有与它不同的才算用户改的', () => {
    const panel = added(OWN)
    expect(sourceOverridesOf(panel)).toEqual(OWN)
    expect(userEditCount(panel.overrides, sourceOverridesOf(panel))).toBe(1)
  })
  it('文件里没记就照原样全数，不猜', () => {
    const panel = added()
    expect(sourceOverridesOf(panel)).toBeUndefined()
    expect(userEditCount(panel.overrides, sourceOverridesOf(panel))).toBe(2)
  })
})
