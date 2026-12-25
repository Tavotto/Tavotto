/**
 * 推荐配色的界面与写回（ADR 0210 方向 A）：
 *
 * 1. 入口随 1.0 默认开：样式面板画布档里有「配色」一节（总开关撤回后开发键才能打开）。
 * 2. 选用一套方案 = 一次 commit：两张图里同名的组同色，色键表进文档，⌘Z 一次全部回去。
 * 3. 手改过颜色的系列不动，并说出来；画布样式写的颜色归配色接手，从样式登记里注销。
 * 4. 对照组只建议中性灰，点了才生效；同名不同身份的组第一次上色时问一次要不要并。
 * 5. 选过推荐配色的画布，样式的配色循环不再上色（`planStyle`）。
 * 6. 弹层里 ↑↓ 只改底部预览，不写文档；色觉预览只改显示。
 */
import { act } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createRoot, type Root } from 'react-dom/client'
import { literal } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { Manifest, ManifestElement, ProfileRecord } from '@/lib/api'
import { PALETTES, paletteById, paletteSource } from '@/lib/palette/catalog'
import { cvdFilterValues } from '@/lib/palette/cvd'
import { PALETTE_UI_DEV_KEY, RECOMMENDED_PALETTE_UI, paletteUi } from '@/lib/paletteUi'
import { colorForSlot } from '@/lib/palette/rank'
import { canvasSlots } from '@/lib/palette/colorKeys'
import { planStyle } from '@/lib/stylePresets'
import { planAgentMerge } from '@/lib/agentMerge'
import { applyCanvasVersion } from '@/store/canvasVersionRecipe'
import { useAssetStore } from '@/store/assetStore'
import { cvdFilterRef, useCvdPreviewStore } from '@/store/cvdPreviewStore'
import { setWindowHold, useDocumentStore } from '@/store/documentStore'
import { registerGesture } from '@/store/gestureCoordinator'
import { applyPaletteScheme, canvasPaletteState, planPaletteSchemePreview, setPaletteGroupNeutral } from '@/store/paletteActions'
import {
  markPalettePreviewUnavailable,
  palettePreviewGen,
  palettePreviewHeld,
  resetPalettePreview,
} from '@/store/palettePreviewStore'
import { useProfileStore } from '@/store/profileStore'
import { useUiStore } from '@/store/uiStore'
import { seedExactRender } from '@/test/renderFixtures'
import { requireOne } from '@/test/requireOne'
import { emptyProject, type PanelObject, type PanelOverride } from '@/types/document'
import { CanvasPaletteSection, SchemeLabel } from './CanvasPaletteSection'
import { CanvasStyleLayer } from './CanvasStyleLayer'

// 这里只看写回与界面；真去渲染会拿桩出来的空回复覆盖掉种好的 manifest
const { rendered } = vi.hoisted(() => ({ rendered: [] as string[] }))
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: (p: { id: string }) => void rendered.push(p.id),
}))

Element.prototype.scrollIntoView ??= function scrollIntoView() {}

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

/** 假的身份摘要：同名同摘要、不含原文（真摘要是 sha256 的前 16 位） */
const id = (label: string) => {
  let h = 2166136261
  for (const ch of label) h = Math.imul(h ^ ch.codePointAt(0)!, 16777619) >>> 0
  return `l1:${h.toString(16).padStart(8, '0')}${(h ^ 0xa5a5a5a5).toString(16).padStart(8, '0')}`
}

const line = (gid: string, label: string, color = '#1f77b4'): ManifestElement =>
  ({
    gid,
    role: 'line',
    label: gid,
    identity: id(label),
    bbox: [0, 0, 1, 1],
    draggable: false,
    editable: [
      { prop: 'color', type: 'color', value: color },
      { prop: 'label', type: 'text', value: label },
    ],
  }) as unknown as ManifestElement

const manifest = (labels: string[], colors: string[] = []): Manifest =>
  ({
    stem: 'f',
    size_mm: [80, 60],
    elements: [
      { gid: 'axes_0', role: 'axes', label: 'ax', bbox: [0, 0, 1, 1], editable: [], draggable: false },
      ...labels.map((l, i) => line(`axes_0.lines_${i}`, l, colors[i])),
    ],
  }) as unknown as Manifest

const panel = (pid: string, overrides: PanelOverride[] = []): PanelObject => ({
  id: pid,
  type: 'panel',
  fileId: `${pid}.pdf`,
  fileKind: 'pdf',
  script: `${pid}.py`,
  name: pid,
  nativeW: 80,
  nativeH: 60,
  x: 0,
  y: 0,
  w: 80,
  h: 60,
  overrides,
})

const s = () => useDocumentStore.getState()
const panelOf = (pid: string) => s().doc.objects.find((o) => o.id === pid) as PanelObject
const colorOf = (pid: string, gid: string) =>
  panelOf(pid).overrides.filter((o) => o.gid === gid && o.prop === 'color').at(-1)?.value

/** 两张图：A 里 Control、Drug A；B 里顺序反过来（同名的组跨图同色，与顺序无关） */
async function seed(opts: { overridesB?: PanelOverride[]; labelsB?: string[]; colorsA?: string[]; colorsB?: string[] } = {}) {
  await s().switchDocument(emptyProject(), `d_palette_${Math.random().toString(36).slice(2)}`)
  const a = panel('A')
  const b = panel('B', opts.overridesB ?? [])
  s().commit(literal('准备'), (d) => {
    d.objects = [{ ...a }, { ...b }]
  })
  useAssetStore.setState({ byId: { 'A.pdf': { id: 'A.pdf', mtime: 1 }, 'B.pdf': { id: 'B.pdf', mtime: 1 } } } as never)
  seedExactRender(panelOf('A'), manifest(['Control', 'Drug A'], opts.colorsA))
  seedExactRender(panelOf('B'), manifest(opts.labelsB ?? ['Drug A', 'Control'], opts.colorsB))
}

let container: HTMLDivElement
let root: Root

async function mount(node: React.ReactNode) {
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root.render(<TooltipProvider>{node}</TooltipProvider>)
  })
}

const q = <T extends Element = HTMLElement>(sel: string) => document.body.querySelector<T>(sel)
const qa = (sel: string) => [...document.body.querySelectorAll<HTMLElement>(sel)]

beforeEach(() => {
  rendered.length = 0
  localStorage.removeItem(PALETTE_UI_DEV_KEY)
  useCvdPreviewStore.setState({ vision: 'normal' })
  useProfileStore.setState({ styles: [], loaded: true, error: null })
  useUiStore.setState({ confirm: null })
  resetPalettePreview()
})

afterEach(async () => {
  await act(async () => root?.unmount())
  container?.remove()
  localStorage.removeItem(PALETTE_UI_DEV_KEY)
})

describe('入口开关', () => {
  it('默认开着（维护者 2026-11-30 同意随 1.0）：不设开发键，画布档里就有「配色」一节', async () => {
    expect(RECOMMENDED_PALETTE_UI).toBe(true)
    expect(localStorage.getItem(PALETTE_UI_DEV_KEY)).toBeNull()
    expect(paletteUi()).toBe(true)
    await seed()
    await mount(<CanvasStyleLayer />)
    expect(q('[data-palette-section]')).not.toBeNull()
  })
})

describe('选用方案：一次 commit、同名同色', () => {
  it('两张图里同名的组同色，色键表进文档，撤销一次全部回去', async () => {
    await seed()
    const before = JSON.stringify(s().doc.objects)
    const r = applyPaletteScheme('okabe-ito')
    expect(r).toEqual({ written: 4, skipped: 0, uncolored: 0 })
    const okabe = paletteById('okabe-ito')!.colors
    // 槽按第一次见到的顺序分：Control = 0，Drug A = 1；B 里顺序反过来也同色
    expect(colorOf('A', 'axes_0.lines_0')).toBe(okabe[0])
    expect(colorOf('A', 'axes_0.lines_1')).toBe(okabe[1])
    expect(colorOf('B', 'axes_0.lines_1')).toBe(okabe[0])
    expect(colorOf('B', 'axes_0.lines_0')).toBe(okabe[1])
    const table = s().doc.colorKeys!
    expect(table.scheme).toBe('okabe-ito')
    expect(table.keys.map((k) => k.slot)).toEqual([0, 1])
    expect(table.owned).toHaveLength(4)
    expect([...new Set(rendered)].sort()).toEqual(['A', 'B'])
    // 文档里不存 label 原文
    expect(JSON.stringify(table)).not.toContain('Control')

    s().undo()
    expect(JSON.stringify(s().doc.objects)).toBe(before)
    expect(s().doc.colorKeys).toBeUndefined()
  })

  it('换方案只换颜色，组与槽不动；配色自己写的颜色不算手改', async () => {
    await seed()
    applyPaletteScheme('okabe-ito')
    const r = applyPaletteScheme('tol.bright')
    expect(r?.skipped).toBe(0)
    const tol = paletteById('tol.bright')!.colors
    expect(colorOf('B', 'axes_0.lines_1')).toBe(tol[0])
    expect(s().doc.colorKeys!.keys.map((k) => k.slot)).toEqual([0, 1])
  })

  it('手改过颜色的系列不动，并数出来', async () => {
    await seed({ overridesB: [{ gid: 'axes_0.lines_1', prop: 'color', value: '#ff00ff' }] })
    const r = applyPaletteScheme('okabe-ito')
    expect(r?.skipped).toBe(1)
    expect(colorOf('B', 'axes_0.lines_1')).toBe('#ff00ff')
  })

  it('画布样式写的颜色归配色接手，并从样式的登记里注销', async () => {
    await seed({ overridesB: [{ gid: 'axes_0.lines_1', prop: 'color', value: '#123456' }] })
    s().commit(literal('样式登记'), (d) => {
      d.style = {
        id: 's1',
        name: 'S',
        snapshot: {} as never,
        owned: { 'B@B.pdf': { 'axes_0.lines_1': { color: { value: '#123456' } } } },
      } as never
    })
    const r = applyPaletteScheme('okabe-ito')
    expect(r?.skipped).toBe(0)
    expect(colorOf('B', 'axes_0.lines_1')).toBe(paletteById('okabe-ito')!.colors[0])
    expect(s().doc.style?.owned).toBeUndefined()
  })
})

describe('样式登记的让渡不看颜色变没变', () => {
  it('样式写的颜色恰好就是这套方案那一格：不写 patch，但同样从样式的登记里注销（Codex #2231）', async () => {
    // 先算出 B 的 lines_1（Control）在这套方案里落到哪一格颜色
    await seed()
    const g = canvasPaletteState(s().doc).groups.find((x) =>
      x.series.some((r) => r.panelId === 'B' && r.gid === 'axes_0.lines_1'),
    )!
    const color = colorForSlot(g.slot, paletteById('okabe-ito')!)!
    await seed({ overridesB: [{ gid: 'axes_0.lines_1', prop: 'color', value: color }] })
    s().commit(literal('样式登记'), (d) => {
      d.style = {
        id: 's1',
        name: 'S',
        snapshot: {} as never,
        owned: { 'B@B.pdf': { 'axes_0.lines_1': { color: { value: color } } } },
      } as never
    })
    const linesOf = () => panelOf('B').overrides.filter((o) => o.gid === 'axes_0.lines_1').length
    const before = linesOf()
    const r = applyPaletteScheme('okabe-ito')
    expect(r?.skipped).toBe(0)
    expect(colorOf('B', 'axes_0.lines_1')).toBe(color)
    // 颜色没变：这一格不写 patch
    expect(linesOf()).toBe(before)
    // 归配色了：样式那边不再登记，脚本原色变了样式也不会让位删掉它
    expect(s().doc.style?.owned).toBeUndefined()
    expect(s().doc.colorKeys?.owned.some((o) => o.panel === 'B' && o.gid === 'axes_0.lines_1')).toBe(true)
    // 一步撤销：登记回来
    s().undo()
    expect(s().doc.style?.owned?.['B@B.pdf']?.['axes_0.lines_1']?.color).toBeTruthy()
  })
})

describe('柱形系列：单根柱手改过的不被清掉', () => {
  it('系列的填充色盖着各根柱；某根柱手改过，整条系列跳过，那根柱的颜色还在（Codex #2271）', async () => {
    await seed()
    const bars = (gid: string, label: string) =>
      ({
        gid,
        role: 'bar_series',
        label: gid,
        identity: line(gid, label).identity,
        bbox: [0, 0, 1, 1],
        draggable: false,
        editable: [
          { prop: 'facecolor', type: 'color', value: '#1f77b4' },
          { prop: 'label', type: 'text', value: label },
        ],
        alias_covers: { facecolor: { facecolor: [`${gid}.patch_0`, `${gid}.patch_1`] } },
      }) as unknown as ManifestElement
    const bar = (gid: string) =>
      ({ gid, role: 'bar', label: gid, bbox: [0, 0, 1, 1], draggable: false, editable: [{ prop: 'facecolor', type: 'color', value: '#1f77b4' }] }) as unknown as ManifestElement
    s().commit(literal('手改一根柱'), (d) => {
      const b = d.objects.find((o) => o.id === 'B') as PanelObject
      b.overrides = [{ gid: 'axes_0.bars_0.patch_1', prop: 'facecolor', value: '#ff00ff' }]
    })
    seedExactRender(panelOf('B'), {
      stem: 'f',
      size_mm: [80, 60],
      elements: [
        { gid: 'axes_0', role: 'axes', label: 'ax', bbox: [0, 0, 1, 1], editable: [], draggable: false },
        bars('axes_0.bars_0', 'Control'),
        bar('axes_0.bars_0.patch_0'),
        bar('axes_0.bars_0.patch_1'),
        bars('axes_0.bars_1', 'Drug A'),
        bar('axes_0.bars_1.patch_0'),
        bar('axes_0.bars_1.patch_1'),
      ],
    } as unknown as Manifest)
    const r = applyPaletteScheme('okabe-ito')
    expect(r?.skipped).toBe(1)
    const face = (gid: string) => panelOf('B').overrides.filter((o) => o.gid === gid && o.prop === 'facecolor').at(-1)?.value
    // 用户那根柱的颜色还在，它所在的系列没写
    expect(face('axes_0.bars_0.patch_1')).toBe('#ff00ff')
    expect(face('axes_0.bars_0')).toBeUndefined()
    // 另一条没人动过的柱形系列照常上色
    expect(face('axes_0.bars_1')).toBeTruthy()
  })
})

describe('中性对照与合并只建议', () => {
  it('Control 只是建议中性灰；点了才变灰，再点回到数字槽', async () => {
    await seed()
    applyPaletteScheme('okabe-ito')
    const st = canvasPaletteState(s().doc)
    const control = st.groups.find((g) => g.name === 'Control')!
    expect(control.suggestNeutral).toBe(true)
    expect(control.slot).toBe(0)
    setPaletteGroupNeutral(control.key, true)
    expect(colorOf('A', 'axes_0.lines_0')).toBe('#A6A6A6')
    expect(colorOf('B', 'axes_0.lines_1')).toBe('#A6A6A6')
    setPaletteGroupNeutral(control.key, false)
    expect(colorOf('A', 'axes_0.lines_0')).toBe(paletteById('okabe-ito')!.colors[0])
  })

  it('第一次上色时同名不同写法的组默认分开、不先问；点该组的「并入」才同色', async () => {
    localStorage.setItem(PALETTE_UI_DEV_KEY, '1')
    await seed({ labelsB: ['Drug A', 'control'] })
    await mount(<CanvasPaletteSection />)
    expect(qa('[data-palette-group]')).toHaveLength(3)
    await act(async () => {
      q('[data-palette-scheme] [data-select-trigger]')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await act(async () => {
      q('[data-select-option="okabe-ito"]')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(useUiStore.getState().confirm, '不再先问').toBeNull()
    expect(qa('[data-palette-group]')).toHaveLength(3)
    expect(colorOf('B', 'axes_0.lines_1')).not.toBe(colorOf('A', 'axes_0.lines_0'))
    const merge = qa('[data-palette-action]').filter((b) => b.getAttribute('data-palette-action') !== null && b.textContent?.includes('Control') && !b.textContent?.includes('中性'))
    expect(merge, '同名组上有「并入」').toHaveLength(1)
    await act(async () => merge[0].dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(colorOf('B', 'axes_0.lines_1')).toBe(colorOf('A', 'axes_0.lines_0'))
    expect(qa('[data-palette-group]')).toHaveLength(2)
  })
})

describe('组名里的数学写法', () => {
  it('组名按图例项同一套显示（O$_2$ → O₂），不露出源码', async () => {
    localStorage.setItem(PALETTE_UI_DEV_KEY, '1')
    await seed({ labelsB: ['O$_2$ plasma', 'Control'] })
    await mount(<CanvasPaletteSection />)
    const names = qa('[data-palette-group]').map((g) => g.textContent ?? '')
    expect(names.some((n) => n.includes('O₂ plasma'))).toBe(true)
    expect(names.some((n) => n.includes('$'))).toBe(false)
  })
})

describe('弹层预览与色觉预览只改显示', () => {
  it('↑↓ 只换底部预览，不写文档；回车才选用', async () => {
    localStorage.setItem(PALETTE_UI_DEV_KEY, '1')
    await seed()
    await mount(<CanvasPaletteSection />)
    const before = JSON.stringify(s().doc)
    // 还没选方案：面板上只有一条「原图配色」，圆点是图上此刻的真实颜色（不拿一套没生效的颜色冒充现状）
    expect(qa('[data-palette-current]')).toHaveLength(1)
    expect(q('[data-palette-current]')?.textContent).toBe('原图配色')
    expect(qa('[data-palette-group] [data-palette-dot] > *').some((d) => !!d.style.background)).toBe(true)
    await act(async () => {
      q('[data-palette-scheme] [data-select-trigger]')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(qa('[data-select-group]').map((e) => e.dataset.selectGroup)[0]).toBe('适合这张画布')
    // 每一套的来源在悬停里；键位提示一直在弹层底部
    expect(q('[data-palette-option="okabe-ito"]')?.getAttribute('title')).toBeTruthy()
    expect(q('[data-palette-footer]')?.textContent).toContain('↑↓')
    const search = q<HTMLInputElement>('[data-select-search]')!
    // 底部只有一行不随高亮项变的键位提示：↑↓ 时弹层不长不缩，列表不会跳
    const footerBefore = q('[data-palette-footer]')!.outerHTML
    await act(async () => {
      search.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    })
    expect(q('[data-palette-preview]')).toBeNull()
    expect(q('[data-palette-footer]')!.outerHTML).toBe(footerBefore)
    expect(q('[data-palette-footer]')!.querySelectorAll('li, [data-palette-dot]')).toHaveLength(0)
    expect(JSON.stringify(s().doc)).toBe(before)
    const activeId = q('[data-select-option][data-active]')!.getAttribute('data-select-option')!
    await act(async () => {
      search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(s().doc.colorKeys?.scheme).toBe(activeId)
    expect(q('[data-palette-verdict]')).not.toBeNull()
  })

  it('↑↓ 时两张图一起在画布上预览（选用会写的就是预览的那些格）；Esc 还原，回车后挂着等图', async () => {
    localStorage.setItem(PALETTE_UI_DEV_KEY, '1')
    await seed()
    await mount(<CanvasPaletteSection />)
    await act(async () => {
      q('[data-palette-scheme] [data-select-trigger]')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    const search = q<HTMLInputElement>('[data-select-search]')!
    const key = (k: string) =>
      act(async () => {
        search.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }))
      })
    await key('ArrowDown')
    const activeId = q('[data-select-option][data-active]')!.getAttribute('data-select-option')!
    expect(palettePreviewGen('A')).toBeGreaterThan(0)
    expect(palettePreviewGen('B')).toBeGreaterThan(0)
    // 预览的格子 = 选用会写的格子，每格带上 role（决定改描边还是填充）
    const plan = planPaletteSchemePreview(activeId)
    expect(plan.map((e) => e.panelId).sort()).toEqual(['A', 'B'])
    expect(plan.flatMap((e) => e.patches).every((p) => p.role === 'line' && p.prop === 'color')).toBe(true)
    // 一张图没有可画的矢量 SVG：弹层里不再有会随之变高的说明，选用后才看得到
    await act(async () => markPalettePreviewUnavailable('B'))
    expect(q('[data-palette-preview-missed]')).toBeNull()
    await key('Escape')
    expect(palettePreviewGen('A')).toBe(0)
    expect(palettePreviewGen('B')).toBe(0)

    await act(async () => {
      q('[data-palette-scheme] [data-select-trigger]')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    const search2 = q<HTMLInputElement>('[data-select-search]')!
    await act(async () => {
      search2.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    })
    await act(async () => {
      search2.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(s().doc.colorKeys?.scheme).toBeTruthy()
    // 测试里没有 PanelView 挂 SVG，没画上去的面板选用时直接放掉：不留一个挂空的预览
    expect(palettePreviewHeld()).toBe(false)
    expect(palettePreviewGen('A')).toBe(0)
  })

  it('色觉预览挂的是滤镜，与模拟同一个矩阵；离开这一节就回到正常色觉', async () => {
    expect(cvdFilterRef('normal')).toBeUndefined()
    expect(cvdFilterRef('protanomaly')).toBe('url(#cvd-preview-protanomaly)')
    const v = cvdFilterValues('protanomaly').split(' ').map(Number)
    expect(v).toHaveLength(20)
    expect(v.slice(0, 3)).toEqual([0.152286, 1.052583, -0.204868])
    expect(v.slice(15)).toEqual([0, 0, 0, 1, 0])

    localStorage.setItem(PALETTE_UI_DEV_KEY, '1')
    await seed()
    await mount(<CanvasPaletteSection />)
    await act(async () => useCvdPreviewStore.getState().setVision('deuteranomaly'))
    expect(q('[data-palette-vision-hint]')).not.toBeNull()
    await act(async () => root.unmount())
    expect(useCvdPreviewStore.getState().vision).toBe('normal')
  })
})

/** 去掉 identity：脚本没给显式图例名 */
const noLabel = (m: Manifest): Manifest =>
  ({
    ...m,
    elements: m.elements.map((e) => {
      const { identity: _drop, ...rest } = e as ManifestElement & { identity?: string }
      return rest as ManifestElement
    }),
  }) as Manifest

const addPanels = (...ps: PanelObject[]) =>
  s().commit(literal('加图'), (d) => {
    d.objects.push(...ps)
  })

describe('没有图例名的系列也换色（ADR 0210 §四 2026-12-07 修订）', () => {
  it('各图按 manifest 顺序、各自从第一个颜色起；有名字的组照旧跨图同色；单系列的图用第一个颜色', async () => {
    await seed()
    addPanels({ ...panel('C') }, { ...panel('S') })
    seedExactRender(panelOf('C'), noLabel(manifest(['x', 'y', 'z'])))
    seedExactRender(panelOf('S'), noLabel(manifest(['only'])))
    const okabe = paletteById('okabe-ito')!.colors
    const r = applyPaletteScheme('okabe-ito')
    expect(r).toEqual({ written: 8, skipped: 0, uncolored: 0 })
    expect([0, 1, 2].map((i) => colorOf('C', `axes_0.lines_${i}`))).toEqual([okabe[0], okabe[1], okabe[2]])
    expect(colorOf('S', 'axes_0.lines_0')).toBe(okabe[0])
    expect(colorOf('A', 'axes_0.lines_0')).toBe(okabe[0])
    // 色键表里没有为它们建键（不进跨图的组），文档里也不存任何名字
    expect(s().doc.colorKeys!.keys).toHaveLength(2)
    // 一次撤销全部回去
    s().undo()
    expect(s().doc.colorKeys).toBeUndefined()
    expect(colorOf('C', 'axes_0.lines_0')).toBeUndefined()
  })

  it('同一张图里有名字的组已占的颜色跳过，免得同图两条线同色', async () => {
    await seed()
    const mixed = manifest(['Control', 'u1'])
    mixed.elements = mixed.elements.map((e) =>
      e.gid === 'axes_0.lines_1' ? (noLabel({ ...mixed, elements: [e] } as Manifest).elements[0] as ManifestElement) : e,
    )
    addPanels({ ...panel('M') })
    seedExactRender(panelOf('M'), mixed)
    applyPaletteScheme('okabe-ito')
    const okabe = paletteById('okabe-ito')!.colors
    expect(colorOf('M', 'axes_0.lines_0')).toBe(okabe[0]) // Control = 槽 0
    expect(colorOf('M', 'axes_0.lines_1')).toBe(okabe[1]) // 没名字的跳过槽 0
  })

  it('预览与色觉判定也覆盖它们；手改过的那一格不动', async () => {
    await seed()
    addPanels({ ...panel('C', [{ gid: 'axes_0.lines_1', prop: 'color', value: '#ff00ff' }]) })
    seedExactRender(panelOf('C'), noLabel(manifest(['x', 'y', 'z'])))
    expect(planPaletteSchemePreview('okabe-ito').map((e) => e.panelId).sort()).toEqual(['A', 'B', 'C'])
    // 判定的槽 = 组的槽 + 无名系列用到的槽（C 里有三条，要 3 个不同的颜色）
    const st = canvasPaletteState(s().doc)
    expect(canvasSlots(st.groups, st.unlabeled)).toEqual([0, 1, 2])
    const r = applyPaletteScheme('okabe-ito')
    expect(r?.skipped).toBe(1)
    expect(colorOf('C', 'axes_0.lines_1')).toBe('#ff00ff')
    expect(colorOf('C', 'axes_0.lines_2')).toBe(paletteById('okabe-ito')!.colors[2])
  })
})

describe('原图配色色带', () => {
  it('整张画布一条图例名都没有时，色带仍是图上的颜色', async () => {
    await seed()
    seedExactRender(panelOf('A'), noLabel(manifest(['x', 'y'])))
    seedExactRender(panelOf('B'), noLabel(manifest(['x'])))
    expect(canvasPaletteState(s().doc).groups).toHaveLength(0)
    await mount(<CanvasPaletteSection />)
    const chips = qa('[data-palette-current] [aria-hidden] > span')
    expect(chips.map((c) => c.style.background)).toEqual(['rgb(31, 119, 180)'])
  })
})

describe('没画好的图与位图', () => {
  it('还没画好、位图各说一句（没有图例名那句已删）', async () => {
    localStorage.setItem(PALETTE_UI_DEV_KEY, '1')
    await seed()
    addPanels({ ...panel('D') }, { ...panel('E'), fileId: 'E.png', fileKind: 'raster', script: null })
    await mount(<CanvasPaletteSection />)
    const notes = q('[data-palette-notes]')?.textContent ?? ''
    expect(notes).toContain('1 张图还没有画好')
    expect(notes).toContain('1 张图为位图')
    expect(notes).not.toContain('没有图例名')
  })
})

describe('认不出数据系列的图：整张不上色并说明（ADR 0210 修订 2026-12-09）', () => {
  /** seaborn 小提琴：主体 fill 没人认领，内部三条线被引擎判成装饰线 */
  const violin = (): Manifest => {
    const m = noLabel(manifest(['x', 'y', 'z']))
    m.elements = m.elements.map((e) => (e.role === 'line' ? ({ ...e, palette_series: false } as ManifestElement) : e))
    return { ...m, palette_unclaimed: 3 } as Manifest
  }

  it('小提琴面板一格颜色都不写；别的图照常上色；界面说一句', async () => {
    localStorage.setItem(PALETTE_UI_DEV_KEY, '1')
    await seed()
    addPanels({ ...panel('V') })
    seedExactRender(panelOf('V'), violin())
    const r = applyPaletteScheme('okabe-ito')
    expect(r?.written).toBe(4) // A、B 各两条有名字的系列；V 一条都不写
    expect(panelOf('V').overrides).toEqual([])
    expect(canvasPaletteState(s().doc).unidentifiedPanels).toBe(1)
    await mount(<CanvasPaletteSection />)
    expect(q('[data-palette-notes]')?.textContent ?? '').toContain('有 1 张图无法确定数据系列，未应用配色。')
  })

  it('预览与写入走同一份计划：小提琴面板不进预览；样式的配色循环也不碰它', async () => {
    await seed()
    addPanels({ ...panel('V') })
    seedExactRender(panelOf('V'), violin())
    expect(planPaletteSchemePreview('okabe-ito').map((e) => e.panelId).sort()).toEqual(['A', 'B'])
    const preset = { name: 'p', element: {}, palette: ['#111111', '#222222'] }
    expect(planStyle(preset, [panelOf('V')], () => violin(), s().doc, false).panels[0].patches).toEqual([])
  })

  it('旧后端（没有两个字段）的图照旧：每条线都是系列', async () => {
    await seed()
    addPanels({ ...panel('V') })
    seedExactRender(panelOf('V'), noLabel(manifest(['x', 'y', 'z'])))
    expect(canvasPaletteState(s().doc).unidentifiedPanels).toBe(0)
    expect(applyPaletteScheme('okabe-ito')?.written).toBe(7)
  })
})

describe('小提琴 / 箱线的主体按原色分类取色（ADR 0210 修订 2026-12-10）', () => {
  const bodyEl = (gid: string, role: string, color: string): ManifestElement =>
    ({
      gid,
      role,
      label: gid,
      bbox: [0, 0, 1, 1],
      draggable: false,
      palette_body: true,
      editable: [{ prop: 'facecolor', type: 'color', value: color }],
    }) as unknown as ManifestElement
  /** seaborn hue 小提琴：两种原色交替的四个面 + 三条装饰线（引擎判成 palette_series=false） */
  const hueViolin = (): Manifest => {
    const m = noLabel(manifest(['a', 'b', 'c']))
    m.elements = m.elements.map((e) => (e.role === 'line' ? ({ ...e, palette_series: false } as ManifestElement) : e))
    m.elements.push(
      bodyEl('axes_0.fill_0', 'fill', '#3274a1'),
      bodyEl('axes_0.fill_1', 'fill', '#e1812c'),
      bodyEl('axes_0.fill_2', 'fill', '#3274a1'),
      bodyEl('axes_0.fill_3', 'fill', '#e1812c'),
    )
    return { ...m, palette_unclaimed: 1 } as Manifest
  }
  const faceOf = (pid: string, gid: string) =>
    panelOf(pid).overrides.filter((o) => o.gid === gid && o.prop === 'facecolor').at(-1)?.value

  it('一类一色：同原色同颜色、不同原色不同颜色；内部装饰线不动；一次撤销全部回去', async () => {
    await seed()
    addPanels({ ...panel('V') })
    seedExactRender(panelOf('V'), hueViolin())
    const okabe = paletteById('okabe-ito')!.colors
    const r = applyPaletteScheme('okabe-ito')
    expect(r?.skipped).toBe(0)
    expect(faceOf('V', 'axes_0.fill_0')).toBe(okabe[0])
    expect(faceOf('V', 'axes_0.fill_2')).toBe(okabe[0])
    expect(faceOf('V', 'axes_0.fill_1')).toBe(okabe[1])
    expect(faceOf('V', 'axes_0.fill_3')).toBe(okabe[1])
    expect(panelOf('V').overrides.some((o) => o.gid.includes('.lines_'))).toBe(false)
    expect(canvasPaletteState(s().doc).unidentifiedPanels).toBe(0)
    s().undo()
    expect(panelOf('V').overrides).toEqual([])
  })

  const legendEl = (gid: string, color: string): ManifestElement =>
    ({
      gid,
      role: 'legend_text',
      label: gid,
      bbox: [0, 0, 1, 1],
      draggable: false,
      legend_entry: { index: 0 },
      editable: [
        { prop: 'text', type: 'text', value: 'x' },
        { prop: 'handle_color', type: 'color', value: color },
      ],
    }) as unknown as ManifestElement
  const collEl = (gid: string, color: string): ManifestElement =>
    ({
      gid,
      role: 'linecoll',
      label: gid,
      bbox: [0, 0, 1, 1],
      draggable: false,
      palette_body_part: true,
      editable: [{ prop: 'color', type: 'color', value: color }],
    }) as unknown as ManifestElement
  const colorOfProp = (pid: string, gid: string, prop: string) =>
    panelOf(pid).overrides.filter((o) => o.gid === gid && o.prop === prop).at(-1)?.value

  it('图例色块跟着主体：同一个槽、同一次 commit、一次撤销；与主体同原色的伴随线跟，深灰内箱不动', async () => {
    await seed()
    addPanels({ ...panel('V') })
    const m = hueViolin()
    m.elements.push(
      legendEl('axes_0.legend.texts_0', '#3274a1'),
      legendEl('axes_0.legend.texts_1', '#e1812c'),
      collEl('axes_0.linecoll_9', '#3274a1'),
      collEl('axes_0.linecoll_10', '#404040'),
    )
    seedExactRender(panelOf('V'), m)
    const okabe = paletteById('okabe-ito')!.colors
    applyPaletteScheme('okabe-ito')
    expect(colorOfProp('V', 'axes_0.legend.texts_0', 'handle_color')).toBe(okabe[0])
    expect(colorOfProp('V', 'axes_0.legend.texts_1', 'handle_color')).toBe(okabe[1])
    expect(colorOfProp('V', 'axes_0.linecoll_9', 'color')).toBe(okabe[0])
    expect(colorOfProp('V', 'axes_0.linecoll_10', 'color')).toBeUndefined()
    expect(faceOf('V', 'axes_0.fill_0')).toBe(okabe[0])
    s().undo()
    expect(panelOf('V').overrides).toEqual([])
  })

  it('图例关联不上：这张图的主体不改色，界面说「无法确定数据系列」，别的图照常', async () => {
    localStorage.setItem(PALETTE_UI_DEV_KEY, '1')
    await seed()
    addPanels({ ...panel('V') })
    const m = hueViolin()
    m.elements.push(legendEl('axes_0.legend.texts_0', '#123456'))
    seedExactRender(panelOf('V'), m)
    applyPaletteScheme('okabe-ito')
    expect(panelOf('V').overrides).toEqual([])
    expect(canvasPaletteState(s().doc).unidentifiedPanels).toBe(1)
    await mount(<CanvasPaletteSection />)
    expect(q('[data-palette-notes]')?.textContent ?? '').toContain('有 1 张图无法确定数据系列')
  })

  it('再选一次方案：仍按脚本原色分类（不会因为已经改成新颜色而并成一类）', async () => {
    await seed()
    addPanels({ ...panel('V') })
    seedExactRender(panelOf('V'), hueViolin())
    applyPaletteScheme('okabe-ito')
    // 重新渲染：facecolor 已是第一次写下的颜色，value_original 仍是脚本原色
    const again = hueViolin()
    again.elements = again.elements.map((e) =>
      e.role === 'fill'
        ? ({
            ...e,
            editable: [{ prop: 'facecolor', type: 'color', value: faceOf('V', e.gid), value_original: (e.editable[0] as { value: string }).value }],
          } as unknown as ManifestElement)
        : e,
    )
    seedExactRender(panelOf('V'), again)
    applyPaletteScheme('tol.bright')
    const tol = paletteById('tol.bright')!.colors
    expect(faceOf('V', 'axes_0.fill_0')).toBe(tol[0])
    expect(faceOf('V', 'axes_0.fill_1')).toBe(tol[1])
  })
})

describe('后来才画好的图自动补色', () => {
  it('manifest 就绪后按当前方案补一次；不重复写、可撤销、撤销后不再补回；手改的不覆盖', async () => {
    await seed()
    addPanels({ ...panel('D') }, { ...panel('H', [{ gid: 'axes_0.lines_0', prop: 'color', value: '#ff00ff' }]) })
    applyPaletteScheme('okabe-ito')
    expect(colorOf('D', 'axes_0.lines_0')).toBeUndefined()
    const flush = () => act(async () => void (await Promise.resolve()))
    const okabe = paletteById('okabe-ito')!.colors
    seedExactRender(panelOf('D'), manifest(['Control', 'Drug A']))
    seedExactRender(panelOf('H'), manifest(['Control', 'Drug A']))
    await flush()
    expect(colorOf('D', 'axes_0.lines_0')).toBe(okabe[0])
    expect(colorOf('D', 'axes_0.lines_1')).toBe(okabe[1])
    expect(colorOf('H', 'axes_0.lines_0')).toBe('#ff00ff')
    expect(colorOf('H', 'axes_0.lines_1')).toBe(okabe[1])
    const depth = s().past.length
    // 再来几次渲染落账：不重复写
    seedExactRender(panelOf('D'), manifest(['Control', 'Drug A']), { rev: 2 })
    await flush()
    expect(s().past.length).toBe(depth)
    // 撤销补色：回到没颜色，之后的渲染也不再补回来
    s().undo()
    expect(colorOf('D', 'axes_0.lines_0')).toBeUndefined()
    seedExactRender(panelOf('D'), manifest(['Control', 'Drug A']), { rev: 3 })
    await flush()
    expect(colorOf('D', 'axes_0.lines_0')).toBeUndefined()
  })
})

describe('补色的时机：future 非空、写闸拦住、手势中都延后，条件满足后再补', () => {
  const flush = () => act(async () => void (await Promise.resolve()))
  const setup = async (id: string) => {
    await seed()
    addPanels({ ...panel(id) })
    applyPaletteScheme('okabe-ito')
  }

  it('有可重做的历史时不补（不清掉 redo）；新编辑落下后再补', async () => {
    await setup('F1')
    s().commit(literal('随手改'), (d) => {
      d.objects.find((o) => o.id === 'A')!.name = 'A2'
    })
    s().undo()
    expect(s().future.length).toBe(1)
    seedExactRender(panelOf('F1'), manifest(['Control', 'Drug A']))
    await flush()
    expect(colorOf('F1', 'axes_0.lines_0')).toBeUndefined()
    expect(s().future.length).toBe(1) // redo 还在
    s().commit(literal('新编辑'), (d) => {
      d.objects.find((o) => o.id === 'A')!.name = 'A3'
    })
    await flush()
    expect(colorOf('F1', 'axes_0.lines_0')).toBe(paletteById('okabe-ito')!.colors[0])
  })

  it('写闸拦住时不记已评估；恢复可写后补上', async () => {
    await setup('F2')
    setWindowHold({ role: 'contested' } as never)
    seedExactRender(panelOf('F2'), manifest(['Control', 'Drug A']))
    await flush()
    expect(colorOf('F2', 'axes_0.lines_0')).toBeUndefined()
    setWindowHold(null)
    await flush()
    expect(colorOf('F2', 'axes_0.lines_0')).toBe(paletteById('okabe-ito')!.colors[0])
  })

  it('手势进行中不补；手势结束后补上', async () => {
    await setup('F3')
    const off = registerGesture(() => {})
    seedExactRender(panelOf('F3'), manifest(['Control', 'Drug A']))
    await flush()
    expect(colorOf('F3', 'axes_0.lines_0')).toBeUndefined()
    off()
    await flush()
    expect(colorOf('F3', 'axes_0.lines_0')).toBe(paletteById('okabe-ito')!.colors[0])
  })
})

describe('样式的配色循环让位', () => {
  it('选过推荐配色的画布，样式的 palette 不再上色；没选过的照旧', async () => {
    await seed()
    const preset = { name: 'p', element: {}, palette: ['#111111', '#222222'] }
    const manifestOf = (p: PanelObject) => (p.id === 'A' ? manifest(['Control', 'Drug A']) : manifest(['Drug A', 'Control']))
    const plain = planStyle(preset, [panelOf('A')], manifestOf, s().doc, false)
    expect(plain.panels[0].patches.map((p) => p.value)).toEqual(['#111111', '#222222'])
    applyPaletteScheme('okabe-ito')
    const after = planStyle(preset, [panelOf('A')], manifestOf, s().doc, false)
    expect(after.panels[0].patches).toEqual([])
  })
})

describe('下拉里的方案名', () => {
  it('名称留最小宽度，来源只在悬停里（长来源名不再占位）', async () => {
    const crameri = PALETTES.find((p) => paletteSource(p.source)?.name && paletteSource(p.source)!.name.length > 30)
    expect(crameri).toBeTruthy()
    await mount(<SchemeLabel palette={crameri!} withSource />)
    expect(q('[data-palette-name]')!.className).toMatch(/min-w-(12|16|20|24)/)
    expect(q('[data-palette-option]')!.getAttribute('title')).toBe(paletteSource(crameri!.source)!.name)
    expect(document.body.textContent).not.toContain(paletteSource(crameri!.source)!.name)
  })
})

describe('插件写色的登记（`paletteOwned`）：画布没选过方案', () => {
  /** 插件给 B 的两条线写过颜色；其中 lines_1 用户之后改过 */
  async function seedWritten() {
    const written = paletteById('okabe-ito')!.colors
    await seed({
      overridesB: [
        { gid: 'axes_0.lines_0', prop: 'color', value: written[0] },
        { gid: 'axes_0.lines_1', prop: 'color', value: '#ff00ff' },
      ],
    })
    s().commit(literal('插件写'), (d) => {
      d.paletteOwned = [0, 1].map((i) => ({ panel: 'B', gid: `axes_0.lines_${i}`, prop: 'color', value: written[i] }))
    })
    await act(async () => {})
  }

  it('打开后不当成选过方案：别的图不补色、界面不显示已选、样式配色循环照旧', async () => {
    await seedWritten()
    expect(panelOf('A').overrides).toEqual([])
    expect(s().doc.colorKeys).toBeUndefined()
    expect(canvasPaletteState(s().doc).stored).toBe(false)
    const preset = { name: 'p', element: {}, palette: ['#111111', '#222222'] }
    const plan = planStyle(preset, [panelOf('A')], () => manifest(['Control', 'Drug A']), s().doc, false)
    expect(plan.panels[0].patches.map((p) => p.value)).toEqual(['#111111', '#222222'])
  })

  it('换配色时登记的格跟着换、手改的留着，登记并进色键表；撤销一并回去', async () => {
    await seedWritten()
    const r = applyPaletteScheme('tol.bright')
    expect(r?.skipped).toBe(1)
    expect(paletteById('tol.bright')!.colors).toContain(colorOf('B', 'axes_0.lines_0'))
    expect(colorOf('B', 'axes_0.lines_1')).toBe('#ff00ff')
    expect(s().doc.paletteOwned).toBeUndefined()
    expect(s().doc.colorKeys!.owned.some((o) => o.panel === 'B' && o.gid === 'axes_0.lines_0')).toBe(true)
    s().undo()
    expect(s().doc.paletteOwned).toHaveLength(2)
    expect(s().doc.colorKeys).toBeUndefined()
  })

  it('复制画布：登记跟着换成新面板 id；版本恢复：照那一版写回', async () => {
    await seedWritten()
    const nid = s().duplicateCanvas(s().activeCanvasId!)!
    const copy = s().canvases.find((c) => c.id === nid)!
    const ids = copy.objects.map((o) => o.id)
    expect(copy.paletteOwned).toHaveLength(2)
    expect(copy.paletteOwned!.every((o) => ids.includes(o.panel) && o.panel !== 'B')).toBe(true)

    const before = structuredClone(s().doc)
    const without = structuredClone(before)
    delete without.paletteOwned
    s().commit(literal('恢复旧版'), (d) => applyCanvasVersion(d, without))
    expect(s().doc.paletteOwned).toBeUndefined()
    s().commit(literal('恢复新版'), (d) => applyCanvasVersion(d, before))
    expect(s().doc.paletteOwned).toEqual(before.paletteOwned)
  })

  it('并入插件那次写色：登记一起并进来，桌面自己改过的那条留桌面的', () => {
    const mark = (gid: string, value: string) => ({ panel: 'B', gid, prop: 'color', value })
    const diff = {
      id: 'c', added: [], changed: [], deleted: [], base_order: [], order: [], reordered: false,
      palette_owned: { before: [mark('g1', '#111111')], after: [mark('g1', '#222222'), mark('g2', '#333333')] },
    }
    const merged = planAgentMerge([], null, diff, null, { paletteOwned: [mark('g1', '#999999')] })
    expect(merged?.paletteOwned).toEqual([mark('g1', '#999999'), mark('g2', '#333333')])
  })
})

describe('调色板颜色复制控件', () => {
  const clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, 'clipboard')
  afterEach(() => {
    if (clipboardDescriptor) Object.defineProperty(navigator, 'clipboard', clipboardDescriptor)
    else Reflect.deleteProperty(navigator, 'clipboard')
  })

  const one = <T extends Element = HTMLElement>(sel: string) => requireOne<T>(document.body, sel)
  const groupKey = (name: string) => canvasPaletteState(s().doc).groups.find((g) => g.name === name)!.key
  const groupDot = (name: string) => one<HTMLButtonElement>(`[data-palette-group="${groupKey(name)}"] [data-palette-copy-dot]`)

  it('未选方案也可从色带旁弹层复制原图配色，不写文档', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    await seed({ colorsA: ['#011959', '#AABBCC'], colorsB: ['#aabbcc', '#ff00ff'] })
    await mount(<CanvasPaletteSection />)
    const before = JSON.stringify(s().doc)
    const trigger = one<HTMLButtonElement>('[data-palette-scheme] [data-palette-copy-trigger]')
    await act(async () => trigger.click())
    expect(qa('[data-palette-copy-color]').map((row) => row.dataset.paletteCopyColor)).toEqual(['#011959', '#ff00ff', '#aabbcc'])
    const row = one<HTMLButtonElement>('[data-palette-copy-color="#011959"]')
    await act(async () => row.click())
    expect(writeText).toHaveBeenLastCalledWith('#011959')
    expect(row.textContent).toBe('#011959')
    expect(row.querySelector('svg')).not.toBeNull()
    await act(async () => one<HTMLButtonElement>('[data-palette-copy-all]').click())
    expect(writeText).toHaveBeenLastCalledWith('#011959, #ff00ff, #aabbcc')
    expect(JSON.stringify(s().doc)).toBe(before)
    expect(s().doc.colorKeys).toBeUndefined()
  })

  it('多色组只画三颗圆点，复制时包含组内所有颜色', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    await seed({ colorsA: ['#011959', '#aabbcc'], colorsB: ['#aabbcc', '#ff00ff'] })
    addPanels(panel('C'), panel('D'))
    seedExactRender(panelOf('C'), manifest(['Control'], ['#123456']))
    seedExactRender(panelOf('D'), manifest(['Control'], ['#654321']))
    await mount(<CanvasPaletteSection />)
    const dot = groupDot('Control')
    expect(dot.querySelectorAll('[data-palette-dot] > span')).toHaveLength(3)
    expect(dot.getAttribute('aria-label')).toContain('#011959, #ff00ff, #123456, #654321')
    const before = JSON.stringify(s().doc)
    await act(async () => dot.click())
    expect(writeText).toHaveBeenLastCalledWith('#011959, #ff00ff, #123456, #654321')
    expect(dot.querySelector('[data-palette-copy-dot-check]')).not.toBeNull()
    const singleDot = groupDot('Drug A')
    await act(async () => singleDot.click())
    expect(writeText).toHaveBeenLastCalledWith('#aabbcc')
    expect(singleDot.querySelector('[data-palette-copy-dot-check]')).not.toBeNull()
    expect(dot.querySelector('[data-palette-copy-dot-check]')).toBeNull()
    expect(JSON.stringify(s().doc)).toBe(before)
  })

  it('点击已选方案的圆点复制 HEX，并显示成功勾', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    await seed()
    applyPaletteScheme('okabe-ito')
    await mount(<CanvasPaletteSection />)

    const dot = groupDot('Control')
    await act(async () => dot.click())
    expect(writeText).toHaveBeenCalledWith(paletteById('okabe-ito')!.colors[0])
    expect(dot.querySelector('[data-palette-copy-dot-check]')).not.toBeNull()
  })

  it('超出所选方案色数的虚线圆点仍不可点击', async () => {
    await seed({ labelsB: Array.from({ length: 10 }, (_, i) => `group-${i}`) })
    applyPaletteScheme('okabe-ito')
    await mount(<CanvasPaletteSection />)
    const group = canvasPaletteState(s().doc).groups.find((g) => !colorForSlot(g.slot, paletteById('okabe-ito')!))!
    const row = one(`[data-palette-group="${group.key}"]`)
    expect(row.querySelector('[data-palette-dot]')).not.toBeNull()
    expect(row.querySelector('[data-palette-copy-dot]')).toBeNull()
  })

  it('弹出窄面板后可复制单色和逗号分隔的全部颜色', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    localStorage.setItem(PALETTE_UI_DEV_KEY, '1')
    await seed()
    applyPaletteScheme('okabe-ito')
    await mount(<CanvasPaletteSection />)

    const trigger = one<HTMLButtonElement>('[data-palette-scheme] [data-palette-copy-trigger]')
    expect(trigger).not.toBeNull()
    await act(async () => trigger!.click())
    const popover = one('[data-palette-copy-popover]')
    expect(popover).not.toBeNull()
    const colorButton = popover!.querySelector<HTMLButtonElement>('[data-palette-copy-color="#F0E442"]')
    expect(colorButton).not.toBeNull()
    await act(async () => {
      colorButton!.click()
      await Promise.resolve()
    })
    expect(writeText).toHaveBeenCalledWith('#F0E442')
    expect(colorButton!.textContent).toBe('#F0E442')
    expect(colorButton!.lastElementChild?.tagName).toBe('svg')

    const all = popover!.querySelector<HTMLButtonElement>('[data-palette-copy-all]')
    expect(all).not.toBeNull()
    await act(async () => {
      all!.click()
      await Promise.resolve()
    })
    expect(writeText).toHaveBeenLastCalledWith('#E69F00, #56B4E9, #009E73, #F0E442, #0072B2, #D55E00, #CC79A7, #000000')
  })

  it('复制失败不改变勾号，成功提示会自动清除', async () => {
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('denied'))
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    await seed()
    applyPaletteScheme('okabe-ito')
    await mount(<CanvasPaletteSection />)
    const trigger = one<HTMLButtonElement>('[data-palette-scheme] [data-palette-copy-trigger]')!
    await act(async () => trigger.click())
    const selected = one<HTMLButtonElement>('[data-palette-copy-color="#F0E442"]')!
    const denied = one<HTMLButtonElement>('[data-palette-copy-color="#000000"]')!
    vi.useFakeTimers()
    try {
      await act(async () => selected.click())
      expect(selected.querySelector('svg')).not.toBeNull()
      await act(async () => denied.click())
      expect(denied.querySelector('svg')).toBeNull()
      expect(selected.querySelector('svg')).not.toBeNull()
      await act(async () => vi.advanceTimersByTime(1500))
      expect(selected.querySelector('svg')).toBeNull()
      expect(selected.textContent).toBe('#F0E442')
    } finally {
      vi.useRealTimers()
    }
  })
})

/* ------------------------------ 自建配色（2026-12-24） ------------------------------ */

const LAB_COLORS = ['#112233', '#cc4455', '#88aa22']
const lab = (over: Partial<ProfileRecord> = {}): ProfileRecord =>
  ({ id: 'p1', kind: 'palette', revision: 1, display_name: '实验室', data: { use: 'categorical', colors: LAB_COLORS, discrete: false }, ...over }) as ProfileRecord

describe('自建配色', () => {
  afterEach(() => useProfileStore.setState({ palettes: [], palettesReady: false }))

  it('选用后颜色与名字随文档走：本机清单没了，方案仍解析得出、能继续补色', async () => {
    await seed()
    useProfileStore.setState({ loaded: true, palettes: [lab()], palettesReady: true })
    expect(applyPaletteScheme('user.p1.1')).toMatchObject({ written: 4 })
    expect(colorOf('A', 'axes_0.lines_0')).toBe(LAB_COLORS[0])
    expect(colorOf('B', 'axes_0.lines_1')).toBe(LAB_COLORS[0])
    expect(s().doc.colorKeys).toMatchObject({ scheme: 'user.p1.1', custom: { name: '实验室', colors: LAB_COLORS } })

    useProfileStore.setState({ palettes: [] })
    const key = canvasPaletteState(s().doc).groups[0].key
    expect(setPaletteGroupNeutral(key, true)).not.toBeNull()
    expect(s().doc.colorKeys?.custom?.colors).toEqual(LAB_COLORS)
    await mount(<CanvasPaletteSection />)
    expect(q('[data-palette-current]')?.textContent).toBe('实验室')
  })

  it('换回目录方案：快照一起去掉；一次撤销回到自建那一套', async () => {
    await seed()
    useProfileStore.setState({ loaded: true, palettes: [lab()], palettesReady: true })
    applyPaletteScheme('user.p1.1')
    applyPaletteScheme(PALETTES[0].id)
    expect(s().doc.colorKeys).not.toHaveProperty('custom')
    act(() => s().undo())
    expect(s().doc.colorKeys?.custom?.name).toBe('实验室')
    expect(colorOf('A', 'axes_0.lines_0')).toBe(LAB_COLORS[0])
  })

  it('坏快照当没有：方案解析不出就什么都不写', async () => {
    await seed()
    s().commit(literal('坏'), (d) => {
      d.colorKeys = { version: 1, scheme: 'user.x.1', custom: { name: 'x', colors: ['red'] }, keys: [], owned: [] }
    })
    expect(canvasPaletteState(s().doc).table.custom).toBeUndefined()
    expect(applyPaletteScheme('user.x.1')).toBeNull()
  })

  it('自建的排在最前一组；没有后端时不摆「新建」', async () => {
    await seed()
    useProfileStore.setState({ loaded: true, palettes: [lab()], palettesReady: true })
    await mount(<CanvasPaletteSection />)
    await act(async () => requireOne(document.body, '[data-palette-scheme] [role="combobox"]').click())
    expect(qa('[data-select-group]')[0].dataset.selectGroup).toBe('我的配色')
    expect(qa('[data-select-option]')[0].dataset.selectOption).toBe('user.p1.1')
    expect(q('[data-palette-action="new"]')).not.toBeNull()
    await act(async () => useProfileStore.setState({ palettesReady: false }))
    expect(q('[data-palette-action="new"]')).toBeNull()
  })
})
