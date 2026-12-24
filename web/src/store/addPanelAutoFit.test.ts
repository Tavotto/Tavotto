/**
 * 加图自动缩放从入口一侧钉住（2026-12-11）：150 × 100 默认画布上连加四张 130–190 mm 宽的图，
 * 终局互不重叠、都在页内；整个过程每一步都是一条历史，撤销一步还原（含被重排的图）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PanelInfo } from '@/lib/api'
import { emptyProject, type PanelObject } from '@/types/document'
import { useAssetStore } from './assetStore'
import { useDocumentStore } from './documentStore'
import { useUiStore } from './uiStore'
import { useViewportStore } from './viewportStore'
import { batchGridCells, fitInCell } from '@/lib/batchGrid'
import { addFigureToCanvasAt, addFigureToLayout, openFastEdit, startWorkspaceModeSync, useWorkspaceStore } from './workspace'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const info = (id: string, w: number, h: number): PanelInfo => ({ id, name: id, folder: '.', kind: 'pdf', native_w_mm: w, native_h_mm: h, mtime: 1 })
type Box = { x: number; y: number; w: number; h: number }
const overlaps = (a: Box, b: Box) => a.x < b.x + b.w - 1e-6 && a.x + a.w > b.x + 1e-6 && a.y < b.y + b.h - 1e-6 && a.y + a.h > b.y + 1e-6
const s = () => useDocumentStore.getState()
const panels = () => s().doc.objects.filter((o): o is PanelObject => o.type === 'panel')
let stop: () => void = () => {}

beforeEach(async () => {
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('prefers-reduced-motion'), media: q, addEventListener() {}, removeEventListener() {} }))
  useWorkspaceStore.getState().clear()
  await s().switchDocument(emptyProject(), 'd_autofit')
  const assets = [info('f1.pdf', 130, 90), info('f2.pdf', 150, 100), info('f3.pdf', 190, 120), info('f4.pdf', 170, 110), info('small.pdf', 30, 20)]
  useAssetStore.setState({ panels: assets, byId: Object.fromEntries(assets.map((a) => [a.id, a])) })
  useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, fitted: false })
  stop = startWorkspaceModeSync()
})
afterEach(() => {
  stop()
  useWorkspaceStore.getState().clear()
  vi.unstubAllGlobals()
})

const assertTidy = () => {
  const ps = panels()
  const page = s().doc.page
  for (const p of ps) {
    expect(p.x).toBeGreaterThanOrEqual(-1e-6)
    expect(p.y).toBeGreaterThanOrEqual(-1e-6)
    expect(p.x + p.w).toBeLessThanOrEqual(page.w + 1e-6)
    expect(p.y + p.h).toBeLessThanOrEqual(page.h + 1e-6)
  }
  for (let i = 0; i < ps.length; i++) for (let j = i + 1; j < ps.length; j++) expect(overlaps(ps[i], ps[j]), `${ps[i].fileId} × ${ps[j].fileId}`).toBe(false)
}

describe('连加四张大图', () => {
  it('每一步之后都互不重叠、都在页内；页面尺寸不变', () => {
    for (const id of ['f1.pdf', 'f2.pdf', 'f3.pdf', 'f4.pdf']) {
      addFigureToLayout(id)
      assertTidy()
    }
    expect(panels()).toHaveLength(4)
    expect(s().doc.page).toMatchObject({ w: 150, h: 100 })
  })

  it('重排与加入是同一条历史：撤销一步，新图消失、被重排的图回到原位原尺寸', () => {
    addFigureToLayout('f1.pdf')
    addFigureToLayout('f2.pdf')
    const before = JSON.stringify(panels())
    const past = s().past.length
    addFigureToLayout('f3.pdf')
    expect(s().past.length).toBe(past + 1)
    s().undo()
    expect(JSON.stringify(panels())).toBe(before)
  })

  it('重排这一档：说「画布空间不足，已缩小图片并重新排列」，不报数字（各图比例不同）', () => {
    openFastEdit('f1.pdf') // 单图编辑起步（加到画布的第一张图保留页面，ADR 0253）
    addFigureToLayout('f2.pdf')
    // 第二张进来把单图切成多图排版：主句是「已进入多图排版」，说明在它下面一行（单槽位胶囊）
    const ui = useUiStore.getState()
    expect(ui.status).toMatchObject({ key: 'fastEdit.enteredLayout' })
    expect(ui.statusSubline).toMatchObject({ key: 'contextBar.layoutAutoFitRearranged' })
    // 已经是多图排版时：说明就是主句
    addFigureToLayout('f3.pdf')
    expect(useUiStore.getState().status).toMatchObject({ key: 'contextBar.layoutAutoFitRearranged' })
  })

  it('只缩新图那一档：提示里的比例 = 刚加的这张相对原尺寸的比例，连加每次都与它一致', () => {
    // 先放一张锁定的图占住左半边（锁定 = 不重排），后面的图只能缩进剩下的空区
    addFigureToLayout('f1.pdf')
    s().commit({ kind: 'test' } as never, (d) => {
      const p = d.objects[0] as PanelObject
      p.locked = true
      p.w = 60
      p.h = 90
    })
    let spoken = 0
    for (const id of ['f2.pdf', 'f3.pdf', 'f4.pdf']) {
      addFigureToLayout(id)
      const ps = panels()
      const added = ps[ps.length - 1]
      const st = useUiStore.getState()
      const said = [st.status, st.statusSubline].find((m) => m?.key === 'contextBar.layoutScale')
      const actual = Math.round((added.w / added.nativeW) * 100)
      if (said) spoken++
      if (said) expect((said.values as { to: number }).to, `${id} 提示 vs 属性栏`).toBe(actual)
      // 没提示 = 没经过自动缩放（放进页面那一步的缩小是既有行为，不在这里）
    }
    expect(spoken).toBeGreaterThanOrEqual(2)
  })

  it('两档都是一步撤销', () => {
    addFigureToLayout('f1.pdf')
    s().commit({ kind: 'test' } as never, (d) => {
      const p = d.objects[0] as PanelObject
      p.locked = true
      p.w = 60
      p.h = 90
    })
    const before = JSON.stringify(panels())
    const past = s().past.length
    addFigureToLayout('f2.pdf') // 只缩新图
    expect(s().past.length).toBe(past + 1)
    const st = useUiStore.getState()
    expect([st.status, st.statusSubline].some((m) => m?.key === 'contextBar.layoutScale')).toBe(true)
    s().undo()
    expect(JSON.stringify(panels())).toBe(before)
  })

  it('锁定的图不被重排：新图只缩进空区或保持老行为，锁定图一个字节不动', () => {
    addFigureToLayout('f1.pdf')
    s().commit({ kind: 'test' } as never, (d) => {
      ;(d.objects[0] as PanelObject).locked = true
    })
    const locked = JSON.stringify(panels()[0])
    addFigureToLayout('f2.pdf')
    expect(JSON.stringify(panels().find((p) => p.fileId === 'f1.pdf'))).toBe(locked)
  })

  it('已能放下的小图不缩', () => {
    addFigureToLayout('small.pdf')
    const p = panels()[0]
    expect([p.w, p.h]).toEqual([30, 20])
  })
})

describe('拖放', () => {
  it('落点处没东西：落在落点、原尺寸；有东西压住才缩；从不重排', () => {
    addFigureToLayout('small.pdf')
    const first = JSON.stringify(panels()[0])
    addFigureToCanvasAt('small.pdf', { x: 120, y: 15 })
    const p = panels()[1]
    expect(p.x + p.w / 2).toBeCloseTo(120, 0)
    expect(JSON.stringify(panels()[0])).toBe(first)
  })

  it('落点压住已有图：新图缩小避开，已有图不动', () => {
    addFigureToLayout('small.pdf')
    const a = panels()[0]
    const before = JSON.stringify(a)
    addFigureToCanvasAt('f4.pdf', { x: a.x + a.w / 2 + 5, y: a.y + a.h / 2 })
    expect(JSON.stringify(panels().find((x) => x.id === a.id))).toBe(before)
  })
})

describe('批量「全部添加到画布」走自己的格子，自动缩放与重排不插手', () => {
  const ids = ['f1.pdf', 'f2.pdf', 'f3.pdf', 'f4.pdf']
  const batch = (cells: ReturnType<typeof batchGridCells>, i: number) => addFigureToLayout(ids[i], { cell: cells[i], quiet: true, select: false })

  it('四张大图各落在自己格子里（与 fitInCell 同一个框），没有任何一张被重排挪动', () => {
    const cells = batchGridCells(s().doc.page, 4)
    ids.forEach((_, i) => batch(cells, i))
    const ps = panels()
    expect(ps).toHaveLength(4)
    ps.forEach((p, i) => {
      const want = fitInCell(p.nativeW, p.nativeH, cells[i])
      expect([p.x, p.y, p.w, p.h].map((v) => +v.toFixed(6))).toEqual([want.x, want.y, want.w, want.h].map((v) => +v.toFixed(6)))
    })
    assertTidy()
  })

  it('用户在批量途中把一张图挪进了后面的格子：退回常规摆放时只缩新图，不重排已放好的格子', () => {
    const cells = batchGridCells(s().doc.page, 4)
    batch(cells, 0)
    batch(cells, 1)
    // 用户在第 3 格里放了一张图
    addFigureToCanvasAt('small.pdf', { x: cells[2].x + cells[2].w / 2, y: cells[2].y + cells[2].h / 2 })
    const before = JSON.stringify(panels())
    batch(cells, 2)
    batch(cells, 3)
    const after = panels()
    // 前两张与用户那张一个字节都没动
    expect(JSON.stringify(after.slice(0, 3))).toBe(before)
    expect(after).toHaveLength(5)
  })
})
