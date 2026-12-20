/** 真实调度与 store，只有传输被屏障替换。故意不响应 abort，覆盖晚回包与彻底失联。 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { syncEngine } from '@/hooks/useEngineSync'
import type { EngineRenderOptions } from '@/lib/api'
import { currentProjectId, setCurrentProjectId } from '@/lib/session'
import type { PanelObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { hasScheduledRender, requestRender, stopBuildOf } from './renderScheduler'
import { exactPanelRender, panelDisplayView, panelRender, renderKeyOf, useRenderStore } from './renderStore'

const api = vi.hoisted(() => ({ engineRender: vi.fn(), engineStop: vi.fn(async () => {}) }))
vi.mock('@/lib/api', async (load) => ({ ...(await load<typeof import('@/lib/api')>()), ...api }))

function panel(value: number, id = 'panel-a', fileId = 'kinetics.pdf'): PanelObject {
  return {
    id, fileId, fileKind: 'pdf', type: 'panel', script: 'kinetics.py',
    x: 0, y: 0, w: 80, h: 60, nativeW: 80, nativeH: 60,
    overrides: [{ gid: 'axes_0.title', prop: 'fontsize', value }],
  } as PanelObject
}

function reply(rev: number) {
  return {
    rev, warnings: [],
    manifest: { stem: 'kinetics', size_mm: [80, 60], elements: [], version: rev },
    svg: `<svg xmlns="http://www.w3.org/2000/svg"><text>${rev}</text></svg>`,
  }
}
type Attempt = {
  value: number
  signal?: AbortSignal
  complete: (result: Partial<ReturnType<typeof reply>>) => void
  fail: (error: Error) => void
}
const requests: Attempt[] = []
const store = useRenderStore.getState
const tick = () => vi.advanceTimersByTimeAsync(0)

function display(...objects: PanelObject[]) {
  useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects }, canvases: [] }))
}

beforeEach(() => {
  vi.useFakeTimers()
  store().clear()
  requests.length = 0
  api.engineRender.mockImplementation((_id: string, patches: { value: number }[], opts: EngineRenderOptions) =>
    new Promise((complete, fail) => requests.push({ value: patches[0].value, signal: opts.signal, complete, fail })))
  display()
})
afterEach(() => {
  store().clear()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('渲染租期与生命周期', () => {
  it.each(['complete', 'fail'] as const)('移除后同名同变体重建，原请求 %s 不能覆盖新一代', async (outcome) => {
    const p = panel(15)
    display(p)
    const old = store().render(p.fileId, p.overrides)
    store().reset(p.fileId)
    const current = store().render(p.fileId, p.overrides)
    expect(requests).toHaveLength(2)
    requests[1].complete(reply(2))
    await current
    if (outcome === 'complete') requests[0].complete(reply(1))
    else requests[0].fail(new Error('late'))
    await old
    expect(exactPanelRender(store(), p)).toMatchObject({ status: 'ready', rev: 2 })
    expect(requests[0].signal?.aborted).toBe(true)
  })

  it('同键定稿的调用方要等最终分辨率成功，不能在入队时提前完成', async () => {
    const p = panel(13)
    display(p)
    const first = store().render(p.fileId, p.overrides, 100)
    const done = vi.fn()
    const second = store().render(p.fileId, p.overrides).then(done)
    await tick()
    expect(done).not.toHaveBeenCalled()
    requests[0].complete(reply(1))
    await tick()
    expect(requests).toHaveLength(2)
    expect(done).not.toHaveBeenCalled()
    requests[1].complete(reply(2))
    await Promise.all([first, second])
    expect(done).toHaveBeenCalledTimes(1)
    expect(exactPanelRender(store(), p)).toMatchObject({ rev: 2, previewDpi: null })
  })

  it('脚本改动使原请求失效，下一次渲染不必等原传输响应', async () => {
    const p = panel(13)
    display(p)
    requestRender(p, 'immediate')
    store().markStale([p.fileId])
    requestRender(p, 'immediate')
    await tick()
    expect(requests).toHaveLength(2)
    requests[1].complete(reply(2))
    await tick()
    requests[0].complete(reply(1))
    await tick()
    expect(exactPanelRender(store(), p)?.rev).toBe(2)
  })

  it('100 张不同的图编辑 1000 次，最后一个使用者关掉后不留 SVG、历史索引和待办', async () => {
    let peak = 0
    for (let i = 0; i < 100; i++) {
      const file = `file ${i}.pdf`
      for (let j = 0; j < 10; j++) {
        const p = panel(10 + j, 'same-slot', file)
        display(p)
        requestRender(p, 'immediate')
        syncEngine([p], p.id)
        expect(requests.at(-1)?.value).toBe(10 + j)
        requests.at(-1)!.complete(reply(10 + j))
        await tick()
        expect(exactPanelRender(store(), p)?.rev).toBe(10 + j)
        peak = Math.max(peak, Object.keys(store().byKey).length)
      }
      display()
      syncEngine([], null)
      expect(hasScheduledRender('same-slot')).toBe(false)
      expect(vi.getTimerCount()).toBe(0)
    }
    expect(requests).toHaveLength(1000)
    expect(peak).toBeLessThanOrEqual(5)
    for (const map of [store().byKey, store().latest, store().latestSeq, store().recent, store().inconsistent]) {
      expect(Object.keys(map)).toHaveLength(0)
    }
  })

  it('另一页还有使用者时保留精确图，等最后一页关掉再释放', async () => {
    const p = panel(12)
    display(p)
    requestRender(p, 'immediate')
    syncEngine([p], p.id)
    requests[0].complete(reply(12))
    await tick()
    display()
    useDocumentStore.setState((s) => ({
      canvases: [{ ...s.doc, id: 'other-canvas', objects: [p] }],
    }))
    syncEngine([], null)
    expect(exactPanelRender(store(), p)?.rev).toBe(12)
    display()
    syncEngine([], null)
    expect(store().byKey).toEqual({})
  })

  it('项目关闭主动中止，晚回包不再分配资源', async () => {
    const p = panel(12)
    display(p)
    requestRender(p, 'immediate')
    store().clear()
    requests[0].complete(reply(1))
    await tick()
    expect(store().byKey).toEqual({})
    expect(requests[0].signal?.aborted).toBe(true)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('传输不理会取消也会在无进度窗口届满时结束，手动重试可用', async () => {
    vi.stubGlobal('__MM_RENDER_TIMEOUT_MS__', 1000)
    const p = panel(11)
    display(p)
    requestRender(p, 'immediate')
    await vi.advanceTimersByTimeAsync(1001)
    expect(requests[0].signal?.aborted).toBe(true)
    expect(store().get(renderKeyOf(p))).toMatchObject({ status: 'error', error: { key: 'render.timeout' } })
    requestRender(p, 'immediate')
    expect(requests).toHaveLength(2)
    requests[1].complete(reply(2))
    await tick()
    requests[0].complete(reply(1))
    await tick()
    expect(exactPanelRender(store(), p)?.rev).toBe(2)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('关掉最后一个消费者后，防抖任务立即释放，到点也不发', async () => {
    const p = panel(15)
    display(p)
    requestRender(p, 'defer')
    expect(hasScheduledRender(p.id)).toBe(true)
    display()
    syncEngine([], null)
    await vi.advanceTimersByTimeAsync(1000)
    expect(requests).toHaveLength(0)
    expect(hasScheduledRender(p.id)).toBe(false)
  })

  it('共享变体保留到最后一个消费者离开，之后既不重排也不回填', async () => {
    const p = panel(15)
    const copy = panel(15, 'copy')
    display(p, copy)
    requestRender(p, 'immediate')
    display(copy)
    syncEngine([copy], copy.id)
    await tick()
    expect(requests).toHaveLength(1)
    expect(requests[0].signal?.aborted).toBe(false)
    display()
    syncEngine([], null)
    await tick()
    requests[0].complete(reply(1))
    await tick()
    expect(requests[0].signal?.aborted).toBe(true)
    expect(store().byKey).toEqual({})
    expect(store().latest).toEqual({})
  })

  it.each(['clear', 'invalidateInflight', 'markStale', 'reset'] as const)('%s 在到点前清掉排期和引用', async (action) => {
    const p = panel(11)
    display(p)
    requestRender(p, 'defer')
    expect(vi.getTimerCount()).toBeGreaterThan(0)
    if (action === 'markStale') store().markStale([p.fileId])
    else if (action === 'reset') store().reset(p.fileId)
    else store()[action]()
    expect(vi.getTimerCount()).toBe(0)
    expect(hasScheduledRender(p.id)).toBe(false)
    await vi.advanceTimersByTimeAsync(1000)
    expect(requests).toHaveLength(0)
  })

  it('取消环境代际的所有预览后不留忙态、构建角标或未兑现的占位', async () => {
    const p = panel(18)
    display(p)
    requestRender(p, 'immediate')
    store().noteBuilding(p.fileId, { cold: true, cost: 'expensive', phase: 'rendering' })
    store().invalidateInflight()
    await tick()
    expect(store().building).toEqual({})
    expect(store().get(renderKeyOf(p))).toMatchObject({ status: 'idle', wantPatches: null })
    expect(requests[0].signal?.aborted).toBe(true)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('同项目重新加载后，在途结果不能提交到新文档', async () => {
    const p = panel(18)
    const { loadSeq } = useDocumentStore.getState()
    try {
      display(p)
      requestRender(p, 'immediate')
      useDocumentStore.setState({ loadSeq: loadSeq + 1 })
      requests[0].complete(reply(1))
      await tick()
      expect(exactPanelRender(store(), p)).toBeNull()
      expect(store().get(renderKeyOf(p)).wantPatches).toBeNull()
    } finally {
      useDocumentStore.setState({ loadSeq })
    }
  })

  it('项目 A → B → A，清理 effect 还未运行，旧成功也不得落画布', async () => {
    const p = panel(12)
    const project = currentProjectId()
    try {
      display(p)
      requestRender(p, 'immediate')
      setCurrentProjectId('second')
      setCurrentProjectId(project)
      requests[0].complete(reply(1))
      await tick()
      expect(exactPanelRender(store(), p)).toBeNull()
      expect(store().latest).toEqual({})
    } finally {
      setCurrentProjectId(project)
    }
  })

  it('已提交新编辑、React 同步 effect 尚未执行时旧回包也不能成为退路', async () => {
    const p = panel(11)
    const latest = panel(13)
    display(p)
    requestRender(p, 'immediate')
    display(latest)
    requestRender(latest, 'immediate')
    requests[0].complete(reply(11))
    await tick()
    expect(panelRender(store(), latest)?.rev).not.toBe(11)
    expect(requests.map(r => r.value)).toEqual([11, 13])
    requests[1].complete(reply(13))
    await tick()
    expect(exactPanelRender(store(), latest)?.rev).toBe(13)
  })

  it('排队前台先于后台，同优先级按原顺序，所有仍在使用的副本都能完成', async () => {
    const ps = [11, 12, 13, 14].map(value => panel(value, String(value)))
    display(...ps)
    for (const p of ps) requestRender(p, 'immediate', p === ps[3] ? 'foreground' : 'neighbour')
    for (const value of [11, 14, 12, 13]) {
      const r = requests.at(-1)!
      expect(r.value).toBe(value)
      r.complete(reply(value))
      await tick()
    }
    expect(requests).toHaveLength(4)
    expect(ps.map(p => exactPanelRender(store(), p)?.rev)).toEqual([11, 12, 13, 14])
  })

  it('防抖发起者改值后，原变体由仍在使用它的副本接管', async () => {
    const p = panel(11)
    const other = panel(11, 'copy')
    const latest = panel(14)
    display(p, other)
    requestRender(p, 'defer')
    display(latest, other)
    requestRender(latest, 'immediate')
    syncEngine([latest, other], other.id)
    requests[0].complete(reply(14))
    await vi.advanceTimersByTimeAsync(1000)
    expect(requests.map(r => r.value)).toEqual([14, 11])
    requests[1].complete(reply(11))
    await tick()
    expect(exactPanelRender(store(), other)?.rev).toBe(11)
  })

  it('校验完整输入后只重写根标签，Matplotlib 的路径、换行和元数据保持原样', async () => {
    const p = panel(18)
    display(p)
    const preamble = '<?xml version="1.0" encoding="utf-8" standalone="no"?>\n' +
      '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN"\n  "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n'
    const open = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="40pt" height="20pt" viewBox="0 0 40 20">'
    const contents = '\n <defs><path id="s" d="M 1 2 \nL 3 4 \n" /></defs>\n' +
      '<use xlink:href="#s" />\n<text xml:space="preserve"> A  &amp; B </text></svg>\n'
    const parse = vi.spyOn(DOMParser.prototype, 'parseFromString')
    try {
      for (let i = 0; i < 2; i++) {
        const pending = store().render(p.fileId, p.overrides)
        requests[i].complete({ ...reply(i + 1), svg: preamble + open + contents })
        await pending
        const out = exactPanelRender(store(), p)?.svg
        expect(out?.slice(out.indexOf('>') + 1)).toEqual(contents)
        expect(out).toContain('preserveAspectRatio="none"')
        expect(out).not.toMatch(/ (width|height)=/)
        expect(out).toContain('viewBox="0 0 40 20"')
        expect(out).toContain('xmlns:xlink=')
      }
      expect(parse).toHaveBeenCalledTimes(1)
    } finally {
      parse.mockRestore()
    }
  })

  it.each([
    '<!DOCTYPE svg SYSTEM "test><svg >"><svg data-v="x &gt; y" width="100"><path d="M1 2"/></svg>',
    '<!-- <svg width="7"> --><svg width="100" data-v="x > y"><path d="M1 2"/></svg>',
    '<svg data-v=\'x > y\' width=\'100\'><g><path d="M1 2"/></g></svg>',
    '<svg data-v="x > y" width="100"><path d="M1 2"/></svg><!--end-->',
    '<svg data-v="x > y" width="100" />',
  ])('根标签边界不能由注释或属性中的尖括号决定 %s', async (svg) => {
    const p = panel(18)
    display(p)
    const request = store().render(p.fileId, p.overrides)
    requests[0].complete({ ...reply(1), svg })
    await request
    const raw = exactPanelRender(store(), p)?.svg
    const doc = new DOMParser().parseFromString(raw!, 'image/svg+xml')
    expect(doc.documentElement.nodeName).toBe('svg')
    expect(doc.documentElement.getAttribute('data-v')).toBe('x > y')
    expect(doc.documentElement.hasAttribute('width')).toBe(false)
    expect(doc.getElementsByTagName('path').length).toBe(svg.includes('<path') ? 1 : 0)
  })

  it('完全相同的 SVG 只解析一次，等长损坏仍被拒绝，新变体各自校验清单', async () => {
    const parse = vi.spyOn(DOMParser.prototype, 'parseFromString')
    const raw = '<svg width="20" height="40"><text>A</text></svg>'
    const versions = [raw, raw, raw.replace('>A<', '>B<'), raw.replace('</text>', '</texT>')]
    try {
      for (const [i, svg] of versions.entries()) {
        const p = panel(10 + i)
        display(p)
        const promise = store().render(p.fileId, p.overrides)
        requests[i].complete({ ...reply(i + 1), svg })
        await promise
        if (i < 3) {
          expect(exactPanelRender(store(), p)?.manifest).toMatchObject({ version: i + 1 })
          expect(exactPanelRender(store(), p)?.svg).toContain(i === 2 ? '>B<' : '>A<')
        } else {
          expect(exactPanelRender(store(), p)).toBeNull()
          expect(store().get(renderKeyOf(p)).code).toBe('render_preview_invalid')
          expect(panelRender(store(), p)?.svg).toContain('>B<')
        }
      }
      expect(parse).toHaveBeenCalledTimes(3)
    } finally {
      parse.mockRestore()
    }
  })

  it.each<[string, Partial<ReturnType<typeof reply>>]>([
    ['没有图形', { svg: undefined }],
    ['没有几何', { manifest: undefined }],
    ['几何尺寸无效', { manifest: { ...reply(1).manifest, size_mm: [80, 0] } }],
    ['丢失版本号', { rev: undefined }],
  ])('首帧不完整（%s）不能宣称就绪', async (_label, partial) => {
    const p = panel(17)
    display(p)
    const first = store().render(p.fileId, p.overrides)
    requests[0].complete({ ...reply(1), ...partial })
    await first
    expect(store().get(renderKeyOf(p))).toMatchObject({ status: 'error', code: 'render_preview_invalid' })
    expect(panelDisplayView(store(), p).kind).toBe('empty')
    expect(exactPanelRender(store(), p)).toBeNull()
  })

  it.each(['legacy', 'vector', 'hybrid'] as const)('定稿缺少 SVG（%s），不得把第 1 次画面配给第 2 次几何', async (mode) => {
    const p = panel(18)
    display(p)
    const first = store().render(p.fileId, p.overrides, 100)
    requests[0].complete(reply(1))
    await first
    const previous = exactPanelRender(store(), p)!
    expect(previous.svg).toContain('<text>1</text>')
    const second = store().render(p.fileId, p.overrides)
    const incomplete = {
      ...reply(2), svg: undefined,
      ...(mode === 'legacy' ? {} : { preview: { mode } }),
    }
    requests[1].complete(incomplete)
    await second
    expect(exactPanelRender(store(), p)).toBeNull()
    expect(panelDisplayView(store(), p)).toMatchObject({ kind: 'fallback', svg: previous.svg })
    expect(store().get(renderKeyOf(p))).toMatchObject({
      status: 'error', code: 'render_preview_invalid', stale: true,
      rev: 1, manifest: previous.manifest, svg: previous.svg,
    })
    expect(useDocumentStore.getState().doc.objects).toEqual([p])

    const retry = store().render(p.fileId, p.overrides)
    requests[2].complete(reply(3))
    await retry
    expect(panelDisplayView(store(), p)).toMatchObject({
      kind: 'exact', svg: expect.stringContaining('<text>3</text>'), manifest: { version: 3 },
    })
  })

  it('损坏的 SVG 不得和新几何配对，旧画面仍可见', async () => {
    const p = panel(18)
    display(p)
    const first = store().render(p.fileId, p.overrides)
    requests[0].complete(reply(1))
    await first
    const previous = panelRender(store(), p)!
    expect(previous.svg).toContain('<text>1</text>')
    const second = store().render(p.fileId, p.overrides)
    requests[1].complete({ ...reply(2), svg: '<svg><g></svg>' })
    await second
    expect(store().get(renderKeyOf(p)).status).toBe('error')
    expect(panelRender(store(), p)?.svg).toBe(previous.svg)
    expect(panelRender(store(), p)?.manifest).toBe(previous.manifest)
    expect(exactPanelRender(store(), p)).toBeNull()
  })

  it('撤销到被逐出的 SVG，补画失败后停止重排，仍允许显式重试', async () => {
    const p = panel(13)
    display(p)
    const first = store().render(p.fileId, p.overrides)
    requests[0].complete(reply(1))
    await first
    store().patch(renderKeyOf(p), { svg: null, svgBytes: 0, svgEvicted: true })
    syncEngine([p], p.id)
    await vi.advanceTimersByTimeAsync(500)
    expect(requests).toHaveLength(2)
    syncEngine([p], p.id)
    requests[1].fail(new Error('failed'))
    await tick()
    for (let i = 0; i < 5; i++) {
      syncEngine([p], p.id)
      await vi.advanceTimersByTimeAsync(500)
    }
    expect(requests).toHaveLength(2)
    expect(store().get(renderKeyOf(p)).status).toBe('error')
    requestRender(p, 'immediate')
    requests[2].complete(reply(3))
    await tick()
    expect(exactPanelRender(store(), p)?.rev).toBe(3)
  })
})

describe('同一面板 500 毫秒内连续改 20 次字号', () => {
  it.each(['defer', 'immediate'] as const)('%s 只保留在途和最终值，中间值不改变显示', async (policy) => {
    const initial = panel(10)
    display(initial)
    requestRender(initial, 'immediate')
    requests[0].complete(reply(10))
    await tick()
    const published: number[] = []
    let p = initial
    const unsubscribe = useRenderStore.subscribe((state) => {
      const rev = panelRender(state, p)?.rev
      if (rev != null && published.at(-1) !== rev) published.push(rev)
    })
    try {
      for (let i = 1; i <= 20; i++) {
        p = panel(10 + i)
        display(p)
        requestRender(p, policy)
        syncEngine([p], p.id)
        await vi.advanceTimersByTimeAsync(25)
      }
      await vi.advanceTimersByTimeAsync(500)
      if (policy === 'immediate') {
        expect(requests.slice(1).map((r) => r.value)).toEqual([11])
        requests[1].complete(reply(11))
        await tick()
      }
      expect(requests.slice(1).map((r) => r.value)).toEqual(policy === 'immediate' ? [11, 30] : [30])
      requests.at(-1)!.complete(reply(30))
      await tick()
      expect(published).toEqual([10, 30])
      const latest = exactPanelRender(store(), p)
      expect(latest).toMatchObject({ status: 'ready', rev: 30 })
      const direct = store().render(p.fileId, p.overrides)
      requests.at(-1)!.complete(reply(requests.at(-1)!.value))
      await direct
      expect(exactPanelRender(store(), p)).toMatchObject({ svg: latest!.svg, manifest: latest!.manifest })
      expect(useDocumentStore.getState().doc.objects).toEqual([p])
    } finally {
      unsubscribe()
    }
  })

  it('停止时撤掉排队的定稿，其他文件的前台渲染照常完成', async () => {
    const p = panel(11)
    const latest = panel(12)
    const other = panel(16, 'other', 'other.pdf')
    display(p, other)
    requestRender(p, 'immediate', 'neighbour')
    display(latest, other)
    requestRender(latest, 'immediate')
    requestRender(other, 'immediate')
    stopBuildOf(p.fileId)
    for (const r of requests) r.complete(reply(r.value))
    await vi.advanceTimersByTimeAsync(1000)
    expect(requests.map((r) => r.value)).toEqual([11, 16])
    expect(exactPanelRender(store(), other)?.rev).toBe(16)
    expect(store().stopped[p.fileId]).toBe(true)
  })
})
