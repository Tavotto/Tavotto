/**
 * `usePanelDisplayView` 与 `usePanelRender` 的订阅粒度回归测试。
 *
 * 目标：
 *   1. 更新无关面板的 `byKey` / `latest` 不得扇出重渲染其他已挂载面板（含 20 面板规模验证
 *      及同文件不同变体副本已命中 exact 时的隔离）；
 *   2. 本面板自身的 exact / evicted / raster / fallback / latest 变更、变体切换与撤销、
 *      以及项目归属过滤必须 100% 保持响应式且无快照抖动。
 */
import { act, useRef } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { Manifest } from '@/lib/api'
import {
  renderKey,
  renderKeyOf,
  usePanelDisplayView,
  usePanelRender,
  useRenderStore,
  type PanelDisplayView,
} from './renderStore'
import type { PanelObject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const makeManifest = (stem: string): Manifest =>
  ({ stem, size_mm: [80, 60], elements: [] }) as unknown as Manifest

const makePanel = (
  id: string,
  fileId: string,
  overrides: unknown[] = [],
  extra: Partial<PanelObject> = {},
): PanelObject =>
  ({
    id,
    type: 'panel',
    x: 0,
    y: 0,
    w: 80,
    h: 60,
    fileId,
    fileKind: 'pdf',
    nativeW: 80,
    nativeH: 60,
    script: 'fig.py',
    overrides,
    ...extra,
  }) as unknown as PanelObject

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  useRenderStore.getState().clear()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  useRenderStore.getState().clear()
})

describe('usePanelDisplayView 订阅隔离（无跨面板扇出）', () => {
  it('20 个已挂载面板中更新单个面板，其余 19 个面板 0 次额外重渲染', () => {
    const panels = Array.from({ length: 20 }, (_, i) =>
      makePanel(`p-${i}`, `Fig${i}.pdf`),
    )
    const counts = new Map<string, number>()

    function Probe({ obj }: { obj: PanelObject }) {
      const view = usePanelDisplayView(obj)
      const render = usePanelRender(obj)
      counts.set(obj.id, (counts.get(obj.id) ?? 0) + 1)
      return <div data-id={obj.id} data-kind={view?.kind ?? 'none'} data-rev={render?.rev ?? 0} />
    }

    // 预置全部 20 个面板的初始精确渲染
    const initialByKey: Record<string, unknown> = {}
    const initialLatest: Record<string, string> = {}
    for (const p of panels) {
      const key = renderKeyOf(p)
      initialByKey[key] = {
        fileId: p.fileId,
        status: 'ready',
        svg: `<svg data-p="${p.id}"/>`,
        manifest: makeManifest(p.id),
        rev: 1,
        stale: false,
        lastPatches: JSON.stringify(p.overrides),
        preview: { mode: 'vector' },
      }
      initialLatest[p.fileId] = key
    }
    useRenderStore.setState({ byKey: initialByKey, latest: initialLatest } as never)

    act(() => {
      root.render(
        <>
          {panels.map((p) => (
            <Probe key={p.id} obj={p} />
          ))}
        </>,
      )
    })

    // 挂载后归零计数，只量 store 更新引发的额外重渲染
    counts.clear()

    // 连续更新 p-0 的条目与 latest 5 次
    for (let rev = 2; rev <= 6; rev++) {
      act(() => {
        const key0 = renderKeyOf(panels[0])
        const prev = useRenderStore.getState()
        useRenderStore.setState({
          byKey: {
            ...prev.byKey,
            [key0]: {
              ...prev.byKey[key0],
              svg: `<svg data-p="p-0" data-rev="${rev}"/>`,
              rev,
            },
          },
          latest: { ...prev.latest, [panels[0].fileId]: key0 },
        })
      })
    }

    expect(counts.get('p-0')).toBe(5)
    let unrelatedRenders = 0
    for (let i = 1; i < panels.length; i++) {
      unrelatedRenders += counts.get(`p-${i}`) ?? 0
    }
    expect(unrelatedRenders).toBe(0)
  })

  it('同文件不同变体的兄弟面板更新 latest，已命中 exact 的面板 0 次重渲染', () => {
    const panelA = makePanel('a', 'Shared.pdf', [{ gid: 't', prop: 'text', value: 'A' }])
    const panelB = makePanel('b', 'Shared.pdf', [{ gid: 't', prop: 'text', value: 'B' }])
    const keyA = renderKeyOf(panelA)
    const keyB = renderKeyOf(panelB)

    useRenderStore.setState({
      byKey: {
        [keyA]: {
          fileId: 'Shared.pdf',
          status: 'ready',
          svg: '<svg data-v="A"/>',
          manifest: makeManifest('A'),
          rev: 1,
          stale: false,
          lastPatches: JSON.stringify(panelA.overrides),
          preview: { mode: 'vector' },
        },
      },
      latest: { 'Shared.pdf': keyA },
    } as never)

    let rendersA = 0
    let rendersB = 0
    function Probe({ obj, onRender }: { obj: PanelObject; onRender: () => void }) {
      const view = usePanelDisplayView(obj)
      const render = usePanelRender(obj)
      onRender()
      return <div data-id={obj.id} data-kind={view?.kind} data-svg={view?.svg ?? ''} data-rev={render?.rev ?? 0} />
    }

    act(() => {
      root.render(
        <>
          <Probe obj={panelA} onRender={() => { rendersA++ }} />
          <Probe obj={panelB} onRender={() => { rendersB++ }} />
        </>,
      )
    })

    rendersA = 0
    rendersB = 0

    // 兄弟面板 B 完成渲染，同时改写 byKey[keyB] 与 latest['Shared.pdf']
    act(() => {
      const prev = useRenderStore.getState()
      useRenderStore.setState({
        byKey: {
          ...prev.byKey,
          [keyB]: {
            fileId: 'Shared.pdf',
            status: 'ready',
            svg: '<svg data-v="B"/>',
            manifest: makeManifest('B'),
            rev: 2,
            stale: false,
            lastPatches: JSON.stringify(panelB.overrides),
            preview: { mode: 'vector' },
          },
        },
        latest: { ...prev.latest, 'Shared.pdf': keyB },
      } as never)
    })

    expect(rendersA).toBe(0)
    expect(rendersB).toBe(1)
    expect(host.querySelector('[data-id="b"]')?.getAttribute('data-kind')).toBe('exact')
  })
})

describe('usePanelDisplayView 完整响应式与回退语义', () => {
  it('自身 exact / evicted / raster / fallback / latest 更新都能准确重渲染', () => {
    const p = makePanel('a', 'Fig1.pdf', [{ gid: 't', prop: 'text', value: 'v2' }])
    const keyV2 = renderKeyOf(p)
    const keyV1 = renderKey('Fig1.pdf', [{ gid: 't', prop: 'text', value: 'v1' }])
    const latest = { view: null as PanelDisplayView | null }

    function Probe({ obj, pj }: { obj: PanelObject; pj?: string | null }) {
      latest.view = usePanelDisplayView(obj, pj)
      return <div data-kind={latest.view?.kind ?? 'null'} />
    }

    act(() => {
      root.render(<Probe obj={p} />)
    })
    expect(latest.view?.kind).toBe('empty')

    // 1. 写入 latest[fileId] 指向 v1 → 触发 fallback 重渲染
    act(() => {
      useRenderStore.setState({
        byKey: {
          [keyV1]: {
            fileId: 'Fig1.pdf',
            status: 'ready',
            svg: '<svg data-v="1"/>',
            manifest: makeManifest('v1'),
            rev: 1,
            stale: false,
            lastPatches: JSON.stringify([{ gid: 't', prop: 'text', value: 'v1' }]),
            preview: { mode: 'vector' },
          },
        },
        latest: { 'Fig1.pdf': keyV1 },
      } as never)
    })
    expect(latest.view?.kind).toBe('fallback')
    expect(latest.view?.sourceKey).toBe(keyV1)
    expect(latest.view?.svg).toBe('<svg data-v="1"/>')

    // 2. 更新 fallback 条目本身的 SVG → 再次重渲染
    act(() => {
      const prev = useRenderStore.getState()
      useRenderStore.setState({
        byKey: {
          ...prev.byKey,
          [keyV1]: { ...prev.byKey[keyV1], svg: '<svg data-v="1b"/>', rev: 2 },
        },
      })
    })
    expect(latest.view?.kind).toBe('fallback')
    expect(latest.view?.svg).toBe('<svg data-v="1b"/>')

    // 3. 写入自身 exact → 切到 exact
    act(() => {
      const prev = useRenderStore.getState()
      useRenderStore.setState({
        byKey: {
          ...prev.byKey,
          [keyV2]: {
            fileId: 'Fig1.pdf',
            status: 'ready',
            svg: '<svg data-v="2"/>',
            manifest: makeManifest('v2'),
            rev: 3,
            stale: false,
            lastPatches: JSON.stringify(p.overrides),
            preview: { mode: 'vector' },
          },
        },
        latest: { ...prev.latest, 'Fig1.pdf': keyV2 },
      } as never)
    })
    expect(latest.view?.kind).toBe('exact')
    expect(latest.view?.sourceKey).toBe(keyV2)
    expect(latest.view?.svg).toBe('<svg data-v="2"/>')

    // 4. SVG 被预算淘汰（svgEvicted）→ 切到 evicted，不掉回 fallback
    act(() => {
      const prev = useRenderStore.getState()
      useRenderStore.setState({
        byKey: {
          ...prev.byKey,
          [keyV2]: { ...prev.byKey[keyV2], svg: null, svgEvicted: true },
        },
      })
    })
    expect(latest.view?.kind).toBe('evicted')
    expect(latest.view?.sourceKey).toBe(keyV2)

    // 5. 切到 raster 预览模式 → 切到 raster
    act(() => {
      const prev = useRenderStore.getState()
      useRenderStore.setState({
        byKey: {
          ...prev.byKey,
          [keyV2]: { ...prev.byKey[keyV2], svg: null, svgEvicted: false, preview: { mode: 'raster' } },
        },
      } as never)
    })
    expect(latest.view?.kind).toBe('raster')
    expect(latest.view?.sourceKey).toBe(keyV2)
  })

  it('变体切换与撤销命中缓存立即切换视图，且无关坐标变化保持引用稳定', () => {
    const pV1 = makePanel('a', 'Fig1.pdf', [{ gid: 't', prop: 'text', value: 'v1' }])
    const pV2 = makePanel('a', 'Fig1.pdf', [{ gid: 't', prop: 'text', value: 'v2' }])
    const keyV1 = renderKeyOf(pV1)
    const keyV2 = renderKeyOf(pV2)

    useRenderStore.setState({
      byKey: {
        [keyV1]: {
          fileId: 'Fig1.pdf',
          status: 'ready',
          svg: '<svg data-v="1"/>',
          manifest: makeManifest('v1'),
          rev: 1,
          stale: false,
          lastPatches: JSON.stringify(pV1.overrides),
          preview: { mode: 'vector' },
        },
        [keyV2]: {
          fileId: 'Fig1.pdf',
          status: 'ready',
          svg: '<svg data-v="2"/>',
          manifest: makeManifest('v2'),
          rev: 2,
          stale: false,
          lastPatches: JSON.stringify(pV2.overrides),
          preview: { mode: 'vector' },
        },
      },
      latest: { 'Fig1.pdf': keyV2 },
    } as never)

    const seen: Array<PanelDisplayView | null> = []
    function Probe({ obj }: { obj: PanelObject }) {
      const view = usePanelDisplayView(obj)
      const ref = useRef(0)
      ref.current++
      seen.push(view)
      return <div data-svg={view?.svg ?? ''} />
    }

    act(() => root.render(<Probe obj={pV2} />))
    expect(seen.at(-1)?.svg).toBe('<svg data-v="2"/>')

    // 仅拖动坐标（panel 新引用，渲染键未变）：视图引用保持稳定
    const beforeDrag = seen.at(-1)
    act(() => root.render(<Probe obj={{ ...pV2, x: 25, y: 15 }} />))
    expect(seen.at(-1)).toBe(beforeDrag)

    // 撤销回 v1（命中缓存，不发请求）：立刻切换到 v1
    act(() => root.render(<Probe obj={pV1} />))
    expect(seen.at(-1)?.kind).toBe('exact')
    expect(seen.at(-1)?.svg).toBe('<svg data-v="1"/>')

    // 重做回 v2
    act(() => root.render(<Probe obj={pV2} />))
    expect(seen.at(-1)?.kind).toBe('exact')
    expect(seen.at(-1)?.svg).toBe('<svg data-v="2"/>')
  })

  it('带项目归属 pj 过滤：异项目条目被屏蔽，同项目条目写入后立刻生效', () => {
    const p = makePanel('a', 'Fig1.pdf')
    const key = renderKeyOf(p)
    const latest = { view: null as PanelDisplayView | null }

    function Probe({ obj, pj }: { obj: PanelObject; pj: string }) {
      latest.view = usePanelDisplayView(obj, pj)
      return <div data-kind={latest.view?.kind ?? 'null'} />
    }

    useRenderStore.setState({
      byKey: {
        [key]: {
          fileId: 'Fig1.pdf',
          projectId: 'proj-B',
          status: 'ready',
          svg: '<svg data-pj="B"/>',
          manifest: makeManifest('B'),
          rev: 1,
          stale: false,
          lastPatches: JSON.stringify(p.overrides),
          preview: { mode: 'vector' },
        },
      },
      latest: { 'Fig1.pdf': key },
    } as never)

    act(() => root.render(<Probe obj={p} pj="proj-A" />))
    expect(latest.view?.kind).toBe('empty')

    // 写入同项目渲染后立即响应
    act(() => {
      useRenderStore.setState({
        byKey: {
          [key]: {
            fileId: 'Fig1.pdf',
            projectId: 'proj-A',
            status: 'ready',
            svg: '<svg data-pj="A"/>',
            manifest: makeManifest('A'),
            rev: 2,
            stale: false,
            lastPatches: JSON.stringify(p.overrides),
            preview: { mode: 'vector' },
          },
        },
        latest: { 'Fig1.pdf': key },
      } as never)
    })
    expect(latest.view?.kind).toBe('exact')
    expect(latest.view?.svg).toBe('<svg data-pj="A"/>')
  })
})
