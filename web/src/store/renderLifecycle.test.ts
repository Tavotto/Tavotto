/** 真实调度与 store，只有传输被屏障替换。故意不响应 abort，覆盖晚回包与彻底失联。 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { syncEngine } from '@/hooks/useEngineSync'
import type { EngineRenderOptions } from '@/lib/api'
import type { PanelObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { hasScheduledRender, requestRender, stopBuildOf } from './renderScheduler'
import { exactPanelRender, panelRender, renderKeyOf, useRenderStore } from './renderStore'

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
  complete: (result: ReturnType<typeof reply>) => void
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
