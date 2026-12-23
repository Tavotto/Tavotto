/**
 * runtime 面板「还没有引擎图」时的预览（QA-WIN-21）：按**此刻的 overrides** 取图，而且只接受
 * **发起它的那一代**的回包——项目换了、或同一份文档被重新载入（`loadSeq` +1），上一代的图
 * 不许挂到这一代的面板上。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useRuntimePreview, type RuntimePreview } from './useRuntimePreview'
import { setCurrentProjectId } from '@/lib/session'
import { useDocumentStore } from '@/store/documentStore'
import type { PreviewOwner } from '@/lib/previewOwner'
import type { FigureSnapshot } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const fetchState = vi.fn()
const fetchArchive = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchRuntimePreviewForState: (id: string, patches: unknown[], signal?: AbortSignal, pj?: string | null) =>
    fetchState(id, patches, signal, pj),
  fetchFigureSnapshotPreview: (id: string, patches: unknown[], snapshot: FigureSnapshot, signal?: AbortSignal, pj?: string | null) =>
    fetchArchive(id, patches, snapshot, signal, pj),
}))

const ID = 'runtime:a.png'

let created = 0
let revoked: string[] = []
let container: HTMLDivElement
let root: Root
/** 最近一次渲染读到的 hook 结果 */
let last: RuntimePreview

function Probe({ snapshot, nonce, captured }: { snapshot?: FigureSnapshot; nonce?: number; captured?: PreviewOwner }) {
  last = useRuntimePreview(ID, [], true, nonce, snapshot, captured)
  return null
}

/** 取数是一个 microtask 链（fetch → blob → setState），冲干净再断言 */
const flush = () =>
  act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })

beforeEach(() => {
  fetchState.mockReset()
  fetchArchive.mockReset()
  fetchState.mockResolvedValue({ blob: new Blob(['png']), exact: true })
  created = 0
  revoked = []
  setCurrentProjectId('projA')
  globalThis.URL.createObjectURL = vi.fn(() => `blob:url-${++created}`)
  globalThis.URL.revokeObjectURL = vi.fn((u: string) => {
    revoked.push(u)
  })
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
})

describe('按状态取图', () => {
  it('同一面板停用后立刻释放旧 URL，重启时等待本轮图，连第一帧也不借用旧图', async () => {
    const frames: Array<string | null> = []
    const Mounted = ({ enabled }: { enabled: boolean }) => {
      last = useRuntimePreview(ID, [], enabled)
      return <div ref={el => { if (el) frames.push(last.url) }} />
    }
    const show = (enabled: boolean) => act(async () => { root.render(<Mounted enabled={enabled} />) })
    await show(true)
    expect(last.url).toBe('blob:url-1')
    fetchState.mockImplementationOnce(() => new Promise(() => {}))
    await show(false)
    const released = revoked.slice()
    expect(fetchState.mock.calls[0][2].aborted).toBe(true)
    frames.length = 0
    await show(true)
    expect(fetchState).toHaveBeenCalledTimes(2)
    expect(frames.length).toBeGreaterThan(0)
    expect(frames).not.toContain('blob:url-1')
    expect(last).toMatchObject({ url: null, loading: true, exact: null })
    expect(released).toEqual(['blob:url-1'])
  })

  it('同一面板 A → B → A 不复用首次 A，失败和迟到成功均不能复活它', async () => {
    const revision = (nonce: number) => act(async () => { root.render(<Probe nonce={nonce} />) })
    await revision(0)
    let finishB!: () => void
    fetchState.mockImplementationOnce(() => new Promise(resolve => { finishB = () => resolve({ blob: new Blob(), exact: true }) }))
    await revision(1)
    fetchState.mockRejectedValueOnce(new Error('offline'))
    await revision(0)
    await act(async () => { finishB() })
    expect(last).toMatchObject({ url: null, loading: false, failed: true, exact: null })
    expect(fetchState.mock.calls[1][2].aborted).toBe(true)
    expect(created).toBe(1)
    expect(revoked).toEqual(['blob:url-1'])
  })

  it.each([null, {}, { sourceId: ID }])('显式坏归档 %j 不得复用上一版普通缓存或重发普通预览', async broken => {
    await act(async () => { root.render(<Probe />) })
    expect(last.url).toBe('blob:url-1')
    await act(async () => { root.render(<Probe snapshot={broken as unknown as FigureSnapshot} />) })
    expect(last).toMatchObject({ url: null, failed: true, loading: false, exact: null })
    expect(fetchState).toHaveBeenCalledTimes(1)
    expect(fetchArchive).not.toHaveBeenCalled()
    expect(revoked).toEqual(['blob:url-1'])
  })

  it('已退出的预览即使面板 id 和版本没变也不发请求，不保留上一帧', async () => {
    let current = false
    const captured: PreviewOwner = { key: 'A', pj: 'projA', still: () => current, refresh: () => captured }
    const show = () => act(async () => { root.render(<Probe captured={captured} />) })
    await show()
    expect(fetchState).not.toHaveBeenCalled()
    expect(last).toMatchObject({ url: null, loading: false, failed: false })
    current = true
    await show()
    expect(last.url).toBe('blob:url-1')
    current = false
    await show()
    expect(last).toMatchObject({ url: null, loading: false, failed: false })
    expect(revoked).toEqual(['blob:url-1'])
  })

  it('没有这版的缓存图和仍在等响应是两种状态', async () => {
    let finish!: () => void
    fetchState.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(null) }))
    await act(async () => { root.render(<Probe />) })
    expect(last).toMatchObject({ loading: true, url: null })
    await act(async () => finish())
    expect(last).toMatchObject({ loading: false, url: null, failed: false })
  })

  it('取到之前是空的（不借用别的状态的图），取到之后挂上这一版', async () => {
    let finish!: (v: { blob: Blob; exact: boolean }) => void
    fetchState.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    await act(async () => {
      root.render(<Probe />)
    })
    expect(last.url).toBeNull()
    await act(async () => {
      finish({ blob: new Blob(['png']), exact: true })
    })
    expect(last.url).toBe('blob:url-1')
    expect(last.exact).toBe(true)
  })

  /**
   * 整份恢复 / 重新载入**同一个** `documentId`：项目与文件都没变，只有载入代次 +1。
   * 上一代的回包晚到，不许覆盖这一代的图，也不许先被做成 blob URL（那等于把旧图接过来再还回去）。
   */
  it('同一份文档重新载入后，上一代的晚到回包不落地', async () => {
    let finishOld!: (v: { blob: Blob; exact: boolean }) => void
    fetchState.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishOld = resolve
        }),
    )
    await act(async () => {
      root.render(<Probe />)
    })
    await act(async () => {
      useDocumentStore.setState({ loadSeq: useDocumentStore.getState().loadSeq + 1 })
    })
    await flush()
    const current = last.url
    expect(current).not.toBeNull()
    expect(fetchState).toHaveBeenCalledTimes(2)

    await act(async () => {
      finishOld({ blob: new Blob(['old']), exact: true })
    })
    expect(last.url).toBe(current)
    expect(created, '上一代的回包连 blob URL 都不该建').toBe(1)
    expect(revoked).not.toContain(current)
  })

  it('项目切换后，同一归档引用只接收新项目的预览', async () => {
    const snapshot: FigureSnapshot = {
      version: 1, sourceId: ID, patchHash: 'patch', receiptId: 'receipt', snapshotId: 'archive',
    }
    let finishOld!: (value: { svg: string }) => void
    fetchArchive
      .mockImplementationOnce(() => new Promise((resolve) => { finishOld = resolve }))
      .mockResolvedValueOnce({ svg: '<svg id="current"/>' })
    await act(async () => {
      root.render(<Probe snapshot={snapshot} />)
    })
    await act(async () => {
      setCurrentProjectId('projB')
    })
    await flush()
    const current = last.url
    expect(current).toBe('blob:url-1')
    expect(last.exact).toBe(true)
    expect(fetchArchive.mock.calls.map((c) => c[4])).toEqual(['projA', 'projB'])
    expect(fetchState).not.toHaveBeenCalled()

    await act(async () => {
      finishOld({ svg: '<svg id="stale"/>' })
    })
    expect(last.url).toBe(current)
    expect(created).toBe(1)
    expect(revoked).not.toContain(current)
  })

  /** 后端按「项目 + 相对路径」解析 runtime 图：请求必须带上发起时的项目 */
  it('请求带上发起时的项目 id', async () => {
    await act(async () => {
      root.render(<Probe />)
    })
    await flush()
    expect(fetchState.mock.calls.map((c) => c[3])).toEqual(['projA'])
  })
})
