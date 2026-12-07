import { describe, expect, it } from 'vitest'
import type { CanvasObject, PanelObject } from '@/types/document'
import { arrangeCanvasOf, arrangeGridOf, canvasTargetOf, type CanvasTargetInput } from './layoutArrange'

const fig = (id: string, extra: Record<string, unknown> = {}): PanelObject =>
  ({ id, type: 'panel', x: 0, y: 0, w: 50, h: 40, fileId: `${id}.pdf`, fileKind: 'pdf', nativeW: 50, nativeH: 40, script: `${id}.py`, overrides: [], name: `名字-${id}`, ...extra }) as unknown as PanelObject
const text = (id: string): CanvasObject => ({ id, type: 'text', x: 0, y: 0, w: 10, h: 5, text: '机密文字' }) as unknown as CanvasObject

const input = (over: Partial<CanvasTargetInput> = {}): CanvasTargetInput => ({
  objects: [fig('a'), fig('b'), fig('c')],
  selectedIds: [],
  elementPanelId: null,
  vectorSelCount: 0,
  panelResolved: false,
  embedded: false,
  enabled: true,
  hasRef: false,
  ...over,
})
const ids = (t: ReturnType<typeof canvasTargetOf>) => t?.scope.map((p) => p.id)

describe('目标是不是整张画布', () => {
  it('没选任何东西、可编辑的图 ≥ 2：范围是全部', () => {
    const t = canvasTargetOf(input())
    expect(ids(t)).toEqual(['a', 'b', 'c'])
    expect(t?.selected).toBe(false)
  })
  it('选中 ≥ 2 张：范围只是所选的', () => {
    const t = canvasTargetOf(input({ selectedIds: ['b', 'c'] }))
    expect(ids(t)).toEqual(['b', 'c'])
    expect(t?.selected).toBe(true)
  })
  it('选中恰好 1 张：不是画布（那张图是目标，照旧）', () => {
    expect(canvasTargetOf(input({ selectedIds: ['b'] }))).toBeNull()
  })
  it('画布上只有 1 张可编辑的图、什么都没选：不是画布', () => {
    expect(canvasTargetOf(input({ objects: [fig('a')] }))).toBeNull()
    expect(canvasTargetOf(input({ objects: [] }))).toBeNull()
  })
  it('已经有目标图 / 图内编辑中：不是画布', () => {
    expect(canvasTargetOf(input({ panelResolved: true }))).toBeNull()
    expect(canvasTargetOf(input({ elementPanelId: 'a' }))).toBeNull()
  })
  it('混选（图 + 矢量对象）：矢量助手优先，不是画布', () => {
    expect(canvasTargetOf(input({ objects: [fig('a'), fig('b'), text('t1')], selectedIds: ['a', 'b', 't1'], vectorSelCount: 1 }))).toBeNull()
  })
  it('选中的图里不可编辑的不算数：2 张里只有 1 张可编辑 = 不是画布', () => {
    const o = [fig('a'), fig('b', { script: null }), fig('c', { fileKind: 'raster' })]
    expect(canvasTargetOf(input({ objects: o, selectedIds: ['a', 'b'] }))).toBeNull()
    expect(canvasTargetOf(input({ objects: o, selectedIds: ["a", "b", "c"] }))).toBeNull()
  })
  it('隐藏 / 没脚本 / 位图 / 来源驱动的图不进范围', () => {
    const o = [fig('a'), fig('b'), fig('h', { hidden: true }), fig('n', { script: null }), fig('r', { fileKind: 'raster' }), fig('s', { artifactValidation: { kind: 'x' } })]
    const t = canvasTargetOf(input({ objects: o }))
    expect(ids(t)).not.toContain('h')
    expect(ids(t)).not.toContain('n')
    expect(ids(t)).not.toContain('r')
  })
  it('内嵌画布 / 开关关着 / 输入框附了参考图：都不是', () => {
    expect(canvasTargetOf(input({ embedded: true }))).toBeNull()
    expect(canvasTargetOf(input({ enabled: false }))).toBeNull()
    expect(canvasTargetOf(input({ hasRef: true }))).toBeNull()
  })
})

describe('画布载荷', () => {
  it('只有不隐藏的子图外框：没有显示名、没有序号标签以外的非子图对象', () => {
    const c = arrangeCanvasOf({ page: { w: 180, h: 120 }, objects: [fig('a'), fig('h', { hidden: true }), text('t1'), fig('b', { groupNames: { g: '机密组名' } })] } as never, 'c1')
    expect(c.objects.map((o) => (o as { id: string }).id)).toEqual(['a', 'b'])
    const blob = JSON.stringify(c)
    expect(blob).not.toContain('名字-a')
    expect(blob).not.toContain('机密')
    expect(blob).toContain('a.pdf')
  })
  it('「(a)」形的序号标签只给位置与标签文字；别的画布文字一个字都不给', () => {
    const label = { id: 'l1', type: 'text', x: 1, y: 2, w: 5, h: 4, text: ' (a) ', fontFamily: 'SECRET-FONT' }
    const free = { id: 't2', type: 'text', x: 1, y: 2, w: 5, h: 4, text: '机密自由文字' }
    const c = arrangeCanvasOf({ page: { w: 180, h: 120 }, objects: [fig('a'), label, free, { ...label, id: 'l2', hidden: true }] } as never, 'c1')
    expect(c.objects).toContainEqual({ id: 'l1', type: 'text', x: 1, y: 2, w: 5, h: 4, text: '(a)' })
    expect(c.objects).toHaveLength(2)
    const blob = JSON.stringify(c)
    expect(blob).not.toContain('机密')
    expect(blob).not.toContain('SECRET-FONT')
  })
  it('网格记忆失效（图挪过）就不带', () => {
    const doc = { objects: [fig('a'), fig('b')], quickLayout: { rows: 1, cols: 2, cells: { a: [0, 0], b: [0, 1] }, colRatios: [1, 1], rowRatios: [1], boxes: { a: [0, 0, 50, 40], b: [60, 0, 50, 40] } } } as never
    expect(arrangeGridOf(doc)).toBeUndefined()
  })
})
