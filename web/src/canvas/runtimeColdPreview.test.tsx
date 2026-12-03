/**
 * runtime 面板冷画布的 cache 预览按**此刻的 overrides** 取（QA-WIN-21）。
 *
 * 缺陷：图例外侧右 → 外侧左 → 撤销回右 → 另存 → 重启，冷画布与导出预览显示「左」。
 * 根因：撤销回一个前端自己已画过的变体时 `useEngineSync` 见 `lastPatches === want` 就不发渲染请求，
 * 后端 runtime cache 的 `preview.svg`（「最近一次渲染」）停在撤销前的左；重开文档（runtime 面板
 * lazy rehydrate，不自动执行脚本）画布挂的就是它。
 *
 * 主语：冷画布挂上的预览，问后端时带的是**这个面板此刻的 overrides**（谁的、哪个时刻），且后端说
 * 「不是这个状态的图」时画布出「近似预览」角标，而不是安静地挂着。
 * 反证：把 PanelView 里 fileSrc 的 runtime 分支改回 `panelSrc(…)`（GET 最近一次）→ 第一条红；
 * 把 `approxPreview` 里 `runtimePreview.exact !== true` 那一项拿掉 → 第二条红。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const previewForState = vi.fn()
const snapshotPreview = vi.fn()

vi.mock('@/lib/api', async (orig) => {
  const real = await orig<typeof import('@/lib/api')>()
  return {
    ...real,
    fetchRuntimeStatus: vi.fn(),
    fetchRuntimeAssets: vi.fn(),
    fetchRuntimePreviewForState: (id: string, patches: unknown[]) => previewForState(id, patches),
    fetchFigureSnapshotPreview: (id: string, patches: unknown[]) => snapshotPreview(id, patches),
  }
})

import { PanelView } from '@/canvas/PanelView'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import type { PanelObject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const FILE_ID = 'runtime:two.py#two'
const LEGEND = 'axes_0.legend'
const RIGHT = [
  { gid: LEGEND, prop: 'loc', value: 'center left' },
  { gid: LEGEND, prop: 'loc_anchor', value: [1.02, 0.5] },
]
const LEFT = [
  { gid: LEGEND, prop: 'loc', value: 'center right' },
  { gid: LEGEND, prop: 'loc_anchor', value: [-0.02, 0.5] },
]

const panel = (overrides: unknown[]): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    fileId: FILE_ID,
    fileKind: 'runtime',
    x: 0,
    y: 0,
    w: 80,
    h: 60,
    nativeW: 80,
    nativeH: 60,
    overrides,
    name: 'two',
    script: 'two.py',
    source: {
      script: 'two.py',
      entry: '__main__',
      stem: 'two',
      captureSource: 'pyplot',
      fingerprint: 'sha256:x',
      sizeMm: [80, 60],
    },
  }) as unknown as PanelObject

let root: Root
let host: HTMLDivElement
const mount = (p: PanelObject) => act(async () => root.render(<PanelView obj={p} />))
const text = () => host.textContent ?? ''
const img = () => host.querySelector('img') as HTMLImageElement | null

beforeEach(() => {
  previewForState.mockReset()
  snapshotPreview.mockReset()
  let n = 0
  URL.createObjectURL = vi.fn(() => `blob:mock/${++n}`)
  URL.revokeObjectURL = vi.fn()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  useRenderStore.getState().clear()
  useRuntimeAssetStore.setState({
    byId: {
      [FILE_ID]: { status: 'fresh', cached: true, registered: true, profile: 'safe', checked: true },
    },
  })
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  useRuntimeAssetStore.getState().clear()
})

describe('runtime 冷画布的预览按此刻的 overrides 取', () => {
  it('问后端带的是面板自己的 overrides，撤销回右再问的就是右（不是「最近一次」的左）', async () => {
    previewForState.mockResolvedValue({ blob: new Blob(['<svg/>']), exact: true })
    await mount(panel(LEFT))
    expect(previewForState).toHaveBeenLastCalledWith(FILE_ID, LEFT)
    // 撤销：文档里的面板回到右。前端已画过右，不会发渲染请求——能救场的只有冷画布这条按状态取的路
    await mount(panel(RIGHT))
    expect(previewForState).toHaveBeenLastCalledWith(FILE_ID, RIGHT)
    expect(img()?.getAttribute('src')).toMatch(/^blob:mock\//)
    expect(text()).not.toContain('近似预览')
  })

  it('后端说「不是这个状态的图」→ 仍显示，但出「近似预览」角标', async () => {
    previewForState.mockResolvedValue({ blob: new Blob(['<svg/>']), exact: false })
    await mount(panel(RIGHT))
    expect(img()?.getAttribute('src')).toMatch(/^blob:mock\//)
    expect(text()).toContain('近似预览')
  })

  it('取到之前不挂别的状态的图（换了 overrides 立刻不再显示上一个状态的 blob）', async () => {
    let release: (v: unknown) => void = () => {}
    previewForState.mockResolvedValueOnce({ blob: new Blob(['L']), exact: true })
    await mount(panel(LEFT))
    const leftSrc = img()?.getAttribute('src')
    expect(leftSrc).toBeTruthy()
    previewForState.mockImplementationOnce(() => new Promise((r) => (release = r)))
    await mount(panel(RIGHT))
    expect(img()?.getAttribute('src') ?? null).not.toBe(leftSrc) // 右还在路上：不拿左冒充
    await act(async () => release({ blob: new Blob(['R']), exact: true }))
    expect(img()?.getAttribute('src')).toMatch(/^blob:mock\//)
    expect(img()?.getAttribute('src')).not.toBe(leftSrc)
  })
})

/**
 * QA-WIN-30：恢复草稿后打开项目内已存排版，画布仍显示草稿标题。
 * 根因：`panelRender` 在自己这版没画过时退回同文件 `latest`（草稿那版）的 SVG，`engineSvgStandby` 把它
 * 挂了上去，压过了按此刻 overrides 取到的 cache 预览，而且 `showSvg` 为真时「近似预览」角标也不出——
 * 无提示地显示另一个状态的图。
 * 反证：把 `engineSvgStandby` 里的 `foreignStandby` 一项拿掉 → 前两条红。
 */
describe('runtime 面板自己这版没画过时不拿同文件另一版的 SVG 冒充', () => {
  const DRAFT = [{ gid: 'axes_0.title', prop: 'text', value: 'Close guard active C' }]
  const draftSvg = '<svg data-draft="1"><text>Close guard active C</text></svg>'

  beforeEach(() => {
    // 草稿那版在本会话画过（latest 指向它）；已存排版的面板是另一个变体（这里是零 overrides）
    const draftKey = renderKeyOf(panel(DRAFT))
    useRenderStore.setState({
      byKey: {
        [draftKey]: {
          fileId: FILE_ID,
          rev: 3,
          status: 'ready',
          manifest: { size_mm: [80, 60], elements: [] },
          svg: draftSvg,
          svgBytes: draftSvg.length,
          lastPatches: JSON.stringify(DRAFT),
        },
      },
      latest: { [FILE_ID]: draftKey },
    } as never)
  })

  it('cache 里有这个状态的图 → 画布挂它，不挂草稿那版的 SVG', async () => {
    previewForState.mockResolvedValue({ blob: new Blob(['<svg/>']), exact: true })
    await mount(panel([]))
    expect(host.innerHTML).not.toContain('Close guard active C')
    expect(img()?.getAttribute('src')).toMatch(/^blob:mock\//)
    expect(text()).not.toContain('近似预览')
  })

  it('取预览的请求还在路上 → 也不先露出草稿那版', async () => {
    previewForState.mockImplementation(() => new Promise(() => {}))
    await mount(panel([]))
    expect(host.innerHTML).not.toContain('Close guard active C')
  })

  it('cache 里没有这个状态的图 → 仍显示手边能给的，但必须出「近似预览」', async () => {
    previewForState.mockResolvedValue({ blob: new Blob(['<svg/>']), exact: false })
    await mount(panel([]))
    expect(text()).toContain('近似预览')
  })
})

/**
 * 已保存的 Figure 快照挂在画布上时不出「近似预览」（1.0 宣传片走查，2026-12-03）。
 * 缺陷：保存过的排版里，没选中的脚本图左上角一直带「近似预览」，画面其实就是这组修改的图。
 * 根因：带 `figureSnapshot` 的面板不在图内编辑时挂的是快照（`archiveDisplay`），按状态问 cache 的那条路
 * 此时没启用、`runtimePreview.exact` 恒为 null，`approxPreview` 的 runtime 一项却照旧拿它判。
 *
 * 主语：这张面板画布上挂的那张图（已保存的快照），取到了就是这个状态的图；取不到才算近似。
 * 反证：把 `approxPreview` runtime 一项里的 `!archiveDisplay` 拿掉 → 第一条红。
 */
describe('runtime 面板挂着已保存的 Figure 快照', () => {
  const SNAPSHOT = { version: 1, sourceId: FILE_ID, patchHash: 'sha256:p', receiptId: 'sha256:r', snapshotId: 's1' }
  const saved = (overrides: unknown[]) => ({ ...panel(overrides), figureSnapshot: SNAPSHOT }) as unknown as PanelObject

  it('快照取到了 → 挂它，不出「近似预览」，也不再去问 cache', async () => {
    snapshotPreview.mockResolvedValue({ preview_source: 'figure_snapshot', figure_snapshot: SNAPSHOT, svg: '<svg/>', size_mm: [80, 60] })
    await mount(saved(RIGHT))
    await act(async () => {})
    expect(snapshotPreview).toHaveBeenLastCalledWith(FILE_ID, RIGHT)
    expect(img()?.getAttribute('src')).toMatch(/^blob:mock\//)
    expect(previewForState).not.toHaveBeenCalled()
    expect(text()).not.toContain('近似预览')
  })

  it('快照取不到 → 出「近似预览」', async () => {
    snapshotPreview.mockRejectedValue(new Error('gone'))
    await mount(saved(RIGHT))
    await act(async () => {})
    expect(text()).toContain('近似预览')
  })
})
