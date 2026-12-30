/**
 * 「一个量只留一个 override 地址」的写入口（`upsertOverrides` + `lib/aliasOverrides.ts`）。
 *
 * 引擎里窄端永远排在广播之后应用：先把图例标题元素的字号改 9、再在图例上把「标题字号」改 11，
 * 两条都在时图上仍是 9，而图例控件读自己那条显示 11——「改了、图不变、控件说已改」。事实来自 manifest
 * 元素的 `alias_covers`（引擎 `overrides.alias_covers`），写入口在同一次 commit 里清掉另一个地址。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { aliasCovered } from '@/lib/aliasOverrides'
import type { Manifest, ManifestElement } from '@/lib/api'
import { clearOverride, isSharedValueEdited, readPanelOverride, setOverride, setOverrides, unhideElement } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { useRenderStore } from '@/store/renderStore'
import { seedExactRender } from '@/test/renderFixtures'
import { type PanelObject } from '@/types/document'
import { oldProject } from '@/test/oldProject'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: () => new Promise(() => {}),
}))

const LEG = 'axes_0.legend'
const TITLE = 'axes_0.legend.title'
const T0 = 'axes_0.legend.texts_0'
const T1 = 'axes_0.legend.texts_1'
const CB = 'axes_1.colorbar'
const CB_X = 'axes_2.ticks_x'
const CB_Y = 'axes_2.ticks_y'

const el = (gid: string, extra: Partial<ManifestElement> = {}): ManifestElement =>
  ({ gid, role: 'text', label: gid, editable: [], ...extra }) as ManifestElement

const MANIFEST = {
  elements: [
    el(LEG, {
      role: 'legend',
      alias_covers: { title_fontsize: { fontsize: [TITLE] }, fontsize: { fontsize: [T0, T1] } },
      alias_pure: ['title_fontsize'],
    }),
    el(TITLE),
    el(T0),
    el(T1),
    el(CB, {
      role: 'colorbar',
      alias_covers: { tick_fontsize: { fontsize: [CB_X, CB_Y] }, tick_color: { color: [CB_X, CB_Y] } },
    }),
    el(CB_X),
    el(CB_Y),
  ],
} as unknown as Manifest

const panel = (overrides: PanelObject['overrides']): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    fileId: 'Fig1.pdf',
    fileKind: 'pdf',
    x: 0,
    y: 0,
    w: 40,
    h: 30,
    nativeW: 40,
    nativeH: 30,
    script: 'fig.py',
    overrides,
  }) as PanelObject

const ov = () => (useDocumentStore.getState().doc.objects[0] as PanelObject).overrides
const past = () => useDocumentStore.getState().past.length

async function seed(overrides: PanelObject['overrides'], manifest: Manifest | null = MANIFEST) {
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_alias_' + Math.random())
  useDocumentStore.getState().commit(literal('放对象'), (d) => {
    d.objects.push(panel(overrides))
  })
  useDocumentStore.setState({ past: [], future: [] })
  if (manifest) seedExactRender(useDocumentStore.getState().doc.objects[0] as PanelObject, manifest)
}

beforeEach(() => useRenderStore.getState().clear())

describe('图例标题（1:1）', () => {
  it('先窄后广：写图例「标题字号」清掉标题元素上的字号 override', async () => {
    await seed([{ gid: TITLE, prop: 'fontsize', value: 9 }])
    setOverride('p1', LEG, 'title_fontsize', 11, true)
    expect(ov()).toEqual([{ gid: LEG, prop: 'title_fontsize', value: 11 }])
    expect(past()).toBe(1)
  })

  it('先广后窄：写标题元素的字号清掉图例上的「标题字号」', async () => {
    await seed([{ gid: LEG, prop: 'title_fontsize', value: 11 }])
    setOverride('p1', TITLE, 'fontsize', 9, true)
    expect(ov()).toEqual([{ gid: TITLE, prop: 'fontsize', value: 9 }])
    expect(past()).toBe(1)
  })

  it('撤销一次回到写之前（被清掉的那条也回来）', async () => {
    await seed([{ gid: TITLE, prop: 'fontsize', value: 9 }])
    setOverride('p1', LEG, 'title_fontsize', 11, true)
    useDocumentStore.getState().undo()
    expect(ov()).toEqual([{ gid: TITLE, prop: 'fontsize', value: 9 }])
  })

  it('同值写入但另一个地址上留着旧 override：不是 no-op，要清掉', async () => {
    await seed([
      { gid: LEG, prop: 'title_fontsize', value: 11 },
      { gid: TITLE, prop: 'fontsize', value: 9 },
    ])
    setOverride('p1', LEG, 'title_fontsize', 11, true)
    expect(ov()).toEqual([{ gid: LEG, prop: 'title_fontsize', value: 11 }])
  })
})

describe('图例整体字号 vs 单条（1:多）', () => {
  it('写整体字号清掉每条图例项上的字号，不碰别的 prop', async () => {
    await seed([
      { gid: T0, prop: 'fontsize', value: 5 },
      { gid: T1, prop: 'color', value: '#ff0000' },
      { gid: T1, prop: 'fontsize', value: 6 },
    ])
    setOverride('p1', LEG, 'fontsize', 8, true)
    expect(ov()).toEqual([
      { gid: T1, prop: 'color', value: '#ff0000' },
      { gid: LEG, prop: 'fontsize', value: 8 },
    ])
  })

  it('写单条字号保留整体字号（它还管着别的图例项）', async () => {
    await seed([{ gid: LEG, prop: 'fontsize', value: 8 }])
    setOverride('p1', T0, 'fontsize', 5, true)
    expect(ov()).toEqual([
      { gid: LEG, prop: 'fontsize', value: 8 },
      { gid: T0, prop: 'fontsize', value: 5 },
    ])
  })
})

describe('单条目图例：整体字号不纯，不许被反向清', () => {
  // 只有一条图例项时 `fontsize` 也是 1:1，但 `_set_legend_fontsize` 还改 `Legend._fontsize` 并重建布局
  // （示意线长 / 内边距 / 文字间距），窄端存不下——引擎不把它声明为 alias_pure
  const ONE = {
    elements: [
      el(LEG, { role: 'legend', alias_covers: { fontsize: { fontsize: [T0] } } }),
      el(T0),
    ],
  } as unknown as Manifest

  it('先改图例整体字号、再改那一条的字号：(legend, fontsize) 保留', async () => {
    await seed([{ gid: LEG, prop: 'fontsize', value: 8 }], ONE)
    setOverride('p1', T0, 'fontsize', 5, true)
    expect(ov()).toEqual([
      { gid: LEG, prop: 'fontsize', value: 8 },
      { gid: T0, prop: 'fontsize', value: 5 },
    ])
  })

  it('对照：同样 1:1 但被声明为纯别名时才反向清', async () => {
    const pure = {
      elements: [
        el(LEG, { role: 'legend', alias_covers: { fontsize: { fontsize: [T0] } }, alias_pure: ['fontsize'] }),
        el(T0),
      ],
    } as unknown as Manifest
    await seed([{ gid: LEG, prop: 'fontsize', value: 8 }], pure)
    setOverride('p1', T0, 'fontsize', 5, true)
    expect(ov()).toEqual([{ gid: T0, prop: 'fontsize', value: 5 }])
  })
})

describe('色条刻度字号', () => {
  it('写色条「刻度字号」清掉色条轴刻度组上的字号；刻度颜色那条不动', async () => {
    await seed([
      { gid: CB_X, prop: 'fontsize', value: 6 },
      { gid: CB_Y, prop: 'fontsize', value: 7 },
      { gid: CB_X, prop: 'color', value: '#00ff00' },
    ])
    setOverride('p1', CB, 'tick_fontsize', 9, true)
    expect(ov()).toEqual([
      { gid: CB_X, prop: 'color', value: '#00ff00' },
      { gid: CB, prop: 'tick_fontsize', value: 9 },
    ])
  })

  it('写其中一组刻度保留色条的「刻度字号」（1:2，它还管着另一组）', async () => {
    await seed([{ gid: CB, prop: 'tick_fontsize', value: 9 }])
    setOverride('p1', CB_X, 'fontsize', 6, true)
    expect(ov()).toHaveLength(2)
  })
})

describe('关联图元的显示开关', () => {
  const line = 'axes_0.lines_0'
  const fill = 'axes_0.fill_0'
  const prop = 'visible'
  function visibility(original?: boolean): Manifest {
    const member = (gid: string, peer: string) => el(gid, {
      editable: [{ prop, type: 'bool', value: false, value_original: gid === fill ? original : undefined }],
      alias_pure: [prop],
      alias_covers: { visible: { visible: [peer] } },
    })
    return { ...MANIFEST, elements: [member(line, fill), member(fill, line)] }
  }

  it('从边界线恢复整组时清除带上的临时隐藏，撤销一次可还原', async () => {
    const hidden = [{ gid: fill, prop, value: false }]
    await seed(hidden, visibility(true))
    unhideElement('p1', line)
    expect(ov()).toEqual([])
    expect(past()).toBe(1)
    useDocumentStore.getState().undo()
    expect(ov()).toEqual(hidden)
  })

  it('源图里就已经隐藏的对象需要显式打开，包括从另一端再次隐藏后', async () => {
    for (const overrides of [[], [{ gid: fill, prop, value: false }]]) {
      await seed(overrides, visibility(overrides.length ? false : undefined))
      unhideElement('p1', line)
      expect(ov()).toEqual([{ gid: line, prop, value: true }])
      expect(past()).toBe(1)
    }
  })
})

describe('批量写入与退化', () => {
  it('同一批里两端一起写：都保留（窄端赢是引擎既有语义），只清批外的', async () => {
    await seed([{ gid: T0, prop: 'fontsize', value: 5 }, { gid: T1, prop: 'fontsize', value: 6 }])
    setOverrides('p1', literal('批量'), [
      { gid: LEG, prop: 'fontsize', value: 8 },
      { gid: T0, prop: 'fontsize', value: 7 },
    ])
    expect(ov()).toEqual([
      { gid: T0, prop: 'fontsize', value: 7 },
      { gid: LEG, prop: 'fontsize', value: 8 },
    ])
    expect(past()).toBe(1)
  })

  it('没有 manifest / 旧引擎没发 alias_covers：退化为只 upsert，不报错', async () => {
    await seed([{ gid: TITLE, prop: 'fontsize', value: 9 }], null)
    setOverride('p1', LEG, 'title_fontsize', 11, true)
    expect(ov()).toEqual([
      { gid: TITLE, prop: 'fontsize', value: 9 },
      { gid: LEG, prop: 'title_fontsize', value: 11 },
    ])
    useRenderStore.getState().clear()
    await seed([{ gid: TITLE, prop: 'fontsize', value: 9 }], { elements: [el(LEG), el(TITLE)] } as unknown as Manifest)
    setOverride('p1', LEG, 'title_fontsize', 11, true)
    expect(ov()).toHaveLength(2)
  })
})


it('shares one range across reciprocal axes, including reading, replacing, resetting and undo from another facet', async () => {
  const axis = (gid: string, peers: string[]) => el(gid, {
    role: 'axes', alias_covers: { xlim: { xlim: peers } }, alias_pure: ['xlim'],
  })
  const manifest = { elements: [
    axis('axes_1', ['axes_2', 'axes_3']), axis('axes_2', ['axes_1']), axis('axes_3', ['axes_1']),
    el('axes_4', { role: 'axes' }),
  ] } as Manifest
  const start = [{ gid: 'axes_2', prop: 'xlim', value: [1, 10] }, { gid: 'axes_4', prop: 'xlim', value: [3, 9] }]
  const read = (gid: string) => readPanelOverride(useDocumentStore.getState().doc.objects[0] as PanelObject, gid, 'xlim')?.value
  await seed(start, manifest)
  expect(read('axes_3')).toEqual([1, 10])
  expect(aliasCovered(manifest, 'axes_3', 'xlim')).toEqual([
    { gid: 'axes_1', prop: 'xlim' },
    { gid: 'axes_2', prop: 'xlim' },
  ])

  setOverride('p1', 'axes_3', 'xlim', [1, 100], true)
  expect(ov()).toEqual([start[1], { gid: 'axes_3', prop: 'xlim', value: [1, 100] }])
  expect(read('axes_2')).toEqual([1, 100])

  clearOverride('p1', 'axes_2', 'xlim')
  expect(ov()).toEqual([start[1]])
  expect(read('axes_2')).toBeUndefined()
  useDocumentStore.getState().undo()
  expect(read('axes_2')).toEqual([1, 100])
  useDocumentStore.getState().undo()
  expect(ov()).toEqual(start)
})

describe('declared series positions', () => {
  const rank = (gid: string, value: number) => ({ gid, prop: 'zorder', value })
  const order = [['point'], ['second'], ['band', 'lower', 'upper'], ['fit']]
  const grouped = (gid: string, peers: string[]) => el(gid, {
    alias_covers: { zorder: { zorder: peers } }, alias_pure: ['zorder'],
  })
  const manifest = { series_orders: [order], elements: [
    el('point'), el('second'), grouped('band', ['lower', 'upper']),
    grouped('lower', ['band']), grouped('upper', ['band']), el('fit'), el('outside'),
  ] } as Manifest

  it('moves the same member again while the first render is pending, in one history step per edit', async () => {
    const outside = rank('outside', 4.75)
    await seed([outside], manifest)
    setOverride('p1', 'fit', 'zorder', 1, true)
    setOverride('p1', 'second', 'zorder', 1, true)
    expect(ov()).toEqual([outside, rank('fit', 2), rank('second', 1)])
    setOverride('p1', 'fit', 'zorder', 1, true)
    expect(ov()).toEqual([outside, rank('fit', 1), rank('second', 2)])
    expect(past()).toBe(3)
    useDocumentStore.getState().undo()
    expect(ov()).toEqual([outside, rank('fit', 2), rank('second', 1)])
    useDocumentStore.getState().redo()
    expect(ov()).toEqual([outside, rank('fit', 1), rank('second', 2)])
  })

  it('keeps both edges at the fill position, including reset and undo from a sibling', async () => {
    await seed([rank('fit', 1), rank('lower', 2)], manifest)
    setOverride('p1', 'upper', 'zorder', 1, true)
    expect(ov()).toEqual([rank('fit', 2), rank('upper', 1)])
    const current = useDocumentStore.getState().doc.objects[0] as PanelObject
    expect(readPanelOverride(current, 'lower', 'zorder')?.value).toBe(1)
    clearOverride('p1', 'band', 'zorder')
    expect(ov()).toEqual([rank('fit', 2)])
    useDocumentStore.getState().undo()
    expect(ov()).toEqual([rank('fit', 2), rank('upper', 1)])
  })

  it('leaves continuous zorder independent on any undeclared axes', async () => {
    await seed([rank('fit', 2), rank('second', 1)], { elements: manifest.elements } as Manifest)
    setOverride('p1', 'fit', 'zorder', 0.5, true)
    expect(ov()).toEqual([rank('fit', 0.5), rank('second', 1)])
  })
})

describe('共享坐标轴：任何一格都看得到「已修改」', () => {
  const axis = (gid: string, peer: string) =>
    el(gid, { role: 'axes', alias_covers: { xlim: { xlim: [peer] } }, alias_pure: ['xlim'] })
  const SHARED = { elements: [axis('axes_0', 'axes_1'), axis('axes_1', 'axes_0'), el('axes_2')] } as unknown as Manifest
  const at = (gid: string) =>
    isSharedValueEdited(useDocumentStore.getState().doc.objects[0] as PanelObject, gid, 'xlim')
  const EDIT = { gid: 'axes_0', prop: 'xlim', value: [0, 5] }

  it('没有来源样式：改一格，共用的那格也算改过，没共用的不算', async () => {
    await seed([EDIT], SHARED)
    expect([at('axes_0'), at('axes_1'), at('axes_2')]).toEqual([true, true, false])
  })

  it('带来源样式：与原图相同不算；改了以后共用的两格都算', async () => {
    await seed([EDIT], SHARED)
    const source = (value: unknown) => useDocumentStore.setState((s) => ({
      doc: { ...s.doc, objects: [{ ...(s.doc.objects[0] as PanelObject), sourceStyles: { of: { fileId: (s.doc.objects[0] as PanelObject).fileId }, overrides: [{ ...EDIT, value }] } }] },
    }))
    source([0, 5])
    expect([at('axes_0'), at('axes_1')]).toEqual([false, false])
    source([0, 9])
    expect([at('axes_0'), at('axes_1'), at('axes_2')]).toEqual([true, true, false])
  })
})

describe('联动轴（引擎下发单向的 alias_covers）', () => {
  // 父轴与直链子轴互相让位；带偏移的子轴不在清理方。
  const LINKED = {
    elements: [
      el('axes_0', { role: 'axes', alias_covers: { ylim: { ylim: ['axes_1'] } } }),
      el('axes_1', { role: 'axes', alias_covers: { ylim: { ylim: ['axes_0'] } } }),
    ],
  } as unknown as Manifest

  it('父 → 子 → 父：旧的子层值让位，撤销一步还原', async () => {
    await seed([], LINKED)
    setOverride('p1', 'axes_0', 'ylim', [20, 100], true)
    setOverride('p1', 'axes_1', 'ylim', [30, 110], true)
    expect(ov()).toEqual([{ gid: 'axes_1', prop: 'ylim', value: [30, 110] }])
    setOverride('p1', 'axes_0', 'ylim', [40, 120], true)
    expect(ov()).toEqual([{ gid: 'axes_0', prop: 'ylim', value: [40, 120] }])
    expect(past()).toBe(3)
    useDocumentStore.getState().undo()
    expect(ov()).toEqual([{ gid: 'axes_1', prop: 'ylim', value: [30, 110] }])
  })
})
