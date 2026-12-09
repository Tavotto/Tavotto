/**
 * 「序号」按钮（`addSubLabels`）：落位只读精确 manifest 的内容外框；重复点按不叠加；
 * 移除旧序号与放新序号同一次 commit，⌘Z 一次回去；放不下时在状态栏说出来。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { formatMessage, literal } from '@/i18n'
import type { Manifest } from '@/lib/api'
import { emptyProject, type PanelObject, type TextObject } from '@/types/document'

// 面板有没有精确 manifest：用例按 id 控制
const manifests = new Map<string, Manifest>()

vi.mock('@/store/renderStore', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/store/renderStore')>()
  return { ...real, exactPanelManifest: (_s: unknown, p: PanelObject) => manifests.get(p.id) ?? null }
})

import { addSubLabels } from './actions'
import { useDocumentStore } from './documentStore'
import { useSelectionStore } from './selectionStore'
import { useUiStore } from './uiStore'

const s = () => useDocumentStore.getState()
const panel = (id: string, x: number, y: number): PanelObject =>
  ({
    id, type: 'panel', x, y, w: 80, h: 60, fileId: `f_${id}`, fileKind: 'pdf',
    nativeW: 80, nativeH: 60, script: 'fig.py', overrides: [],
  }) as PanelObject
const withInk = (id: string, ink: [number, number, number, number]) =>
  manifests.set(id, {
    stem: id,
    size_mm: [80, 60],
    elements: [{ gid: 'figure', role: 'figure', label: '整张图', bbox: [0, 0, 1, 1], ink_bbox: ink, editable: [], draggable: false }],
  } as unknown as Manifest)
const texts = () => s().doc.objects.filter((o): o is TextObject => o.type === 'text')
const statusText = () => formatMessage(useUiStore.getState().status)

beforeEach(async () => {
  manifests.clear()
  localStorage.clear()
  useSelectionStore.getState().clear()
  useUiStore.getState().setStatus(null)
  await s().switchDocument(emptyProject(), 'd_sublabels')
  s().commit(literal('页面'), (d) => {
    d.page.w = 220
    d.page.h = 170
  })
})

const seed = (...ps: PanelObject[]) =>
  s().commit(literal('放入'), (d) => {
    d.objects.push(...ps)
  })

describe('addSubLabels 落位', () => {
  it('有精确 manifest：序号在内容外框上方，不压内容；按阅读顺序编号并选中', () => {
    seed(panel('p1', 100, 40), panel('p2', 10, 40))
    withInk('p1', [0.1, 0.05, 0.98, 0.97])
    withInk('p2', [0.05, 0.05, 0.98, 0.97])
    addSubLabels()
    const t = texts()
    expect(t.map((x) => x.text)).toEqual(['(a)', '(b)'])
    // (a) 属于 x 更靠左的 p2：内容左缘 10 + 4 = 14；内容顶边 40 + 3 = 43，序号整体在它上方
    expect(t[0].x).toBeCloseTo(14)
    expect(t[0].y + 4.2).toBeLessThan(43)
    expect(t[1].x).toBeCloseTo(108)
    expect(useSelectionStore.getState().ids).toEqual(t.map((x) => x.id))
    expect(statusText()).toContain('已添加 2 个序号标签')
  })

  it('没有精确 manifest：不猜，放在可见框外侧左上', () => {
    seed(panel('p1', 100, 40))
    addSubLabels()
    const [a] = texts()
    expect(a.x).toBeCloseTo(100)
    expect(a.y).toBeLessThan(40)
  })

  it('放不下：保持原位置并在状态栏说出来', () => {
    seed(panel('p1', 1, 1))
    s().commit(literal('页边'), (d) => {
      d.page.margin = 3
    })
    addSubLabels()
    const [a] = texts()
    expect(a.x).toBeCloseTo(2.5)
    expect(a.y).toBeCloseTo(2)
    expect(statusText()).toBe('部分图尚无法确定内容范围，序号保持在图框内左上角。')
  })
})

describe('addSubLabels 全部候选都不合格', () => {
  it('有精确内容外框却放不下：放在候选 1，状态栏说「与图中文字重叠」', () => {
    seed(panel('p1', 1, 1))
    withInk('p1', [0, 0, 1, 1])
    s().commit(literal('页边'), (d) => {
      d.page.margin = 3
    })
    addSubLabels()
    expect(statusText()).toBe('部分序号与图中文字重叠。可增大图间距，或使用一键排版。')
  })
})

describe('addSubLabels 障碍', () => {
  it('旋转过的文字框按旋转后的可见范围当障碍，序号不与它相交', () => {
    seed(panel('p1', 100, 40))
    withInk('p1', [0.1, 0.1, 0.98, 0.97])
    // 一条 40×4 的文字，中心在 (111, 30)，转 90° 后可见范围是 4 宽 × 40 高（x 109..113、y 10..50），
    // 未旋转的盒（x 91..131、y 28..32）碰不到内容上方的序号位置，转过去才碰得到
    s().commit(literal('旋转的文字'), (d) => {
      d.objects.push({ id: 'rot', type: 'text', text: 'note', x: 91, y: 28, w: 40, h: 4, rotationDeg: 90 } as TextObject)
    })
    addSubLabels()
    const label = texts().find((t) => t.id !== 'rot')!
    const r = { x: 109, y: 10, w: 4, h: 40 }
    const hit = label.x < r.x + r.w && label.x + 6.3 > r.x && label.y < r.y + r.h && label.y + 4.2 > r.y
    expect(hit).toBe(false)
  })
})

describe('addSubLabels 重复点按', () => {
  it('不叠加：第二次点按先移除旧序号，数量不变；别的文字不动', () => {
    seed(panel('p1', 100, 40), panel('p2', 10, 40))
    withInk('p1', [0.05, 0.05, 0.98, 0.97])
    withInk('p2', [0.05, 0.05, 0.98, 0.97])
    s().commit(literal('备注'), (d) => {
      d.objects.push({ id: 'note', type: 'text', text: 'note', x: 150, y: 120, w: 20, h: 5 } as TextObject)
    })
    addSubLabels()
    const first = texts().filter((t) => t.text !== 'note')
    addSubLabels()
    const second = texts().filter((t) => t.text !== 'note')
    expect(second.map((t) => t.text)).toEqual(['(a)', '(b)'])
    expect(second.map((t) => [t.x, t.y])).toEqual(first.map((t) => [t.x, t.y]))
    expect(first.some((f) => second.some((x) => x.id === f.id))).toBe(false)
    expect(texts().some((t) => t.id === 'note')).toBe(true)
  })

  it('一次撤销：旧序号回来、新序号全部消失', () => {
    seed(panel('p1', 100, 40), panel('p2', 10, 40))
    withInk('p1', [0.05, 0.05, 0.98, 0.97])
    withInk('p2', [0.05, 0.05, 0.98, 0.97])
    addSubLabels()
    const firstIds = texts().map((t) => t.id)
    addSubLabels()
    expect(texts()).toHaveLength(2)
    s().undo()
    expect(texts().map((t) => t.id)).toEqual(firstIds)
    s().undo()
    expect(texts()).toHaveLength(0)
  })
})
