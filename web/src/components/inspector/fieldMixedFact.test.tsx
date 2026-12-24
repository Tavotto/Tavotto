/**
 * 引擎说「这个元素的成员取值不一样」（`field.mixed`）时，属性栏写「多个值」。
 *
 * 坏掉之后会怎样：三种颜色的散点显示成第一种颜色，用户以为整组就是这个颜色，改一下就全抹平。
 * 刚写了新值、渲染没回来时以新值为准；成员另有单独修改时，渲染回来仍是「多个值」。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { EditableField, Manifest, ManifestElement } from '@/lib/api'
import { literal } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { seedExactRender } from '@/test/renderFixtures'
import { emptyProject, type PanelObject, type PanelOverride } from '@/types/document'
import { ElementInspector } from './ElementInspector'
import { foldValue, type FoldReader } from './presentation/foldSummary'
import { commonTextFields, fieldMixed, readAcross } from './textStyleModel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: vi.fn(async () => new Promise(() => {})),
}))
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
;(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const GID = 'axes_0.scatter_0'
const scatter = (mixed: boolean): ManifestElement => {
  const m = mixed ? { mixed: true } : {}
  return {
    gid: GID,
    role: 'scatter',
    label: 's',
    bbox: [0, 0, 1, 1],
    editable: [
      { prop: 'facecolor', type: 'color', value: '#ff0000', ...m },
      { prop: 'size', type: 'number', value: 170, min: 1, max: 400, step: 1, ...m },
      { prop: 'alpha', type: 'number', value: 1, min: 0, max: 1, step: 0.05, ...m },
      { prop: 'visible', type: 'bool', value: true, ...m },
    ] as EditableField[],
  } as unknown as ManifestElement
}
const panelWith = (overrides: PanelOverride[]) =>
  ({ id: 'p1', type: 'panel', x: 0, y: 0, w: 80, h: 60, fileId: 'F.pdf', overrides }) as unknown as PanelObject

let root: Root
let host: HTMLDivElement

async function show(mixed: boolean) {
  const panel = panelWith([])
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_mixed')
  useDocumentStore.getState().commit(literal('加面板'), (d) => { d.objects.push(panel) })
  const el = scatter(mixed)
  seedExactRender(panel, { stem: 'F', size_mm: [80, 60], elements: [el] } as unknown as Manifest)
  useSelectionStore.getState().clear()
  useInspectorPrefs.setState({ moreOpen: { scatter: true }, advancedOpen: { scatter: true } })
  useUiStore.setState({ elementPanelId: 'p1', selectedGids: [GID] })
  await act(async () => {
    root.render(<TooltipProvider><ElementInspector panel={panel} /></TooltipProvider>)
  })
}

beforeEach(() => {
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

const placeholders = () => [...host.querySelectorAll('input')].filter((i) => i.placeholder === '多个值')

describe('一个元素内部的「多个值」', () => {
  it('颜色、大小、不透明度、显示都写「多个值」，不拿第一个成员冒充', async () => {
    await show(true)
    expect(host.querySelector('[data-prop="facecolor"] [data-mixed]')).not.toBeNull()
    expect(placeholders().map((i) => i.closest('[data-prop]')?.getAttribute('data-prop'))).toEqual(['size', 'alpha'])
    expect(host.querySelector('[aria-checked="mixed"]')).not.toBeNull()
    expect([...host.querySelectorAll('input')].map((i) => i.value)).not.toContain('170')
  })

  it('全体一致时照常显示数值', async () => {
    await show(false)
    expect(host.querySelector('[data-mixed]')).toBeNull()
    expect(placeholders()).toHaveLength(0)
    expect(host.querySelector('[aria-checked="mixed"]')).toBeNull()
  })

  it('刚写的新值先算统一；带着它画出来仍标 mixed（有成员单独改过）就照实说', () => {
    const at = (value: unknown) => panelWith([{ gid: GID, prop: 'alpha', value }])
    // 组上写 0.5、第一个成员又单独改成 0.2：清单的 value 是成员的 0.2，不等于组上的 override
    const el = scatter(true)
    seedExactRender(at(0.5), { stem: 'F', size_mm: [80, 60], elements: [el] } as unknown as Manifest)
    expect(fieldMixed(at(0.5), el, 'alpha')).toBe(true)
    // 新写的值还没画出来：这份清单说的是改之前
    expect(fieldMixed(at(0.8), el, 'alpha')).toBe(false)
    expect(fieldMixed(panelWith([]), el, 'alpha')).toBe(true)
  })

  it('跟随另一条属性的字段：带着那条修改画出来仍标 mixed 就照实说', () => {
    const at = (value: unknown) => panelWith([{ gid: GID, prop: 'facecolor', value }])
    const el = { ...scatter(false), editable: [{ prop: 'edgecolor', type: 'color', value: '#111111', mixed: true, follows: 'facecolor' }] } as ManifestElement
    seedExactRender(at('#00ff00'), { stem: 'F', size_mm: [80, 60], elements: [el] } as unknown as Manifest)
    expect(fieldMixed(at('#00ff00'), el, 'edgecolor')).toBe(true)
    expect(fieldMixed(at('#0000ff'), el, 'edgecolor')).toBe(false)
  })

  it('收起的「字体与颜色」摘要不写第一个刻度的字体', () => {
    const f = { prop: 'fontfamily', type: 'enum', value: 'serif', options: ['serif'] } as EditableField
    const fold = { spec: { id: 'fontcolor', labelKey: 'x', props: ['fontfamily'] }, fields: [f] } as unknown as Parameters<typeof foldValue>[0]
    const reader = (mixed: boolean): FoldReader => ({
      read: () => 'serif', fieldOf: (p) => (p === 'fontfamily' ? f : undefined), isMixed: (p) => mixed && p === 'fontfamily',
    })
    expect(foldValue(fold, reader(true))).toBe('多个值')
    expect(foldValue(fold, reader(false))).not.toBe('多个值')
  })

  it('批量读值也认这条事实', () => {
    const el = { ...scatter(false), editable: [{ prop: 'fontsize', type: 'number', value: 9, mixed: true }] } as ManifestElement
    expect(readAcross(panelWith([]), [el], 'fontsize', commonTextFields([el]))).toEqual({ kind: 'mixed' })
  })
})
