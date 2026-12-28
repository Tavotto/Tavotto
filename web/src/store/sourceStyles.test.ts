import { describe, expect, it, vi } from 'vitest'
import {
  editsToCarry, followedSource, isEdited, isFontPartEdited, overrideCounts, restoredOverrides, setSourceOverrides,
  sourceOverridesOf, userEditCount, userEdits,
} from '@/lib/overrideCounts'
import { clearOverrides, resetOverrides, setFigureFontChoice, restoreElementEdits, setOverrides, unhideElement } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { restorableTargets, restoreCanvasStyle } from '@/store/styleBinding'
import { emptyProject, type PanelObject, type PanelOverride } from '@/types/document'

const o = (gid: string, prop: string, value: unknown): PanelOverride => ({ gid, prop, value })
const SOURCE = [o('a', 'color', '#111111'), o('a', 'linewidth', 2), o('b', 'fontsize', 9)]

/** 只看样式差别的用例用的最小面板 */
const sourced = (overrides: PanelOverride[], source?: PanelOverride[]) => {
  const p = { fileId: 'iris.svg', overrides } as PanelObject
  if (source) setSourceOverrides(p, source)
  return p
}

describe('来源样式与用户修改', () => {
  it('刚导入不算修改；改值、新增、去掉来源项都算', () => {
    expect(userEdits(SOURCE, SOURCE)).toEqual([])
    const now = [o('a', 'color', '#ff0000'), o('b', 'fontsize', 9), o('b', 'color', '#000000')]
    expect(userEdits(now, SOURCE)).toEqual([now[0], now[2], SOURCE[1]])
    expect(isEdited(sourced(now, SOURCE), 'a', 'linewidth')).toBe(true)
    expect(isEdited(sourced(now, SOURCE), 'b', 'fontsize')).toBe(false)
  })

  it('带出去的修改（发给 AI、同步到别的图）不含原图样式；没有来源样式时是原来那份列表', () => {
    const now = [o('a', 'color', '#ff0000'), SOURCE[2]]
    expect(editsToCarry(sourced(now, SOURCE))).toEqual([now[0]])
    expect(editsToCarry(sourced(now))).toBe(now)
  })

  it('同一地址有重复项：只看最后生效的那条，计数、状态点、带出去的修改三处一致', () => {
    const red = o('a', 'color', '#ff0000')
    const same = [red, ...SOURCE]
    expect(userEditCount(same, SOURCE)).toBe(0)
    expect(isEdited(sourced(same, SOURCE), 'a', 'color')).toBe(false)
    expect(editsToCarry(sourced(same, SOURCE))).toEqual([])
    const changed = [...SOURCE, o('a', 'color', '#00ff00'), red]
    expect(editsToCarry(sourced(changed, SOURCE))).toEqual([red])
    expect(userEditCount([], [red, ...SOURCE])).toBe(SOURCE.length)
    expect(restoredOverrides(changed, SOURCE, [red])).toEqual(SOURCE)
  })

  it('没有来源样式时与从前一样：列表里有就是改过', () => {
    expect(userEdits(SOURCE)).toEqual(SOURCE)
    expect(restoredOverrides(SOURCE, undefined, [SOURCE[0]])).toEqual(SOURCE.slice(1))
  })

  it('恢复回到来源值，去掉的来源项找得回；全部放回后与来源逐字相同', () => {
    const now = [o('b', 'fontsize', 20), o('a', 'color', '#ff0000'), o('c', 'alpha', 0.5)]
    expect(restoredOverrides(now, SOURCE, [now[1], o('a', 'linewidth', 0)])).toEqual(
      [now[0], SOURCE[0], now[2], SOURCE[1]])
    expect(JSON.stringify(restoredOverrides(now, SOURCE, [...now, ...SOURCE]))).toBe(JSON.stringify(SOURCE))
  })

  const keys = (...list: PanelOverride[]) => list.map(({ gid, prop }) => ({ gid, prop }))

  it('预览给的原图值来源跟着走；用户自己改的别处不动，撤掉的没改项也跟着撤', () => {
    const before = [...SOURCE.slice(0, 2), o('b', 'fontsize', 20)]
    const after = [o('a', 'color', '#222222'), before[2]]
    const next = followedSource(SOURCE, before, after, keys(after[0], SOURCE[1]))
    expect(userEdits(after, next)).toEqual([before[2]])
  })

  it('没给名单就一条也不跟：撤掉的项仍算一处修改，恢复找得回', () => {
    const after = [o('a', 'color', '#222222'), SOURCE[2]]
    const next = followedSource(SOURCE, SOURCE, after, [])
    expect(next).toEqual(SOURCE)
    expect(userEdits(after, next)).toEqual([after[0], SOURCE[1]])
    expect(restoredOverrides(after, next, userEdits(after, next))).toEqual(SOURCE)
  })

  it('带图表更新的预览混入按用户修改算出来的值：撤项与补值照名单跟，算出来的仍是修改', () => {
    // 图表更新那条路：先撤掉继承的旧值，再写进补丁，一次算出来源
    const before = [SOURCE[0], SOURCE[1], o('b', 'fontsize', 13.7)]
    const after = [o('a', 'color', '#222222'), o('b', 'fontsize', 14), o('c', 'linewidth', 20)]
    const next = followedSource(SOURCE, before, after, keys(after[0], SOURCE[1]))
    expect(next).toEqual([SOURCE[2], after[0]])
    expect(userEdits(after, next)).toEqual([after[1], after[2]])
    expect(restoredOverrides(after, next, userEdits(after, next))).toEqual([SOURCE[2], after[0]])
  })

  it('同一次预览里改过的项与没改过的项分开算', () => {
    const before = [SOURCE[0], SOURCE[1], o('b', 'fontsize', 13.7)]
    const after = [o('a', 'color', '#222222'), SOURCE[1], o('b', 'fontsize', 14)]
    const next = followedSource(SOURCE, before, after, keys(after[0], after[2]))
    expect(next).toContainEqual(o('a', 'color', '#222222'))
    expect(next).toContainEqual(SOURCE[2])
    expect(userEdits(after, next)).toEqual([after[2]])
    expect(restoredOverrides(after, next, [after[2]])).toContainEqual(SOURCE[2])
  })

  it('用户改过的值取近似后正好等于原图值：不再算修改', () => {
    const before = [...SOURCE.slice(0, 2), o('b', 'fontsize', 9.2)]
    const after = structuredClone(SOURCE)
    const next = followedSource(SOURCE, before, after, keys(SOURCE[2]))
    expect(next).toEqual(SOURCE)
    expect(userEdits(after, next)).toEqual([])
  })

  it('由用户修改推算出的值（不在原图值名单里）仍算修改，恢复时一起撤掉', () => {
    const before = [o('a', 'color', '#111111'), o('a', 'linewidth', 2), o('b', 'fontsize', 20)]
    const after = [before[0], o('a', 'linewidth', 3), before[2]]
    const next = followedSource(SOURCE, before, after, [])
    expect(userEdits(after, next)).toEqual([after[1], after[2]])
    expect(restoredOverrides(after, next, [...after])).toEqual(SOURCE)
  })

  it.each([
    ['删掉', SOURCE.slice(0, 2)],
    ['清空', [...SOURCE.slice(0, 2), o('b', 'fontsize', null)]],
  ])('用户%s了来源样式的那一项：预览补回别的值，来源不动', (_, before) => {
    const after = [...SOURCE.slice(0, 2), o('b', 'fontsize', 11)]
    const next = followedSource(SOURCE, before, after, keys(after[2]))
    expect(next).toEqual(SOURCE)
    expect(userEdits(after, next)).toEqual([after[2]])
  })

})

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const FROM = [o('a', 'color', '#111111'), o('a', 'visible', false), o('b', 'fontsize', 9)]
const panel = () => useDocumentStore.getState().doc.objects[0] as PanelObject
const state = () => JSON.stringify([panel().overrides, sourceOverridesOf(panel())])
const undo = () => useDocumentStore.getState().undo()
const steps = () => useDocumentStore.getState().past.length

async function boot(overrides = FROM) {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_source')
  useDocumentStore.getState().commit({ key: 'test' } as never, (d) => {
    d.objects.push({
      id: 'p1', type: 'panel', x: 0, y: 0, w: 100, h: 75, fileId: 'iris.svg', fileKind: 'svg',
      nativeW: 100, nativeH: 75, overrides, sourceStyles: { of: { fileId: 'iris.svg' }, overrides: FROM },
    } as unknown as PanelObject)
  })
}

describe('带来源样式的面板：恢复与撤销', () => {
  const EDITED = [o('a', 'color', '#ff0000'), o('b', 'fontsize', 20), o('b', 'alpha', 0.5)]

  it.each([
    ['单项', () => clearOverrides('p1', { key: 'x' } as never, [{ gid: 'a', prop: 'color' }]), 3],
    ['整个元素', () => restoreElementEdits('p1', 'a'), 2],
    ['整张图', () => resetOverrides('p1'), 0],
  ] as const)('%s：一步恢复到原图样式，撤销后逐字相同', async (_name, run, left) => {
    await boot(EDITED)
    const before = state()
    const n = steps()
    run()
    expect(steps()).toBe(n + 1)
    expect(overrideCounts(panel().overrides, null, sourceOverridesOf(panel())).figure).toBe(left)
    if (!left) expect(panel().overrides.filter((x) => !x.prop.startsWith('text_box'))).toEqual(FROM)
    undo()
    expect(state()).toBe(before)
  })

  it('预览后撤销、重做，修改与来源样式一起回到对应状态；「恢复」回到刚导入', async () => {
    await boot()
    const imported = state()
    setOverrides('p1', { key: 'x' } as never, [{ gid: 'b', prop: 'fontsize', value: 13.7 }], false)
    const edited = state()
    setOverrides('p1', { key: 'y' } as never, [{ gid: 'b', prop: 'fontsize', value: 14 }], false, [])
    const previewed = state()
    expect(userEdits(panel().overrides, sourceOverridesOf(panel()))).toEqual([o('b', 'fontsize', 14)])
    undo()
    expect(state()).toBe(edited)
    useDocumentStore.getState().redo()
    expect(state()).toBe(previewed)
    resetOverrides('p1')
    expect(state()).toBe(imported)
  })

  it('刚导入没有可恢复的：不记历史、不改文档', async () => {
    await boot()
    const before = state()
    const n = steps()
    resetOverrides('p1')
    restoreElementEdits('p1', 'a')
    expect([steps(), state()]).toEqual([n, before])
  })

  it('原图本来隐藏的元素，取消隐藏写 true', async () => {
    await boot()
    unhideElement('p1', 'a')
    expect(panel().overrides.find((x) => x.prop === 'visible')?.value).toBe(true)
  })

  it('版面更新提示的值算来源：计数不变，一步撤销两份一起回去', async () => {
    await boot()
    const before = state()
    setOverrides('p1', { key: 'x' } as never, [{ gid: 'b', prop: 'fontsize', value: 11 }], false, [{ gid: 'b', prop: 'fontsize' }])
    expect(sourceOverridesOf(panel())).toContainEqual(o('b', 'fontsize', 11))
    expect(userEdits(panel().overrides, sourceOverridesOf(panel()))).toEqual([])
    undo()
    expect(state()).toBe(before)
  })
})

describe('样式面板的「恢复原样」', () => {
  const ROW = { gid: 'b', prop: 'fontsize' }
  const manifest = { elements: [{ gid: 'b', role: 'ticks', editable: [{ prop: 'fontsize', value: 9 }] }] } as never

  it('只管与原图的差别：刚导入没有；改过、删掉的都算', async () => {
    await boot()
    expect(restorableTargets(panel(), manifest)).toEqual([])
    await boot([...FROM.slice(0, 2), o('b', 'fontsize', 20)])
    expect(restorableTargets(panel(), manifest)).toEqual([ROW])
    await boot(FROM.slice(0, 2))
    expect(restorableTargets(panel(), manifest)).toEqual([ROW])
  })

  it('点了回到原图值，撤销逐字相同', async () => {
    await boot([...FROM.slice(0, 2), o('b', 'fontsize', 20)])
    useRenderStore.getState().clear()
    useRenderStore.setState({ render: vi.fn() })
    const drawn = JSON.stringify(panel().overrides)
    useRenderStore.getState().patch(renderKeyOf(panel()), {
      fileId: 'iris.svg', rev: 1, manifest, svg: '<svg/>', status: 'ready', stale: false, lastPatches: drawn, wantPatches: drawn,
    })
    useRenderStore.setState((s) => ({ latest: { ...s.latest, 'iris.svg': renderKeyOf(panel()) } }))
    const before = state()
    expect(restoreCanvasStyle()).toBe(true)
    expect(panel().overrides.filter((x) => x.gid !== 'figure')).toEqual(FROM)
    undo()
    expect(state()).toBe(before)
  })
})

describe('原图只给了字体的英文那半', () => {
  const FONT = [o('t', 'fontfamily', 'Arial')]
  const parts = () => (['primary', 'fallback'] as const).map((part) => isFontPartEdited(panel(), 't', part))

  it('刚导入两半都不算改过；只改中文那半只算一半，恢复后与原图逐字相同', async () => {
    await boot(FONT)
    useDocumentStore.getState().commit({ key: 'test' } as never, (d) => {
      setSourceOverrides(d.objects[0] as PanelObject, structuredClone(FONT))
    })
    expect(parts()).toEqual([false, false])
    setFigureFontChoice('p1', ['t'], 'fallback', 'SimSun', { key: 'x' } as never)
    expect(parts()).toEqual([false, true])
    setFigureFontChoice('p1', ['t'], 'fallback', undefined, { key: 'x' } as never)
    expect(panel().overrides.filter((x) => x.gid === 't')).toEqual(FONT)
    setFigureFontChoice('p1', ['t'], 'primary', 'Times', { key: 'x' } as never)
    setFigureFontChoice('p1', ['t'], 'primary', undefined, { key: 'x' } as never)
    expect(panel().overrides.filter((x) => x.gid === 't')).toEqual(FONT)
  })
})
