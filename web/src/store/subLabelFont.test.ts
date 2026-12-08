/**
 * 新建子图标签（addSubLabels / makeSubLabel）的字体跟当前规范走（QA 1.0 P2-7）：
 * 规范限定了拉丁字体（课题组规范只接受衬线族）时，新标签不能一建出来就被预检判成「字体被替换」；
 * 规范没限定拉丁字体时，保持子图序号约定的无衬线加粗。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { literal } from '@/i18n'
import { buildSpec, runSpec } from '@/lib/preflight'
import { loadProfile, type PublicationProfile } from '@/lib/profile'
import { effectiveCanvasFamily } from '@/lib/typography'
import { emptyProject, type PanelObject, type TextObject } from '@/types/document'
import { addSubLabels, makeSubLabel } from './actions'
import { useDocumentStore } from './documentStore'

const s = () => useDocumentStore.getState()
const texts = () => s().doc.objects.filter((o): o is TextObject => o.type === 'text')
const panel = (id: string, x: number): PanelObject =>
  ({ id, type: 'panel', x, y: 10, w: 80, h: 60, fileId: `f_${id}`, fileKind: 'pdf', nativeW: 80, nativeH: 60, script: 'fig.py', overrides: [] }) as PanelObject

const fontIssues = () => {
  const spec = buildSpec(s().doc, {}, { byKey: {}, latest: {} })
  const profile = loadProfile(undefined, null)
  return runSpec(spec, profile).filter((i) => i.id === 'font-family-substituted')
}

beforeEach(async () => {
  localStorage.clear()
  await s().switchDocument(emptyProject(), 'd_sublabel_font')
})

describe('子图标签字体跟规范', () => {
  it('默认规范（只接受衬线族）：新标签不被判「字体被替换」', () => {
    s().commit(literal('放入'), (d) => {
      d.objects.push(panel('p1', 10), panel('p2', 100))
    })
    addSubLabels()
    expect(texts()).toHaveLength(2)
    expect(texts().every((t) => t.bold === true)).toBe(true)
    expect(fontIssues()).toEqual([])
  })

  it('规范没限定拉丁字体：仍是无衬线加粗', () => {
    const neutral: PublicationProfile = structuredClone(loadProfile(undefined, null))
    neutral.font_family = { latin: '', latin_accepted: [], latin_substitutes_flagged: [] } as PublicationProfile['font_family']
    s().commit(literal('绑定'), (d) => {
      d.profile = { id: 'x', snapshot: neutral } as never
      d.objects.push(panel('p1', 10))
    })
    addSubLabels()
    const [t] = texts()
    expect(effectiveCanvasFamily(t)).toBe('sans-serif')
    expect(t.fontFamily).toBe('sans-serif')
    expect(t.bold).toBe(true)
  })

  it('默认规范下 makeSubLabel（一键排版共用）同样不写无衬线', () => {
    const l = makeSubLabel(0, 0, 0)
    expect(l.fontFamily).toBeUndefined()
    expect(effectiveCanvasFamily(l)).toBe('serif')
  })
})
