import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { EngineError, armNoProjectRecovery, enginePreviewPng, enginePreviewPngSnapshot, fetchFigureSnapshotPreview, fetchPanelSourceFacts, fetchRuntimePreviewForState, setEngine500Handler, setNoProjectHandler } from './api'
import { setCurrentProjectId } from './session'
import type { FigureSnapshot } from '@/types/document'

const ref = (): FigureSnapshot => ({ version: 1, sourceId: 'History.pdf', patchHash: 'patch', receiptId: 'receipt', snapshotId: 'snapshot',
  executionOwner: { script: 'plot.py', run_config: 'config-A' } })
const patches = [{ gid: 'line', prop: 'linewidth', value: 9 }, { gid: 'line', prop: 'linewidth', value: 3 }]
const requests: { url: URL; init: RequestInit; body: Record<string, unknown> }[] = []
let response: () => Promise<Response>
const png = (reference: unknown = ref(), bytes = 'exact-archive') => new Response(bytes, { headers: {
  'Content-Type': 'image/png', 'X-Tavotto-Figure-Snapshot': JSON.stringify(reference),
} })
const svg = () => ({ preview_source: 'figure_snapshot', figure_snapshot: ref(), svg: '<svg xmlns="http://www.w3.org/2000/svg"/>', size_mm: [80, 60] })

beforeEach(() => {
  requests.length = 0; setCurrentProjectId('current-B'); response = async () => png()
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    requests.push({ url: new URL(url, 'http://localhost'), init, body: init.body ? JSON.parse(String(init.body)) : {} })
    return response()
  }))
})
afterEach(() => { setCurrentProjectId(null); vi.unstubAllGlobals() })

describe('归档PNG原端点的完整引用回执', () => {
  it.each(['owner-A', null])('显式pj=%s同行，原序patch和完整ref不降到当前项目', async pj => {
    const value = await enginePreviewPng('History.pdf', patches, 360, undefined, { figure_snapshot: ref() }, pj)
    expect(await value.text()).toBe('exact-archive')
    expect(requests).toHaveLength(1)
    expect(requests[0].url.pathname).toBe('/api/engine/preview_png')
    expect(requests[0].url.searchParams.get('pj')).toBe(pj)
    expect(new Headers(requests[0].init.headers).get('X-Tavotto-Project')).toBe(pj)
    expect(requests[0].body).toEqual({ id: 'History.pdf', patches, w: 360, figure_snapshot: ref() })
  })

  it('服务器JSON字段顺序改变仍认同一完整ref', async () => {
    response = async () => png({ executionOwner: { run_config: 'config-A', script: 'plot.py' },
      snapshotId: 'snapshot', receiptId: 'receipt', patchHash: 'patch', sourceId: 'History.pdf', version: 1 })
    expect(await (await enginePreviewPng('History.pdf', [], 200, undefined, { figure_snapshot: ref() })).text()).toBe('exact-archive')
  })

  it.each([
    ['snapshotId', { snapshotId: 'other-snapshot' }], ['receiptId', { receiptId: 'other-receipt' }],
    ['patchHash', { patchHash: 'other-patch' }], ['sourceId', { sourceId: 'other.pdf' }],
    ['owner', { executionOwner: { script: 'plot.py', run_config: null } }], ['unknown member', { unexpected: true }],
  ])('拒绝回显不同%s的图片，不消费同名当前图', async (_label, delta) => {
    response = async () => png({ ...ref(), ...delta })
    await expect(enginePreviewPng('History.pdf', patches, 200, undefined, { figure_snapshot: ref() }))
      .rejects.toMatchObject({ code: 'figure_snapshot_preview_invalid' })
    expect(requests).toHaveLength(1)
  })

  it.each(['missing-header', 'bad-json', 'wrong-content', 'empty'])('拒绝%s成功响应', async mode => {
    response = async () => mode === 'empty' ? png(ref(), '') : new Response('unproved', { headers: {
      'Content-Type': mode === 'wrong-content' ? 'text/html' : 'image/png',
      ...(mode === 'missing-header' ? {} : { 'X-Tavotto-Figure-Snapshot': mode === 'bad-json' ? '{' : JSON.stringify(ref()) }),
    } })
    await expect(enginePreviewPng('History.pdf', [], 200, undefined, { figure_snapshot: ref() })).rejects.toBeInstanceOf(EngineError)
  })

  it('在途调用者换ref不改变已发请求的回显核对目标', async () => {
    const selected = ref()
    let finish!: (value: Response) => void
    response = () => new Promise(resolve => { finish = resolve })
    const pending = enginePreviewPng('History.pdf', patches, 200, undefined, { figure_snapshot: selected }, 'A')
    selected.snapshotId = 'mutated-later'
    finish(png())
    expect(await (await pending).text()).toBe('exact-archive')
    expect(requests[0].body.figure_snapshot).toEqual(ref())
  })

  it.each([null, { ...ref(), sourceId: 'other.pdf' }])('显式坏ref %j不发普通worker请求', async value => {
    await expect(enginePreviewPng('History.pdf', [], 200, undefined, { figure_snapshot: value as never })).rejects.toBeInstanceOf(EngineError)
    expect(requests).toHaveLength(0)
  })

  it('归档PNG不给可编辑manifest，原paired PNG API不能把它收为权威', async () => {
    await expect(enginePreviewPngSnapshot('History.pdf', [], 200, undefined, { figure_snapshot: ref() })).rejects.toBeInstanceOf(EngineError)
    expect(requests).toHaveLength(0)
  })

  it('无ref原调用保持旧wire和旧响应要求，不强加归档header', async () => {
    response = async () => new Response('legacy-worker-png')
    expect(await (await enginePreviewPng('Current.pdf', patches, 200)).text()).toBe('legacy-worker-png')
    expect(requests[0].body).toEqual({ id: 'Current.pdf', patches, w: 200 })
    expect(requests[0].url.searchParams.get('pj')).toBe('current-B')
  })
})

describe('归档SVG显示响应不冒充编辑manifest', () => {
  it.each(['owner-A', null])('SVG同ref同pj=%s，并返回已核尺寸', async pj => {
    const value = svg(); response = async () => Response.json(value)
    expect(await fetchFigureSnapshotPreview('History.pdf', patches, ref(), undefined, pj)).toEqual(value)
    expect(requests[0].url.pathname).toBe('/api/figure-preview')
    expect(requests[0].url.searchParams.get('pj')).toBe(pj)
    expect(new Headers(requests[0].init.headers).get('X-Tavotto-Project')).toBe(pj)
    expect(requests[0].body).toEqual({ id: 'History.pdf', patches, figure_snapshot: ref() })
  })

  it.each([
    null, {}, { preview_source: 'current' }, { svg: '' }, { svg: '  ' }, { svg: null },
    { size_mm: [0, 60] }, { size_mm: [80, null] }, { size_mm: [80, 60, 70] }, { size_mm: ['80', 60] },
    { figure_snapshot: { ...ref(), receiptId: 'other' } }, { figure_snapshot: null },
  ])('拒绝缺乏真实配对/尺寸的SVG响应 %j', async delta => {
    response = async () => Response.json(delta === null ? null : Object.keys(delta).length ? { ...svg(), ...delta } : {})
    await expect(fetchFigureSnapshotPreview('History.pdf', [], ref())).rejects.toMatchObject({ code: 'figure_snapshot_preview_invalid' })
  })

  it.each(['png', 'svg'])('后端422在%s保持EngineError/code，不改成普通素材重试', async kind => {
    response = async () => Response.json({ code: 'figure_snapshot_unavailable', error: 'archive unavailable', params: { id: 'History.pdf' } }, { status: 422 })
    const result = kind === 'png' ? enginePreviewPng('History.pdf', [], 200, undefined, { figure_snapshot: ref() })
      : fetchFigureSnapshotPreview('History.pdf', [], ref())
    await expect(result).rejects.toMatchObject({ code: 'figure_snapshot_unavailable' })
    expect(requests).toHaveLength(1)
  })
})

describe('只读预览的等待、取消与重新取图', () => {
  beforeEach(() => { vi.useFakeTimers(); armNoProjectRecovery() })
  afterEach(() => { vi.useRealTimers(); setNoProjectHandler(null); setEngine500Handler(null) })

  it.each(['svg', 'png', 'runtime'] as const)('%s 开始读取响应体后悬挂，释放旧连接且只补读一次', async kind => {
    const input = structuredClone(patches)
    const saved = ref()
    response = async () => {
      const res = kind === 'svg' ? Response.json(svg()) : png()
      if (requests.length === 1) {
        res.json = () => new Promise(() => {})
        res.blob = () => new Promise(() => {})
      }
      return res
    }
    const read = kind === 'png' ? enginePreviewPng('History.pdf', input, 360, undefined, { figure_snapshot: saved })
      : kind === 'runtime' ? fetchRuntimePreviewForState('History.pdf', input)
        : fetchFigureSnapshotPreview('History.pdf', input, saved)
    let outcome = 'pending'
    void read.then(value => { outcome = value ? 'ok' : 'missing' }, () => { outcome = 'failed' })
    await vi.advanceTimersByTimeAsync(1)
    input[0].value = 99
    saved.snapshotId = 'other'
    await vi.advanceTimersByTimeAsync(30_500)
    expect(outcome).toBe('ok')
    expect(requests).toHaveLength(2)
    expect(requests[0].init.signal?.aborted).toBe(true)
    expect(requests[1].init.signal?.aborted).toBe(false)
    expect(requests[1].init.body).toBe(requests[0].init.body)
    expect(requests[1].url.href).toBe(requests[0].url.href)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('过期请求迟到的 409 不能关闭补读已成功的项目', async () => {
    const gone = vi.fn()
    setNoProjectHandler(gone)
    armNoProjectRecovery()
    let reply!: () => void
    response = () => requests.length === 1
      ? new Promise(resolve => { reply = () => resolve(Response.json({ code: 'no_project' }, { status: 409 })) })
      : Promise.resolve(Response.json(svg()))
    const done = vi.fn()
    void fetchFigureSnapshotPreview('History.pdf', patches, ref()).then(done, () => {})
    await vi.advanceTimersByTimeAsync(30_500)
    expect(done).toHaveBeenCalledExactlyOnceWith(svg())
    reply()
    await vi.advanceTimersByTimeAsync(1)
    expect(gone).not.toHaveBeenCalled()
    expect(requests).toHaveLength(2)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('调用方取消时立刻释放不理会 abort 的读取，不重试、不再发出已取消的请求', async () => {
    const controller = new AbortController()
    response = () => new Promise(() => {})
    const cancelled = vi.fn()
    void fetchFigureSnapshotPreview('History.pdf', patches, ref(), controller.signal).catch(cancelled)
    expect(requests).toHaveLength(1)
    controller.abort()
    await vi.advanceTimersByTimeAsync(0)
    expect(cancelled).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ name: 'AbortError' }))
    expect(requests[0].init.signal?.aborted).toBe(true)
    await expect(fetchRuntimePreviewForState('History.pdf', patches, controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
    expect(requests).toHaveLength(1)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('项目已重新认领时，旧连接的错误不触发重发', async () => {
    let rejectLate!: (e: Error) => void
    response = () => new Promise((_, reject) => { rejectLate = reject })
    const result = fetchFigureSnapshotPreview('History.pdf', patches, ref())
    armNoProjectRecovery()
    rejectLate(new TypeError('network'))
    await expect(result).rejects.toThrow('network')
    expect(requests).toHaveLength(1)
  })

  it.each(['switch', 'gone'] as const)('项目已失效（%s）时即使连接中断也不能再次取图', async reason => {
    let drop!: () => void
    response = () => new Promise((_, reject) => { drop = () => reject(new TypeError('offline')) })
    const result = fetchFigureSnapshotPreview('History.pdf', patches, ref())
    response = async () => Response.json({ code: 'no_project' }, { status: 409 })
    if (reason === 'switch') {
      setCurrentProjectId('C')
      setCurrentProjectId('current-B')
    } else {
      const gone = vi.fn()
      setNoProjectHandler(gone)
      await expect(fetchFigureSnapshotPreview('History.pdf', patches, ref())).rejects.toMatchObject({ code: 'no_project' })
      expect(gone).toHaveBeenCalledTimes(1)
    }
    drop()
    await expect(result).rejects.toThrow('offline')
    expect(requests).toHaveLength(reason === 'switch' ? 1 : 2)
    await vi.advanceTimersByTimeAsync(0) // sessionStorage 在下一轮通知项目切换。
    expect(vi.getTimerCount()).toBe(0)
  })

  it('项目 A → B → A 后，首轮读取迟到的 409 不能关闭新一代 A', async () => {
    const gone = vi.fn()
    setNoProjectHandler(gone)
    response = async () => Response.json({ code: 'no_project' }, { status: 409 })
    const result = fetchFigureSnapshotPreview('History.pdf', patches, ref())
    setCurrentProjectId('C')
    setCurrentProjectId('current-B')
    await expect(result).rejects.toMatchObject({ code: 'no_project' })
    expect(gone).not.toHaveBeenCalled()
    await expect(fetchFigureSnapshotPreview('History.pdf', patches, ref())).rejects.toMatchObject({ code: 'no_project' })
    expect(gone).toHaveBeenCalledTimes(1)
  })

  it('图源补读成功后，迟到的 500 不能弹出错误卡，当代 500 正常报告一次', async () => {
    const report = vi.fn()
    setEngine500Handler(report)
    const failed = () => Response.json({ code: 'internal_error' }, { status: 500 })
    let reply!: () => void
    response = () => requests.length === 1
      ? new Promise(resolve => { reply = () => resolve(failed()) })
      : Promise.resolve(Response.json({ id: 'History.pdf' }))
    const result = fetchPanelSourceFacts('History.pdf')
    await vi.advanceTimersByTimeAsync(30_500)
    await expect(result).resolves.toMatchObject({ id: 'History.pdf' })
    reply()
    await vi.advanceTimersByTimeAsync(1)
    expect(report).not.toHaveBeenCalled()
    response = async () => failed()
    await expect(fetchPanelSourceFacts('History.pdf')).rejects.toMatchObject({ status: 500 })
    expect(report).toHaveBeenCalledTimes(1)
    expect(requests).toHaveLength(3)
  })

  it.each(['svg', 'png', 'facts'] as const)('%s 收到明确 HTTP 失败，即使错误体一直等不到也不重发', async kind => {
    response = async () => {
      const res = new Response('', { status: 422 })
      res.json = () => new Promise(() => {})
      return res
    }
    const read = kind === 'facts' ? fetchPanelSourceFacts('History.pdf')
      : kind === 'png' ? enginePreviewPng('History.pdf', patches, 360, undefined, { figure_snapshot: ref() })
        : fetchFigureSnapshotPreview('History.pdf', patches, ref())
    const failed = vi.fn()
    void read.catch(failed)
    await vi.advanceTimersByTimeAsync(61_000)
    expect(requests).toHaveLength(1)
    expect(failed).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ message: 'preview_read_timeout' }))
    expect(vi.getTimerCount()).toBe(0)
  })

  it('归档正文读取中断可以补读，已读到但不合法的正文不能补读', async () => {
    response = async () => {
      const res = Response.json(svg())
      if (requests.length === 1) res.json = async () => { throw new TypeError('stream reset') }
      return res
    }
    await expect(fetchFigureSnapshotPreview('History.pdf', patches, ref())).resolves.toEqual(svg())
    expect(requests).toHaveLength(2)
    response = async () => new Response('{')
    await expect(fetchFigureSnapshotPreview('History.pdf', patches, ref())).rejects.toMatchObject({ code: 'figure_snapshot_preview_invalid' })
    expect(requests).toHaveLength(3)
  })

  it('普通 PNG 和带 manifest 的请求可能执行用户脚本，即使连接断开也只发一次', async () => {
    response = async () => { throw new TypeError('network') }
    await expect(enginePreviewPng('History.pdf', patches, 360)).rejects.toThrow('network')
    await expect(enginePreviewPngSnapshot('History.pdf', patches, 360)).rejects.toThrow('network')
    expect(requests.map(x => x.body.with_manifest)).toEqual([undefined, true])
    expect(vi.getTimerCount()).toBe(0)
  })

  it('只读图连接中断后发起一次补读，HTTP 错误不补读', async () => {
    response = async () => { throw new TypeError('network') }
    await expect(fetchRuntimePreviewForState('History.pdf', patches)).rejects.toThrow('network')
    expect(requests).toHaveLength(2)
    response = async () => new Response('', { status: 503 })
    await expect(fetchRuntimePreviewForState('History.pdf', patches)).rejects.toThrow('503')
    expect(requests).toHaveLength(3)
    expect(vi.getTimerCount()).toBe(0)
  })
})

describe('409 no_project 的全局恢复只认当前项目', () => {
  it('别的项目迟到的 409 不甩当前项目；当前项目的才恢复', async () => {
    const handler = vi.fn()
    setNoProjectHandler(handler)
    armNoProjectRecovery()
    response = async () => Response.json({ code: 'no_project', error: 'gone' }, { status: 409 })
    // 归档预览 / 离开时的缩略图按归属项目 A 发，当前是 B：A 关掉了也不许动 B
    await expect(fetchFigureSnapshotPreview('History.pdf', [], ref(), undefined, 'owner-A'))
      .rejects.toMatchObject({ code: 'no_project' })
    await expect(enginePreviewPng('History.pdf', [], 200, undefined, { figure_snapshot: ref() }, 'owner-A'))
      .rejects.toMatchObject({ code: 'no_project' })
    expect(handler).not.toHaveBeenCalled()
    // 当前项目自己的 409 照旧恢复
    await expect(fetchFigureSnapshotPreview('History.pdf', [], ref(), undefined, 'current-B'))
      .rejects.toMatchObject({ code: 'no_project' })
    expect(handler).toHaveBeenCalledTimes(1)
    setNoProjectHandler(null)
  })
})
