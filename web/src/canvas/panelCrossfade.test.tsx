/**
 * 面板位图双缓冲（BufferedImage）。
 *
 * 这里守的是一条很容易被「简化」掉的实现约束：**保留的那一层必须是原来
 * 那个 `<img>` 节点，不能现建一个指向旧 URL 的新节点**。
 * 引擎位图是 blob: URL，`useEnginePngBlob` 在新 URL 到手的同一刻就把旧的
 * `revokeObjectURL` 了——现建的 `<img>` 指过去只会加载失败、露出一块空白，
 * 比不做淡入淡出还糟；而已经解码过的那个节点即使 URL 失效照样画得出来。
 *
 * jsdom 不加载图片、也不跑动画，所以这里断言的是**结构与节点身份**：
 * 谁带真实 alt、谁是 aria-hidden 的隐藏层、以及换图前后节点是不是同一个。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { PanelView } from './PanelView'
import { DURATION } from '@/lib/motion'
import { useDocumentStore } from '@/store/documentStore'
import { useMountedPngStore } from '@/store/mountedPngStore'
import { exactPanelManifest, renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useUiStore } from '@/store/uiStore'
import type { Manifest } from '@/lib/api'
import type { PanelObject } from '@/types/document'

const archive = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchFigureSnapshotPreview: archive,
  enginePreviewPngSnapshot: async () => ({ url: URL.createObjectURL(new Blob(['png'])), manifest }),
}))

const manifest = { stem: 'Fig1', size_mm: [100, 80], elements: [] } as unknown as Manifest

const panel = (): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    x: 0,
    y: 0,
    w: 100,
    h: 80,
    name: '面板一',
    fileId: 'Fig1.pdf',
    fileKind: 'pdf',
    nativeW: 100,
    nativeH: 80,
    script: 'fig.py',
    overrides: [{ gid: 'title', prop: 'text', value: 'A' }],
  }) as unknown as PanelObject

let container: HTMLDivElement
let root: Root
let urls = 0

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  archive.mockReset().mockImplementation(() => new Promise(() => {}))
  urls = 0
  URL.createObjectURL = vi.fn(() => `blob:mock/${++urls}`)
  URL.revokeObjectURL = vi.fn()
  useRenderStore.getState().clear()
  useUiStore.setState({ elementPanelId: null })
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => root.unmount())
  vi.unstubAllGlobals()
  container.remove()
  vi.useRealTimers()
})

function seed(p: PanelObject, rev: number) {
  useRenderStore.getState().patch(renderKeyOf(p), {
    fileId: p.fileId,
    manifest,
    rev,
    status: 'ready',
    lastPatches: JSON.stringify(p.overrides),
  })
}

const imgs = () => [...container.querySelectorAll('img')]
const live = () => container.querySelector('img:not([aria-hidden])') as HTMLImageElement
const hidden = () => container.querySelector('img[aria-hidden]') as HTMLImageElement | null
const load = async (src: string) => {
  const img = imgs().find((el) => el.getAttribute('src') === src)!
  await act(async () => img.dispatchEvent(new Event('load')))
}

describe('BufferedImage', () => {
  const saved = (p: PanelObject): PanelObject => ({
    ...p,
    figureSnapshot: { version: 1, sourceId: p.fileId, patchHash: 'sha256:p', receiptId: 'sha256:r', snapshotId: 's1' },
  })
  it('从归档预览进入编辑，无需重新取图；第一份可编辑结果到来才放开几何', async () => {
    const p = saved(panel())
    archive.mockResolvedValueOnce({ svg: '<svg/>' })
    await act(async () => root.render(<PanelView obj={p} />))
    await load('blob:mock/1')
    const frame = live()
    await act(async () => { useUiStore.setState({ elementPanelId: p.id }) })
    expect(live()).toBe(frame)
    expect(live().getAttribute('src')).toBe('blob:mock/1')
    expect(imgs()).toHaveLength(1)
    expect(archive).toHaveBeenCalledOnce()
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()
    await act(async () => seed(p, 1))
    expect(exactPanelManifest(useRenderStore.getState(), p)).toBeNull()
    expect(container.querySelector('[data-authority="ready"]')).toBeNull()
    await act(async () => {
      useRenderStore.getState().patch(renderKeyOf(p), { svg: '<svg id="editable"/>' })
    })
    expect(container.querySelector('[data-element-svg] #editable')).toBeTruthy()
    expect(imgs()).toHaveLength(0)
    expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:mock/1')
    expect(exactPanelManifest(useRenderStore.getState(), p)).toBe(manifest)
  })

  it('重开已有快照的图时，另一个副本先完成也不能占据画布', async () => {
    const p = saved(panel())
    const sibling = { ...panel(), id: 'p2', overrides: [{ gid: 'title', prop: 'text', value: 'B' }] }
    seed(sibling, 1)
    useRenderStore.getState().patch(renderKeyOf(sibling), { svg: '<svg id="sibling"/>' })
    useRenderStore.setState({ latest: { [p.fileId]: renderKeyOf(sibling) } })
    useUiStore.setState({ elementPanelId: p.id })
    archive.mockResolvedValueOnce({ svg: '<svg/>' })
    await act(async () => root.render(<PanelView obj={p} />))
    expect(container.querySelector('#sibling')).toBeNull()
    expect(live().getAttribute('src')).toBe('blob:mock/1')
    expect(archive.mock.calls[0].slice(0, 3)).toEqual([p.fileId, p.overrides, p.figureSnapshot])
    expect(exactPanelManifest(useRenderStore.getState(), p)).toBeNull()
  })

  it('连续编辑时只续接本面板刚挂过的 SVG，几何要等新图，重新打开不能续接', async () => {
    const p = saved(panel())
    seed(p, 3)
    const key = renderKeyOf(p)
    useRenderStore.getState().patch(key, { svg: '<svg id="shown"/>' })
    useRenderStore.setState({ latest: { [p.fileId]: key } })
    useUiStore.setState({ elementPanelId: p.id })
    await act(async () => root.render(<PanelView obj={p} />))
    const node = container.querySelector('[data-element-svg] #shown')
    expect(node).toBeTruthy()
    let changed = p
    for (const value of ['B', 'C']) {
      changed = saved({ ...p, overrides: [{ gid: 'title', prop: 'text', value }] })
      await act(async () => root.render(<PanelView obj={changed} />))
      expect(container.querySelector('#shown')).toBe(node)
      expect(exactPanelManifest(useRenderStore.getState(), changed)).toBeNull()
      expect(archive).not.toHaveBeenCalled()
    }
    await act(async () => {
      seed(changed, 4)
      useRenderStore.getState().patch(renderKeyOf(changed), { svg: '<svg id="latest"/>' })
    })
    expect(container.querySelector('#shown')).toBeNull()
    expect(container.querySelector('[data-element-svg] #latest')).toBeTruthy()
    expect(exactPanelManifest(useRenderStore.getState(), changed)).toBe(manifest)

    const next = saved({ ...p, overrides: [] })
    await act(async () => useRenderStore.setState({ latest: { [p.fileId]: renderKeyOf(changed) } }))
    await act(async () => root.render(<PanelView obj={next} />))
    expect(container.querySelector('#latest')).toBeTruthy()
    const seq = useDocumentStore.getState().loadSeq
    try {
      await act(async () => {
        useDocumentStore.setState({ loadSeq: seq + 1 })
        root.render(<PanelView obj={structuredClone(next)} />)
      })
      expect(container.querySelector('#latest')).toBeNull()
      expect(archive).toHaveBeenCalledOnce()
    } finally {
      await act(async () => useDocumentStore.setState({ loadSeq: seq }))
    }
  })

  it.each(['同键换图', '同图换键'])('%s 时不能在编辑中假冒曾经上屏的图', async (mode) => {
    const p = saved(panel())
    seed(p, 5)
    const key = renderKeyOf(p)
    useRenderStore.getState().patch(key, { svg: '<svg id="shown"/>' })
    useRenderStore.setState({ latest: { [p.fileId]: key } })
    useUiStore.setState({ elementPanelId: p.id })
    await act(async () => root.render(<PanelView obj={p} />))
    const next = saved({ ...p, overrides: [] })
    await act(async () => root.render(<PanelView obj={next} />))
    expect(container.querySelector('#shown')).toBeTruthy()
    await act(async () => {
      if (mode === '同键换图') {
        useRenderStore.getState().patch(key, { rev: 6, svg: '<svg id="other"/>' })
      } else {
        const other = saved({ ...p, overrides: [{ gid: 'title', prop: 'text', value: 'B' }] })
        const otherKey = renderKeyOf(other)
        expect(otherKey).not.toBe(key)
        seed(other, 6)
        useRenderStore.getState().patch(otherKey, { svg: '<svg id="shown"/>' })
        useRenderStore.setState({ latest: { [p.fileId]: otherKey } })
      }
    })
    expect(container.querySelector('[data-element-svg]')).toBeNull()
    expect(archive).toHaveBeenCalledOnce()
    expect(exactPanelManifest(useRenderStore.getState(), next)).toBeNull()
  })

  it('归档仍在路上时给出准备状态，编辑结果先到后迟到的归档不能取代它', async () => {
    const p = saved(panel())
    let deliver!: () => void
    archive.mockImplementationOnce(() => new Promise(resolve => {
      deliver = () => resolve({ svg: '<svg id="late"/>' })
    }))
    useUiStore.setState({ elementPanelId: p.id })
    await act(async () => root.render(<PanelView obj={p} />))
    expect(container.querySelector('[data-runtime-placeholder]')).toBeNull()
    expect(container.textContent).toContain('正在准备图')
    expect(imgs()).toHaveLength(0)
    await act(async () => {
      seed(p, 1)
      useRenderStore.getState().patch(renderKeyOf(p), { svg: '<svg id="editable"/>' })
    })
    expect(archive.mock.calls[0][3].aborted).toBe(true)
    await act(async () => deliver())
    expect(URL.createObjectURL).not.toHaveBeenCalled()
    expect(container.querySelector('[data-element-svg] #editable')).toBeTruthy()
    expect(exactPanelManifest(useRenderStore.getState(), p)).toBe(manifest)
    expect(imgs()).toHaveLength(0)
  })

  it('归档拒绝时不拿同名磁盘原图补位，后到的编辑帧仍能接手', async () => {
    vi.useFakeTimers()
    const p = saved(panel())
    useUiStore.setState({ elementPanelId: p.id })
    archive.mockRejectedValueOnce(new Error('gone'))
    await act(async () => root.render(<PanelView obj={p} />))
    expect(archive).toHaveBeenCalledOnce()
    expect(imgs()).toHaveLength(0)
    expect(container.textContent).toContain('近似预览')
    expect(container.textContent).toContain('暂无预览')
    expect(container.querySelector('[data-runtime-placeholder]')).toBeNull()
    await act(async () => {
      seed(p, 1)
      useRenderStore.getState().patch(renderKeyOf(p), { svg: '<svg id="editable"/>' })
    })
    expect(container.querySelector('[data-element-svg] #editable')).toBeTruthy()
    act(() => { vi.advanceTimersByTime(DURATION.exit + 1) })
    expect(container.textContent).not.toContain('近似预览')
  })

  async function beforeReceipt() {
    const p = panel()
    seed(p, 1)
    await act(async () => root.render(<PanelView obj={p} />))
    await load('blob:mock/1')
    expect(live().getAttribute('src')).toBe('blob:mock/1')
    expect(useMountedPngStore.getState().byPanel[p.id]?.manifest).toBe(manifest)
    return p
  }

  it('保存回执到了，快照请求和解码期间保留原节点，旧像素不能授权几何操作', async () => {
    const p = await beforeReceipt()
    let deliver!: () => void
    archive.mockImplementationOnce(() => new Promise(resolve => {
      deliver = () => resolve({ svg: '<svg/>' })
    }))
    const previous = live()
    const next = saved(p)
    await act(async () => root.render(<PanelView obj={next} />))
    expect(archive).toHaveBeenCalledOnce()
    expect(live()).toBe(previous)
    expect(exactPanelManifest(useRenderStore.getState(), next)).toBeNull()
    await act(async () => deliver())
    expect(live()).toBe(previous)
    expect(hidden()?.getAttribute('src')).toBe('blob:mock/2')
    expect(exactPanelManifest(useRenderStore.getState(), next)).toBeNull()
    await load('blob:mock/2')
    expect(live()).not.toBe(previous)
    expect(live().getAttribute('src')).toBe('blob:mock/2')
    expect(exactPanelManifest(useRenderStore.getState(), next)).toBe(manifest)
  })

  it('存档请求取消后，同一 PNG 字节不触发第二次 load，仍应恢复已上屏的几何', async () => {
    const p = await beforeReceipt()
    const original = live()
    await act(async () => root.render(<PanelView obj={saved(p)} />))
    expect(exactPanelManifest(useRenderStore.getState(), p)).toBeNull()
    // HTTP 引擎用 data URL，同一组编辑回到同一份字节时 src 不变。
    vi.mocked(URL.createObjectURL).mockReturnValueOnce('blob:mock/1')
    await act(async () => root.render(<PanelView obj={p} />))
    expect(archive.mock.calls[0][3].aborted).toBe(true)
    expect(live()).toBe(original)
    expect(exactPanelManifest(useRenderStore.getState(), p)).toBe(manifest)
  })

  it('旧快照迟到时，撤销后的保存请求都不能续接上一张位图', async () => {
    const p = await beforeReceipt()
    let deliver!: () => void
    archive.mockImplementationOnce(() => new Promise(resolve => {
      deliver = () => resolve({ svg: '<svg/>' })
    }))
    const previous = live()
    await act(async () => root.render(<PanelView obj={saved(p)} />))
    expect(live()).toBe(previous)
    const changed = saved({ ...p, overrides: [] })
    await act(async () => root.render(<PanelView obj={changed} />))
    expect(archive.mock.calls[0][3].aborted).toBe(true)
    expect(imgs()).toHaveLength(0)
    await act(async () => deliver())
    expect(imgs()).toHaveLength(0)
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1)
  })

  it('切换文档后，同 id 同编辑不能复用上次打开时的像素，旧 URL 及时回收', async () => {
    const p = await beforeReceipt()
    const seq = useDocumentStore.getState().loadSeq
    try {
      await act(async () => {
        useDocumentStore.setState({ loadSeq: seq + 1 })
        root.render(<PanelView obj={saved(p)} />)
      })
      expect(imgs()).toHaveLength(0)
      expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:mock/1')
    } finally {
      await act(async () => useDocumentStore.setState({ loadSeq: seq }))
    }
  })

  it('同一文档同源文件的另一面板在读快照时不能借用上一面板的像素', async () => {
    const p = await beforeReceipt()
    await act(async () => root.render(<PanelView obj={saved({ ...p, id: 'p2' })} />))
    expect(imgs()).toHaveLength(0)
  })

  it('服务器拒绝快照后不能一直用旧图冒充存档', async () => {
    const p = await beforeReceipt()
    archive.mockRejectedValueOnce(new Error('gone'))
    await act(async () => root.render(<PanelView obj={saved(p)} />))
    expect(archive).toHaveBeenCalledOnce()
    expect(imgs()).toHaveLength(0)
    expect(container.textContent).toContain('近似预览')
  })

  it('新位图未加载时，旧位图持续可见，不能在淡出计时结束后露空白', async () => {
    vi.useFakeTimers()
    const p = panel()
    seed(p, 1)
    await act(async () => root.render(<PanelView obj={p} />))
    await load('blob:mock/1')
    const old = live()
    seed(p, 2)
    await act(async () => root.render(<PanelView obj={p} />))
    await act(async () => vi.advanceTimersByTime(1000))
    expect(old.style.opacity).not.toBe('0')
    expect(old.className).not.toContain('animate-crossfade-out')
    await load('blob:mock/2')
    expect(live().getAttribute('src')).toBe('blob:mock/2')
  })

  it('解码未完成时保留旧图，迟到的旧解码不会覆盖最新图', async () => {
    const decodes: (() => void)[] = []
    Object.defineProperty(HTMLImageElement.prototype, 'decode', {
      configurable: true,
      value: () => new Promise<void>((resolve) => decodes.push(resolve)),
    })
    try {
      const p = panel()
      seed(p, 1)
      await act(async () => root.render(<PanelView obj={p} />))
      await load('blob:mock/1')
      await act(async () => decodes.shift()!())
      const old = live()
      seed(p, 2)
      await act(async () => root.render(<PanelView obj={p} />))
      await load('blob:mock/2')
      seed(p, 3)
      await act(async () => root.render(<PanelView obj={p} />))
      await load('blob:mock/3')
      await act(async () => decodes.shift()!())
      expect(live()).toBe(old)
      expect(old.style.opacity).not.toBe('0')
      await act(async () => decodes.shift()!())
      expect(live().getAttribute('src')).toBe('blob:mock/3')
    } finally {
      delete (HTMLImageElement.prototype as { decode?: unknown }).decode
    }
  })

  it('新图加载失败时保留旧图', async () => {
    vi.useFakeTimers()
    const p = panel()
    seed(p, 1)
    await act(async () => root.render(<PanelView obj={p} />))
    await load('blob:mock/1')
    await act(async () => vi.advanceTimersByTime(1000))
    expect(container.textContent).not.toContain('近似预览')
    const old = live()
    seed(p, 2)
    await act(async () => root.render(<PanelView obj={p} />))
    const pending = imgs().find((el) => el.getAttribute('src') === 'blob:mock/2')!
    await act(async () => pending.dispatchEvent(new Event('error')))
    expect(live()).toBe(old)
    expect(old.style.opacity).not.toBe('0')
    expect(container.textContent).toContain('近似预览')
    expect(container.querySelector('[data-badge-hint]')).toBeNull()
    seed(p, 3)
    await act(async () => root.render(<PanelView obj={p} />))
    await load('blob:mock/3')
    await act(async () => vi.advanceTimersByTime(1000))
    expect(live().getAttribute('src')).toBe('blob:mock/3')
    expect(container.textContent).not.toContain('近似预览')
  })

  it('新图加载后解码失败时仍保留旧图', async () => {
    vi.useFakeTimers()
    const p = panel()
    seed(p, 1)
    await act(async () => root.render(<PanelView obj={p} />))
    await load('blob:mock/1')
    await act(async () => vi.advanceTimersByTime(1000))
    expect(container.textContent).not.toContain('近似预览')
    const old = live()
    Object.defineProperty(HTMLImageElement.prototype, 'decode', {
      configurable: true,
      value: () => Promise.reject(new Error('decode failed')),
    })
    try {
      seed(p, 2)
      await act(async () => root.render(<PanelView obj={p} />))
      await load('blob:mock/2')
      expect(live()).toBe(old)
      expect(old.style.opacity).not.toBe('0')
      expect(container.textContent).toContain('近似预览')
    } finally {
      delete (HTMLImageElement.prototype as { decode?: unknown }).decode
    }
  })
  it('换图时保留旧节点并隐藏，真实 alt 始终只有一张图带着', async () => {
    const p = panel()
    seed(p, 1)
    await act(async () => {
      root.render(<PanelView obj={p} />)
    })
    await load('blob:mock/1')

    // 初始是磁盘图，引擎位图到位后换成 blob —— 旧的那张保留为隐藏层
    expect(live().getAttribute('src')).toBe('blob:mock/1')
    expect(live().getAttribute('alt')).toBe('面板一')

    const decor = hidden()
    expect(decor, '换图后应当保留旧图节点').not.toBeNull()
    expect(decor!.getAttribute('src')).not.toBe('blob:mock/1')
    // 装饰层不进无障碍树、不吃事件
    expect(decor!.getAttribute('alt')).toBe('')
    expect(decor!.className).toContain('pointer-events-none')
    expect(imgs().filter((el) => el.getAttribute('alt') === '面板一')).toHaveLength(1)
  })

  it('再换一次：保留**原来那个节点**，并在切换几何时立即隐藏', async () => {
    const p = panel()
    seed(p, 1)
    await act(async () => {
      root.render(<PanelView obj={p} />)
    })
    await load('blob:mock/1')
    const first = live()
    expect(first.getAttribute('src')).toBe('blob:mock/1')

    // 新一版渲染 → 新 blob；旧 objectURL 在同一刻被 revoke
    seed(p, 2)
    await act(async () => {
      root.render(<PanelView obj={p} />)
    })
    await load('blob:mock/2')

    expect(live().getAttribute('src')).toBe('blob:mock/2')
    // 关键：刚才那个已经解码过的节点没有被卸载重建，也不遮挡新几何
    expect(hidden()).toBe(first)
    expect(first.style.opacity, '几何切到新图时旧图不能继续盖在上面').toBe('0')
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:mock/1')
  })

  it('reduced-motion：等新图就绪，但不做淡出动画', async () => {
    vi.stubGlobal('matchMedia', (q: string) => ({
      matches: q.includes('prefers-reduced-motion'),
      media: q,
      addEventListener() {},
      removeEventListener() {},
    }))
    const p = panel()
    seed(p, 1)
    await act(async () => {
      root.render(<PanelView obj={p} />)
    })
    const old = live()
    expect(old.getAttribute('src')).not.toBe('blob:mock/1')
    expect(old.style.opacity).not.toBe('0')
    await load('blob:mock/1')
    expect(live().getAttribute('src')).toBe('blob:mock/1')
    expect(hidden()?.className ?? '').not.toContain('animate-crossfade-out')
  })
})
