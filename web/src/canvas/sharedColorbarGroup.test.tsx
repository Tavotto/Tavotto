/**
 * 共享色条的**真实组**在画布上的几何行为（`Manifest.groups`）。
 *
 * 组是结构节点、不是图内元素：画布上点不中它，只能从元素树 / 面包屑选中。选中之后：
 *
 *   1. 拖组里任一成员 = 整组平移：子图 B、C 与色条轴各写一条 position、同一个位移，
 *      一条撤销、撤销 / 重做都回得去；组外的子图 A 不动；
 *   2. 只点不拖 = 钻进去选中那个成员（选中组不会吞掉「想改 B」的那一下）；
 *   3. 组框的手柄 = 整组缩放，参照框是成员 position 的并集，成员线性重映射进新框
 *      （相对位置不变，色条仍贴着组的右边）；
 *   4. 单独选中 B 拖动：只写 B，C 与共享色条都不跟（色条不是 B 的随行元素）；
 *   5. 有成员落位不归 Tavotto 管的组不展开——只挪一部分会拆散它。
 *
 * jsdom 说明：命中层的 `getBoundingClientRect` 桩成 layout × zoom 同口径（与
 * twinAxesPick.test 同一套），断言的是写进文档的 override 与选区，不依赖 CSS 命中。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import type { Manifest, ManifestElement, ManifestGroup } from '@/lib/api'
import { literal } from '@/i18n'
import { alignEntries, expandGroups, resolveGroup } from '@/lib/elementGeom'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import { useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { mmToWorld, useViewportStore } from '@/store/viewportStore'
import { seedExactRender } from '@/test/renderFixtures'
import { type PanelObject } from '@/types/document'
import { alignSelectedPanelElements } from '@/store/alignAction'
import { startGroupResize } from './interactions'
import { OverlaySvg } from './OverlaySvg'
import { PanelView } from './PanelView'
import { useQuickEdit } from './quickEditStore'
import { oldProject } from '@/test/oldProject'

/* -------------------------------- 测试数据 -------------------------------- */

type R4 = [number, number, number, number]
/** position 是 bottom-origin；这里全部上下对称（y + h = 0.85），bbox 与之同值 */
const POS: Record<string, R4> = {
  axes_0: [0.05, 0.15, 0.25, 0.7],
  axes_1: [0.38, 0.15, 0.2, 0.7],
  axes_2: [0.62, 0.15, 0.2, 0.7],
  axes_3: [0.85, 0.15, 0.03, 0.7],
}
const GROUP = 'group:axes_3'

const axes = (gid: string, label: string, extra: Partial<ManifestElement> = {}): ManifestElement => ({
  gid,
  role: 'axes',
  label,
  bbox: POS[gid],
  editable: [{ prop: 'position', type: 'rect', value: POS[gid] } as never],
  draggable: false,
  resizable: true,
  ...extra,
})

const manifest = (group: Partial<ManifestGroup> = {}): Manifest => ({
  stem: 'Fig1',
  size_mm: [100, 80],
  elements: [
    { gid: 'figure', role: 'figure', label: '整张图', bbox: [0, 0, 1, 1], editable: [], draggable: false },
    axes('axes_0', '子图 1'),
    axes('axes_1', '子图 2', { parent_gid: GROUP }),
    {
      gid: 'axes_1.images_0',
      role: 'image',
      label: '图像 1',
      bbox: POS.axes_1,
      editable: [],
      draggable: false,
      resizable: true,
      geom_gid: 'axes_1',
    },
    // 成员里的东西：B 的标题（落在 B 的框外——归属靠父级链，不靠几何包含）、C 的一条线；
    // 组外 A 的标题。都只按 bbox 命中（没有 geometry）
    {
      gid: 'axes_1.title',
      role: 'title',
      label: '标题',
      bbox: [0.44, 0.06, 0.08, 0.04],
      editable: [],
      draggable: true,
      anchor: [0.44, 0.1],
      drag_prop: 'pos_frac',
    },
    axes('axes_2', '子图 3', { parent_gid: GROUP }),
    {
      gid: 'axes_2.lines_0',
      role: 'line',
      label: '曲线 1',
      bbox: [0.64, 0.25, 0.06, 0.06],
      editable: [],
      draggable: false,
    },
    {
      gid: 'axes_0.title',
      role: 'title',
      label: '标题',
      bbox: [0.12, 0.06, 0.08, 0.04],
      editable: [],
      draggable: true,
      anchor: [0.12, 0.1],
      drag_prop: 'pos_frac',
    },
    axes('axes_3', '色条轴', {
      parent_gid: GROUP,
      is_colorbar: true,
      colorbar_gid: 'axes_3.colorbar',
    }),
    {
      gid: 'axes_3.colorbar',
      role: 'colorbar',
      label: '色条',
      bbox: POS.axes_3,
      editable: [],
      draggable: false,
      resizable: true,
      geom_gid: 'axes_3',
      host_gid: 'axes_1',
      owner_gids: ['axes_1', 'axes_2'],
      mappable_gid: 'axes_1.images_0',
    },
  ],
  groups: [
    {
      gid: GROUP,
      kind: 'shared_colorbar',
      members: ['axes_1', 'axes_2', 'axes_3'],
      subplot_gids: ['axes_1', 'axes_2'],
      colorbar_gid: 'axes_3.colorbar',
      mappable_gid: 'axes_1.images_0',
      bbox: [0.38, 0.15, 0.5, 0.7],
      resizable: true,
      ...group,
    },
  ],
})

const panel = (): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    x: 0,
    y: 0,
    w: 100,
    h: 80,
    fileId: 'f1',
    fileKind: 'pdf',
    nativeW: 100,
    nativeH: 80,
    script: 'fig.py',
    overrides: [],
  }) as unknown as PanelObject

/* --------------------------------- 挂载 ---------------------------------- */

let root: Root
let container: HTMLDivElement
const LAYOUT = { width: mmToWorld(100), height: mmToWorld(80) }

function Harness() {
  const p = useDocumentStore((s) => s.doc.objects.find((o) => o.id === 'p1')) as PanelObject
  return <PanelView obj={p} />
}

const hitLayer = () => container.querySelector('[data-authority="ready"]') as HTMLDivElement

async function mount() {
  await act(async () => {
    root.render(<Harness />)
  })
  hitLayer().getBoundingClientRect = () =>
    ({
      left: 0,
      top: 0,
      width: LAYOUT.width,
      height: LAYOUT.height,
      right: LAYOUT.width,
      bottom: LAYOUT.height,
      x: 0,
      y: 0,
      toJSON() {},
    }) as DOMRect
}

const at = (fx: number, fy: number) => ({ clientX: fx * LAYOUT.width, clientY: fy * LAYOUT.height })

/** 在 (fx, fy) 按下、横向拖 dxPx 屏幕像素、松手（dxPx = 0 就是点一下） */
async function drag([fx, fy]: [number, number], dxPx: number) {
  const start = at(fx, fy)
  const ev = new MouseEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, ...start })
  Object.assign(ev, { pointerType: 'mouse', pointerId: 1 })
  await act(async () => {
    hitLayer().dispatchEvent(ev)
  })
  await act(async () => {
    for (let i = 1; dxPx && i <= 10; i++) {
      window.dispatchEvent(
        new MouseEvent('pointermove', {
          bubbles: true,
          clientX: start.clientX + (dxPx * i) / 10,
          clientY: start.clientY,
        }),
      )
    }
    window.dispatchEvent(
      new MouseEvent('pointerup', { bubbles: true, clientX: start.clientX + dxPx, clientY: start.clientY }),
    )
  })
}

const livePanel = () => {
  const p = useDocumentStore.getState().doc.objects.find((o) => o.id === 'p1')
  if (p?.type !== 'panel') throw new Error('测试面板没了')
  return p
}
const positionOf = (gid: string) =>
  livePanel().overrides.find((o) => o.gid === gid && o.prop === 'position')?.value as R4 | undefined

/** B 的图像上、C 上：离色条与组框边都远的点 */
const ON_B: [number, number] = [0.48, 0.5]
const ON_C: [number, number] = [0.72, 0.5]
/** 成员里的东西（C 的线、B 的标题）与组外 A 的标题 */
const ON_C_LINE: [number, number] = [0.67, 0.28]
const ON_B_TITLE: [number, number] = [0.48, 0.08]
const ON_A_TITLE: [number, number] = [0.16, 0.08]
const overrideOf = (gid: string, prop: string) =>
  livePanel().overrides.find((o) => o.gid === gid && o.prop === prop)?.value

async function setup(m: Manifest = manifest()) {
  localStorage.clear()
  useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, originX: 0, originY: 0, viewW: 900, viewH: 700 })
  useUiStore.setState({
    tool: 'select',
    elementPanelId: 'p1',
    selectedGids: [],
    snapEnabled: false,
    dragAxesWithCompanions: true,
  })
  useQuickEdit.getState().close()
  useSelectionStore.getState().clear()
  useInteractionStore.getState().end()
  useRenderStore.getState().clear()
  useRenderStore.setState({ render: async () => {} })
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_shared_cbar_group')
  useDocumentStore.getState().commit(literal('加面板'), (d) => {
    d.objects.push(panel())
  })
  seedExactRender(panel(), m)
  useDocumentStore.setState({ past: [], future: [] })
}

beforeEach(async () => {
  await setup()
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(async () => {
  await act(async () => {
    root.unmount()
  })
  container.remove()
  useInteractionStore.getState().end()
})

/** 在文档里锁住几个图内元素（元素树的锁：`PanelObject.lockedGids`） */
function lock(gids: string[]) {
  act(() => {
    useDocumentStore.getState().commit(literal('锁定'), (d) => {
      const p = d.objects.find((o) => o.id === 'p1') as PanelObject
      p.lockedGids = gids
    })
    useDocumentStore.setState({ past: [], future: [] })
  })
}
const statusText = () => JSON.stringify(useUiStore.getState().status ?? '')

/* ------------------------------ 组 = 成员 ------------------------------ */

describe('组展开成成员：几何只写成员自己的 position', () => {
  it('选区里的组展开成 B、C 与色条轴（色条经几何代理归到色条轴，不重复）', () => {
    const keys = alignEntries(panel(), manifest(), [GROUP]).map((e) => e.key)
    expect(keys).toEqual(['axes_1', 'axes_2', 'axes_3'])
    // 组与它的成员同时在选区里：每个几何落点只出现一次
    expect(
      alignEntries(panel(), manifest(), [GROUP, 'axes_3.colorbar', 'axes_1']).map((e) => e.key),
    ).toEqual(['axes_1', 'axes_2', 'axes_3'])
  })

  it('有成员落位不归 Tavotto 管的组不展开（只挪一部分会拆散它）', () => {
    expect(expandGroups(panel(), manifest({ resizable: false }), [GROUP])).toEqual([])
    expect(resolveGroup(panel(), manifest({ resizable: false }), [GROUP])).toBeNull()
  })
})

describe('选中组之后在画布上拖', () => {
  it('拖组里任一成员 = 整组平移：B、C、色条同一位移，A 不动；一条撤销、可重做', async () => {
    await mount()
    act(() => useUiStore.getState().setSelectedGid(GROUP))
    await drag(ON_B, 40)

    const dfx = 40 / LAYOUT.width
    for (const g of ['axes_1', 'axes_2', 'axes_3']) {
      expect(positionOf(g)![0]).toBeCloseTo(POS[g][0] + dfx, 4)
      expect(positionOf(g)![1]).toBeCloseTo(POS[g][1], 4)
      expect(positionOf(g)!.slice(2)).toEqual(POS[g].slice(2))
    }
    expect(positionOf('axes_0')).toBeUndefined()
    // 选区没被改成点到的那张图：还是组
    expect(useUiStore.getState().selectedGids).toEqual([GROUP])
    expect(useDocumentStore.getState().past).toHaveLength(1)

    act(() => {
      useDocumentStore.getState().undo()
    })
    expect(livePanel().overrides).toEqual([])
    act(() => {
      useDocumentStore.getState().redo()
    })
    expect(positionOf('axes_3')![0]).toBeCloseTo(POS.axes_3[0] + dfx, 4)
  })

  it('只点不拖 = 钻进去选中点到的那个成员，文档一个字节不动', async () => {
    await mount()
    act(() => useUiStore.getState().setSelectedGid(GROUP))
    await drag(ON_C, 0)
    expect(useUiStore.getState().selectedGids).toEqual(['axes_2'])
    expect(livePanel().overrides).toEqual([])
    expect(useDocumentStore.getState().past).toHaveLength(0)
  })

  it.each([
    ['C 里的一条线', ON_C_LINE, 'axes_2.lines_0'],
    ['B 的标题（在 B 的框外，按父级链归到 B）', ON_B_TITLE, 'axes_1.title'],
  ] as const)('从成员里的东西起手拖（%s）= 整组平移，选区仍是组', async (_name, at0, gid) => {
    await mount()
    act(() => useUiStore.getState().setSelectedGid(GROUP))
    await drag(at0, 40)
    const dfx = 40 / LAYOUT.width
    for (const g of ['axes_1', 'axes_2', 'axes_3']) {
      expect(positionOf(g)![0]).toBeCloseTo(POS[g][0] + dfx, 4)
    }
    expect(positionOf('axes_0')).toBeUndefined()
    // 点到的那个东西没有自己单独走一份
    expect(overrideOf(gid, 'pos_frac')).toBeUndefined()
    expect(useUiStore.getState().selectedGids).toEqual([GROUP])
    expect(useDocumentStore.getState().past).toHaveLength(1)
  })

  it('点成员里的东西不拖 = 钻进去选中它；组外的东西不算成员（拖 A 的标题只动标题）', async () => {
    await mount()
    act(() => useUiStore.getState().setSelectedGid(GROUP))
    await drag(ON_C_LINE, 0)
    expect(useUiStore.getState().selectedGids).toEqual(['axes_2.lines_0'])
    expect(livePanel().overrides).toEqual([])

    act(() => useUiStore.getState().setSelectedGid(GROUP))
    await drag(ON_A_TITLE, 40)
    expect(useUiStore.getState().selectedGids).toEqual(['axes_0.title'])
    expect(overrideOf('axes_0.title', 'pos_frac')).toBeDefined()
    for (const g of ['axes_0', 'axes_1', 'axes_2', 'axes_3']) expect(positionOf(g)).toBeUndefined()
  })

  it('单独选中 B 拖动：只有 B 走，C 与共享色条都不跟', async () => {
    await mount()
    act(() => useUiStore.getState().setSelectedGid('axes_1'))
    await drag(ON_B, 40)
    expect(positionOf('axes_1')![0]).toBeCloseTo(POS.axes_1[0] + 40 / LAYOUT.width, 4)
    expect(positionOf('axes_2')).toBeUndefined()
    expect(positionOf('axes_3')).toBeUndefined()
  })
})

describe('组框手柄 = 整组缩放', () => {
  it('参照框是成员 position 的并集，成员线性重映射：相对位置不变、色条仍贴右边', async () => {
    const group = resolveGroup(panel(), manifest(), [GROUP])!
    // 组框 = B 左边到色条右边
    expect(group.box[0]).toBeCloseTo(0.38, 6)
    expect(group.box[0] + group.box[2]).toBeCloseTo(0.88, 6)

    const down = { clientX: 0, clientY: 0, button: 0, stopPropagation() {} }
    startGroupResize(down as never, livePanel(), group, LAYOUT, 'e')
    await act(async () => {
      window.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: -50, clientY: 0 }))
      window.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, clientX: -50, clientY: 0 }))
    })

    const x0 = 0.38
    const w0 = 0.5
    const w1 = w0 - 50 / LAYOUT.width
    const k = w1 / w0
    for (const g of ['axes_1', 'axes_2', 'axes_3']) {
      const [x, y, w, h] = positionOf(g)!
      // 西边钉住，东西向按同一个倍数重映射；南北向不变
      expect(x).toBeCloseTo(x0 + (POS[g][0] - x0) * k, 3)
      expect(w).toBeCloseTo(POS[g][2] * k, 3)
      expect(y).toBeCloseTo(POS[g][1], 4)
      expect(h).toBeCloseTo(POS[g][3], 4)
    }
    const cb = positionOf('axes_3')!
    expect(cb[0] + cb[2]).toBeCloseTo(x0 + w1, 3)
    expect(positionOf('axes_0')).toBeUndefined()
    expect(useDocumentStore.getState().past).toHaveLength(1)
  })
})

/**
 * 组不能整体变换的全部来路（`groupTransformBlocked`）：锁住子图 / 锁住共享的色条元素、成员落位
 * 不归 Tavotto 管（`resizable: false`）、成员这一版没有 position（`alignEntries` 会静默跳过它、
 * 剩下的照样成组走——组被拆开）。每一种都要：拖不动并按原因说、只点照常钻进去、没有组框手柄。
 */
const incomplete = (): Manifest => {
  const m = manifest()
  return { ...m, elements: m.elements.map((e) => (e.gid === 'axes_2' ? { ...e, editable: [] } : e)) }
}
const BLOCKED = [
  ['锁住子图 3', 'groupBlocked.locked', manifest, ['axes_2']],
  ['锁住共享的色条元素', 'groupBlocked.locked', manifest, ['axes_3.colorbar']],
  ['成员落位不归 Tavotto 管', 'groupBlocked.notResizable', () => manifest({ resizable: false }), []],
  ['成员这一版没有 position', 'groupBlocked.incomplete', incomplete, []],
] as const

describe('组不能整体变换 = 整组不动（拖动 / 组框手柄 / 属性页缩放 / 方向键同一个判据）', () => {
  it.each(BLOCKED)(
    '%s：拖组里能动的成员不写任何 position，按原因说；选区仍是组',
    async (_name, key, m, locked) => {
      await setup(m())
      lock([...locked])
      await mount()
      act(() => useUiStore.getState().setSelectedGid(GROUP))
      await drag(ON_B, 40)
      expect(livePanel().overrides).toEqual([])
      expect(useDocumentStore.getState().past).toHaveLength(0)
      expect(statusText()).toContain(key)
      expect(useUiStore.getState().selectedGids).toEqual([GROUP])
    },
  )

  it.each(BLOCKED)('%s：点组里的东西不拖 = 照常钻进去选中它，不提示', async (_name, key, m, locked) => {
    await setup(m())
    lock([...locked])
    await mount()
    act(() => useUiStore.getState().setSelectedGid(GROUP))
    useUiStore.setState({ status: null })
    await drag(ON_C_LINE, 0)
    expect(useUiStore.getState().selectedGids).toEqual(['axes_2.lines_0'])
    expect(statusText()).not.toContain(key)
  })

  const handles = async () => {
    const box = document.createElement('div')
    document.body.appendChild(box)
    const r = createRoot(box)
    await act(async () => r.render(<OverlaySvg />))
    const n = box.querySelectorAll('[data-element-handle]').length
    await act(async () => r.unmount())
    box.remove()
    return n
  }

  it('对照：能整体变换的组有 8 个组框手柄', async () => {
    // 手柄只画在已经挂上画面的那一版上（`useDisplayedExactManifest`）：先把面板挂上
    await mount()
    act(() => useUiStore.getState().setSelectedGid(GROUP))
    expect(await handles()).toBe(8)
  })

  it.each(BLOCKED)('%s：组框手柄一个都不给，组的参照框也不再解析', async (_name, _key, m, locked) => {
    await setup(m())
    lock([...locked])
    await mount()
    act(() => useUiStore.getState().setSelectedGid(GROUP))
    expect(await handles()).toBe(0)
    expect(resolveGroup(livePanel(), m(), [GROUP])).toBeNull()
    expect(alignEntries(livePanel(), m(), [GROUP])).toEqual([])
  })
})

/**
 * 不变式：**组的变换只有全员刚性与零两种结果**。每个会写几何的出口，写下的成员集合必须
 * 正好等于 `expandGroups` 给的那一份——以后谁在出口下游再加一道逐个过滤（隐藏、锁定、
 * 没几何…），这里直接红。夹具里 C 是隐藏的（`visible: false`）：隐藏不是挡住整组的原因，
 * 隐藏的成员照样跟着组走（Codex #691）。
 */
describe('不变式：组的变换写下的成员 = expandGroups 的结果（隐藏成员也在）', () => {
  const hiddenC = (): Manifest => {
    const m = manifest()
    return {
      ...m,
      elements: m.elements.map((e) =>
        e.gid === 'axes_2'
          ? { ...e, editable: [...e.editable, { prop: 'visible', type: 'bool', value: false } as never] }
          : e,
      ),
    }
  }
  const written = () => [...new Set(livePanel().overrides.map((o) => o.gid))].sort()
  const expected = () => [...expandGroups(livePanel(), hiddenC(), [GROUP])].sort()

  beforeEach(async () => {
    await setup(hiddenC())
  })

  it('夹具自检：隐藏的 C 仍在展开结果里（组能整体变换）', () => {
    expect(expected()).toEqual(['axes_1', 'axes_2', 'axes_3'])
  })

  it('拖组里任一成员', async () => {
    await mount()
    act(() => useUiStore.getState().setSelectedGid(GROUP))
    await drag(ON_B, 40)
    expect(written()).toEqual(expected())
  })

  it('组框手柄缩放', async () => {
    const group = resolveGroup(livePanel(), hiddenC(), [GROUP])!
    expect(group.entries.map((e) => e.key).sort()).toEqual(expected())
    const down = { clientX: 0, clientY: 0, button: 0, stopPropagation() {} }
    startGroupResize(down as never, livePanel(), group, LAYOUT, 'e')
    await act(async () => {
      window.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: -50, clientY: 0 }))
      window.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, clientX: -50, clientY: 0 }))
    })
    expect(written()).toEqual(expected())
  })

  it('对齐（组与组外的 A 一起左对齐）：组整体当一个单位，成员刚性平移、相对布局不变', async () => {
    act(() => useUiStore.getState().setSelectedGids([GROUP, 'axes_0']))
    const res = alignSelectedPanelElements('p1', 'left')
    expect(res.ok).toBe(true)
    const members = written().filter((g) => g !== 'axes_0')
    expect(members).toEqual(expected())
    // 刚性：B、C、色条同一个横向位移，宽高不变
    const dx = positionOf('axes_1')![0] - POS.axes_1[0]
    expect(Math.abs(dx)).toBeGreaterThan(1e-3)
    for (const g of ['axes_1', 'axes_2', 'axes_3']) {
      expect(positionOf(g)![0] - POS[g][0]).toBeCloseTo(dx, 6)
      expect(positionOf(g)!.slice(2)).toEqual(POS[g].slice(2))
    }
  })

  it('对齐时选区里同时点名了组成员：成员跟着组走、不另出一条（不会被单独对齐拆出去）', async () => {
    // 右对齐：组本来就在最右、整组不动，只有 A 挪过去。B 若另出一条，会被单独对齐到右边、拆出组
    act(() => useUiStore.getState().setSelectedGids([GROUP, 'axes_1', 'axes_0']))
    expect(alignSelectedPanelElements('p1', 'right').ok).toBe(true)
    expect(positionOf('axes_0')![0]).toBeCloseTo(0.88 - POS.axes_0[2], 6)
    for (const g of ['axes_1', 'axes_2', 'axes_3']) {
      expect(positionOf(g) ?? POS[g]).toEqual(POS[g])
    }
  })
})

/**
 * 被挡住的组（这里锁了 C）与它**同时点名的成员**：成员归组管，组动不了它也动不了——不因为组
 * 展开为空就把它当散选单独挪走（Codex #691）。组外的 A 照常。
 */
describe('被挡住的组认领同时点名的成员：拖动 / 对齐都不把它单独挪走', () => {
  const ON_A: [number, number] = [0.15, 0.5]

  it.each([
    ['子图 2（成员本身）', 'axes_1'],
    ['共享色条元素（几何落在色条轴上）', 'axes_3.colorbar'],
    ['B 的位图（几何落在子图 2 上）', 'axes_1.images_0'],
  ])('选区 = 组 + %s + 组外的 A：拖 A 只挪 A，组的成员一个都不写', async (_name, member) => {
    lock(['axes_2'])
    await mount()
    act(() => useUiStore.getState().setSelectedGids([GROUP, member, 'axes_0']))
    await drag(ON_A, 40)
    expect(positionOf('axes_0')![0]).toBeCloseTo(POS.axes_0[0] + 40 / LAYOUT.width, 4)
    for (const g of ['axes_1', 'axes_2', 'axes_3']) expect(positionOf(g)).toBeUndefined()
  })

  it('选区 = 组 + 没锁的成员：拖那个成员 = 组被挡住的提示，什么都不写', async () => {
    lock(['axes_2'])
    await mount()
    act(() => useUiStore.getState().setSelectedGids([GROUP, 'axes_1']))
    await drag(ON_B, 40)
    expect(livePanel().overrides).toEqual([])
    expect(statusText()).toContain('groupBlocked.locked')
  })

  it('对齐：选区里有被挡住的组，整次不做，按原因说', async () => {
    lock(['axes_2'])
    act(() => useUiStore.getState().setSelectedGids([GROUP, 'axes_1', 'axes_0']))
    expect(alignSelectedPanelElements('p1', 'left')).toEqual({
      ok: false,
      reason: 'group-blocked',
      group: 'locked',
    })
    expect(livePanel().overrides).toEqual([])
  })
})

/**
 * 组 + 组外的散选子图一起选中：祖先链匹配（`entryUnder`）只对**选中组展开出来的成员**生效，
 * 散选条目只认精确命中（`geomGid(hit)` 恰好等于那个条目）。以前 `entries` 里两种条目混在一起
 * 传给 `entryUnder`，散选那张子图里的东西也被当成了"成员的后代"，从它里面起手拖会连组一起整体
 * 平移（Codex #691 P2，r4141867077）。
 */
describe('组 + 组外的散选子图一起选中：祖先链匹配只认组成员，散选条目只认精确命中（Codex #691 P2）', () => {
  it('选区 = 组 + 组外的 A：从 A 的标题起手拖，只挪那个标题，组与 A 都不动、不触发整组平移', async () => {
    await mount()
    act(() => useUiStore.getState().setSelectedGids([GROUP, 'axes_0']))
    await drag(ON_A_TITLE, 40)
    expect(useUiStore.getState().selectedGids).toEqual(['axes_0.title'])
    expect(overrideOf('axes_0.title', 'pos_frac')).toBeDefined()
    for (const g of ['axes_0', 'axes_1', 'axes_2', 'axes_3']) expect(positionOf(g)).toBeUndefined()
  })

  it('对照：只选中组，从成员子图里的线起手拖，照旧整组平移（上一轮用例保持绿）', async () => {
    await mount()
    act(() => useUiStore.getState().setSelectedGid(GROUP))
    await drag(ON_C_LINE, 40)
    const dfx = 40 / LAYOUT.width
    for (const g of ['axes_1', 'axes_2', 'axes_3']) {
      expect(positionOf(g)![0]).toBeCloseTo(POS[g][0] + dfx, 4)
    }
    expect(useUiStore.getState().selectedGids).toEqual([GROUP])
  })

  it('对照：选区 = 组 + A，拖 A 本身（精确命中）：按多选原有行为，组与 A 一起走', async () => {
    await mount()
    act(() => useUiStore.getState().setSelectedGids([GROUP, 'axes_0']))
    // 落在 A 的图幅里、避开它的标题（标题的 bbox 在 y: 0.06–0.10）
    await drag([0.1, 0.5], 40)
    const dfx = 40 / LAYOUT.width
    for (const g of ['axes_0', 'axes_1', 'axes_2', 'axes_3']) {
      expect(positionOf(g)![0]).toBeCloseTo(POS[g][0] + dfx, 4)
    }
    expect(useUiStore.getState().selectedGids).toEqual([GROUP, 'axes_0'])
  })
})

/**
 * 等宽 / 等高以**最后选中的那一个**为基准（`layoutBoxes` 取末位）。组当一个单位参与时，单位按选区
 * 原来的顺序排：先选 A 再选组 → 组是基准；反过来 A 是基准。组的位置按它自己、它的成员或几何落在
 * 成员上的元素最先出现的那一处算（Codex #691）。
 */
describe('对齐单位按选区顺序：等宽的基准是最后选中的那一个', () => {
  const GROUP_W = 0.5 // B 左边到色条右边

  it('先选 A、再选组：组是基准，A 变成组的宽，组不动', async () => {
    act(() => useUiStore.getState().setSelectedGids(['axes_0', GROUP]))
    expect(alignSelectedPanelElements('p1', 'samew').ok).toBe(true)
    expect(positionOf('axes_0')![2]).toBeCloseTo(GROUP_W, 6)
    for (const g of ['axes_1', 'axes_2', 'axes_3']) expect(positionOf(g)).toBeUndefined()
  })

  it('先选组、再选 A：A 是基准，组整体缩成 A 的宽，A 不动', async () => {
    act(() => useUiStore.getState().setSelectedGids([GROUP, 'axes_0']))
    expect(alignSelectedPanelElements('p1', 'samew').ok).toBe(true)
    expect(positionOf('axes_0')).toBeUndefined()
    const k = POS.axes_0[2] / GROUP_W
    for (const g of ['axes_1', 'axes_2', 'axes_3']) expect(positionOf(g)![2]).toBeCloseTo(POS[g][2] * k, 6)
  })

  it('组的成员先于 A 被点名、组在最后：组的位置按成员那一处算，A 仍是末位基准', async () => {
    act(() => useUiStore.getState().setSelectedGids(['axes_1', 'axes_0', GROUP]))
    expect(alignSelectedPanelElements('p1', 'samew').ok).toBe(true)
    expect(positionOf('axes_0')).toBeUndefined()
    const k = POS.axes_0[2] / GROUP_W
    expect(positionOf('axes_1')![2]).toBeCloseTo(POS.axes_1[2] * k, 6)
  })
})

