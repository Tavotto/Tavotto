/**
 * 假实时交互的端到端契约：**预览平面与历史平面各干各的**。
 *
 * 要钉住的事实，一条都不能松：
 *   1. 拖动期间（一百次 pointermove）matplotlib 一次都不跑；
 *   2. 松手只发一次权威渲染，用的是最后一帧预览的值；
 *   3. pointercancel 不提交、不进历史、不渲染、不留临时 transform；
 *   4. 一次拖动 = 一条历史；两次拖动 = 两条；
 *   5. undo/redo 恢复的是**正式 override 的准确值**，并触发新的权威渲染；
 *   6. 权威渲染失败时历史照样在（渲染成不成功与记不记账无关）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useTextStyleAdapter } from '@/components/inspector/textStyleAdapter'
import { oldProject } from '@/test/oldProject'
import { PROJECT_CENTERING_OVERRIDE } from '@/lib/textBoxCentering'
import { VECTOR_PREVIEW } from '@/lib/previewBudget'
import { useMountedSvgStore } from '@/store/mountedSvgStore'
import { fixedTitleScale } from './elementPreview'
import { literal } from '@/i18n'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { MATPLOTLIB_SVG } from '@/lib/__fixtures__/matplotlibSvg'
import type { EngineRenderOptions, Manifest, ManifestElement } from '@/lib/api'
import { syncEngine } from '@/hooks/useEngineSync'
import { runUndoRedo } from '@/hooks/useKeyboard'
import { setOverride } from '@/store/actions'
import { alignSelectedPanelElements } from '@/store/alignAction'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import {
  exactPanelManifest,
  panelDisplayView,
  renderKeyOf,
  useRenderStore,
} from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { mmToWorld, useViewportStore } from '@/store/viewportStore'
import { flushPreviewFrame, previewSession, resetPreview, settleUnbackedCommit } from '@/store/svgPreviewStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { startArrowDrag, startAxesDrag, startElementDrag } from './interactions'

/* ------------------------------- 引擎打桩 -------------------------------- */

const engineRender = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: (id: string, patches: unknown[], opts?: EngineRenderOptions) =>
    engineRender(id, patches, opts),
}))

/* -------------------------------- 测试数据 -------------------------------- */

const textEl: ManifestElement = {
  gid: 'axes_0.title',
  role: 'title',
  label: '标题',
  bbox: [0.2, 0.05, 0.4, 0.08],
  editable: [],
  draggable: true,
  anchor: [0.4, 0.09],
  drag_prop: 'pos_frac',
}

const axesEl: ManifestElement = {
  gid: 'axes_0',
  role: 'axes',
  label: '子图',
  bbox: [0.1, 0.1, 0.8, 0.8],
  // 子图的几何来自 position 字段（figure 占比，bottom-origin），startAxesDrag
  // 拿不到它就整个不起手
  editable: [{ prop: 'position', type: 'rect', value: [0.12, 0.11, 0.8, 0.77] }],
  draggable: false,
  resizable: true,
}

const arrowEl: ManifestElement = {
  gid: 'axes_0.arrows_3',
  role: 'arrow_patch',
  label: '箭头',
  bbox: [0.2, 0.2, 0.3, 0.2],
  editable: [],
  draggable: true,
  arrow_endpoints: [
    [0.2, 0.4],
    [0.5, 0.2],
  ],
}

const manifest: Manifest = {
  stem: 'Fig1',
  size_mm: [101.6, 76.2],
  elements: [
    { gid: 'figure', role: 'figure', label: '整图', bbox: [0, 0, 1, 1], editable: [], draggable: false },
    axesEl,
    textEl,
    arrowEl,
  ],
}

const panelOf = (overrides: PanelObject['overrides'] = []): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    x: 0,
    y: 0,
    w: 101.6,
    h: 76.2,
    fileId: 'Fig1.pdf',
    fileKind: 'pdf',
    nativeW: 101.6,
    nativeH: 76.2,
    script: 'fig.py',
    overrides,
  }) as unknown as PanelObject

const layout = { width: mmToWorld(101.6), height: mmToWorld(76.2) }

const livePanel = (): PanelObject => {
  const p = useDocumentStore.getState().doc.objects.find((o) => o.id === 'p1')
  if (p?.type !== 'panel') throw new Error('测试面板没了')
  return p
}

const overrideOf = (gid: string, prop: string) =>
  livePanel().overrides.find((o) => o.gid === gid && o.prop === prop)?.value

/* ------------------------------- 指针事件桩 ------------------------------- */

const down = (clientX = 0, clientY = 0) =>
  ({ clientX, clientY, button: 0, stopPropagation() {} }) as unknown as React.PointerEvent

const fire = (
  type: 'pointermove' | 'pointerup' | 'pointercancel',
  clientX: number,
  clientY: number,
) => window.dispatchEvent(new MouseEvent(type, { clientX, clientY, bubbles: true }))

/** 拖 n 步到 (x, y)：每一步都真的发一次 pointermove + 刷一帧 */
function dragTo(x: number, y: number, steps = 100) {
  for (let i = 1; i <= steps; i++) {
    fire('pointermove', (x * i) / steps, (y * i) / steps)
    flushPreviewFrame()
  }
}

const tf = (gid: string) =>
  document.querySelector(`[data-element-svg="p1"] [id="${gid}"]`)?.getAttribute('transform') ?? null

/* -------------------------------- 环境搭建 -------------------------------- */

beforeEach(async () => {
  engineRender.mockReset()
  engineRender.mockResolvedValue({ rev: 2, manifest, svg: MATPLOTLIB_SVG, warnings: [] })
  resetPreview()
  localStorage.clear()
  useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, originX: 0, originY: 0, viewW: 900, viewH: 700 })
  useUiStore.setState({ tool: 'select', snapEnabled: false, elementPanelId: 'p1', selectedGids: [] })
  useSelectionStore.getState().clear()
  useRenderStore.getState().clear()
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_fake_realtime')
  useDocumentStore.getState().commit(literal('加面板'), (d) => {
    d.objects.push(panelOf())
  })
  // 画布上挂着这一版：SVG 与 manifest 同一次响应（inline_svg）
  useRenderStore.getState().patch(renderKeyOf(panelOf()), {
    fileId: 'Fig1.pdf',
    manifest,
    svg: MATPLOTLIB_SVG,
    rev: 1,
    status: 'ready',
    lastPatches: '[]',
  })
  useRenderStore.setState({ latest: { 'Fig1.pdf': renderKeyOf(panelOf()) } })
  document.body.innerHTML = `<div data-element-svg="p1">${MATPLOTLIB_SVG}</div>`
  // 面板刚加进来那一条不该混进后面的历史计数
  useDocumentStore.setState({ past: [], future: [] })
})

afterEach(() => {
  resetPreview()
  useInteractionStore.getState().end()
  document.body.innerHTML = ''
})

/* ============================ 1. 拖动期间零后端 ============================ */

describe('pointermove 不触发 Matplotlib', () => {
  it('过阈值的第一下立即画，后续合帧，取消清空排队中的位移', () => {
    const gid = 'axes_0.title'
    const original = tf(gid)
    startElementDrag(down(), livePanel(), textEl, layout)
    try {
      fire('pointermove', 1, 0)
      expect(tf(gid)).toBe(original)
      fire('pointermove', 12, 6)
      const first = tf(gid)
      expect(first).not.toBe(original)
      expect(first).toMatch(/^translate\(/)
      for (let i = 13; i <= 60; i++) fire('pointermove', i, 6)
      expect(tf(gid)).toBe(first)
      flushPreviewFrame()
      expect(tf(gid)).not.toBe(first)
      expect(previewSession()?.timing.preview_frame_count).toBe(2)
      fire('pointermove', 80, 6)
    } finally {
      fire('pointercancel', 80, 6)
    }
    flushPreviewFrame()
    expect(tf(gid)).toBe(original)
    expect(previewSession()).toBeNull()
    expect(useDocumentStore.getState().past).toHaveLength(0)
    expect(engineRender).not.toHaveBeenCalled()
  })

  it('一百次 pointermove：engineRender 一次都没被叫到', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(120, 60, 100)
    expect(engineRender).not.toHaveBeenCalled()
    // 同步器这一轮也不该替它发（拖动没写文档，变体键没变）
    syncEngine(useDocumentStore.getState().doc.objects, 'p1')
    expect(engineRender).not.toHaveBeenCalled()
    fire('pointercancel', 120, 60)
  })

  it('拖动期间画面是真的在动（预览确实贴到 SVG 上了）', () => {
    expect(tf('axes_0.title')).toBeNull()
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(120, 60, 100)
    expect(tf('axes_0.title')).toMatch(/^translate\(/)
    fire('pointercancel', 120, 60)
  })

  it('拖动期间文档一个字节都没动（预览绝不污染正式文档）', () => {
    const before = JSON.stringify(useDocumentStore.getState().doc)
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(120, 60, 100)
    expect(JSON.stringify(useDocumentStore.getState().doc)).toBe(before)
    expect(useDocumentStore.getState().past).toHaveLength(0)
    fire('pointercancel', 120, 60)
  })
})

/* ============================ 2. 松手一次定稿 ============================== */

describe('pointerup：一次权威渲染，用最后一帧的值', () => {
  it('只发一次，patch 正是最后一帧预览的位置', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(101.6 * 4, 0, 100) // 世界像素：mmToWorld(101.6) = 图宽 → dfx 走满 1
    fire('pointerup', 101.6 * 4, 0)

    expect(engineRender).toHaveBeenCalledTimes(1)
    const value = overrideOf('axes_0.title', 'pos_frac') as number[]
    // anchor.x + dfx；dfx = 拖动像素 / 内容宽
    expect(value[0]).toBeCloseTo(textEl.anchor![0] + (101.6 * 4) / layout.width, 6)
    expect(value[1]).toBeCloseTo(textEl.anchor![1], 6)
    // 发出去的 patches 就是文档里那一份
    expect(engineRender.mock.calls[0][1]).toEqual(livePanel().overrides)
  })

  it('预览挂到权威渲染追上来为止（提交后 DOM 上的位移一动不动）', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(200, 100, 50)
    const applied = tf('axes_0.title')
    fire('pointerup', 200, 100)
    expect(tf('axes_0.title')).toBe(applied)
    expect(previewSession()!.pendingCommit).not.toBeNull()
    // 等的正是提交后那一版
    expect(previewSession()!.awaitKey).toBe(renderKeyOf(livePanel()))
  })

  it('子图整体拖动、箭头整体拖动同样是「零后端 → 一次定稿」', async () => {
    startAxesDrag(down(0, 0), livePanel(), axesEl, layout, 'move')
    dragTo(40, 20, 100)
    expect(engineRender).not.toHaveBeenCalled()
    fire('pointerup', 40, 20)
    expect(engineRender).toHaveBeenCalledTimes(1)
    expect(overrideOf('axes_0', 'position')).toBeDefined()

    engineRender.mockClear()
    startArrowDrag(down(0, 0), livePanel(), arrowEl, layout, 'both')
    dragTo(30, 15, 100)
    expect(engineRender).not.toHaveBeenCalled()
    fire('pointerup', 30, 15)
    expect(overrideOf('axes_0.arrows_3', 'endpoints_frac')).toBeDefined()
    // 上一次松手的回包还在微任务里。编辑立即提交，定稿在上一张完成后发送，必须包含两次拖动。
    expect(engineRender).not.toHaveBeenCalled()
    await vi.waitFor(() => expect(engineRender).toHaveBeenCalledTimes(1))
    expect(engineRender.mock.calls[0][1]).toEqual(livePanel().overrides)
  })

  it('子图**缩放**不做 SVG 假预览，但最终 patch 与覆盖层线框仍然正确', () => {
    startAxesDrag(down(0, 0), livePanel(), axesEl, layout, 'e')
    dragTo(40, 0, 30)
    // 缩放会让 matplotlib 重排（刻度、字号不跟着线性缩放），假装缩放是骗人
    expect(tf('axes_0')).toBeNull()
    // 覆盖层照常给线框
    expect(useInteractionStore.getState().elementPreview?.boxes['axes_0']).toBeDefined()
    fire('pointerup', 40, 0)
    const pos = overrideOf('axes_0', 'position') as number[]
    expect(pos).toHaveLength(4)
    expect(pos[2]).toBeGreaterThan(0.8) // 往右拖 → 变宽
    expect(engineRender).toHaveBeenCalledTimes(1)
  })

  it.each(['e', 's'] as const)('窄色条向内拖动 %s 边时预览和提交都不会变粗', (edge) => {
    const vertical = edge === 'e'
    const rect = vertical ? [0.12, 0.11, 0.04, 0.77] : [0.12, 0.11, 0.8, 0.04]
    const scale: ManifestElement = {
      ...axesEl, is_colorbar: true,
      editable: [{ prop: 'position', type: 'rect', value: rect }],
    }
    const dx = vertical ? -6 : 0, dy = vertical ? 0 : -6
    startAxesDrag(down(0, 0), livePanel(), scale, layout, edge)
    dragTo(dx, dy, 20)
    const preview = useInteractionStore.getState().elementPreview!.boxes['axes_0']
    fire('pointerup', dx, dy)
    const index = vertical ? 2 : 3
    const pos = overrideOf('axes_0', 'position') as number[]
    expect(pos[index]).toBeGreaterThan(0)
    expect(pos[index]).toBeLessThan(rect[index])
    expect(pos[index]).toBeCloseTo(preview[index])
  })
})

/* ============================== 3. 取消语义 =============================== */

describe('pointercancel', () => {
  it('不写 override、不进历史、不渲染、不留临时 transform', () => {
    const svgBefore = document.querySelector('svg')!.outerHTML
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(150, 80, 100)
    expect(tf('axes_0.title')).toMatch(/^translate\(/)

    fire('pointercancel', 150, 80)

    expect(overrideOf('axes_0.title', 'pos_frac')).toBeUndefined()
    expect(useDocumentStore.getState().past).toHaveLength(0)
    expect(engineRender).not.toHaveBeenCalled()
    expect(tf('axes_0.title')).toBeNull()
    expect(document.querySelector('svg')!.outerHTML).toBe(svgBefore)
    expect(previewSession()).toBeNull()
  })

  it('子图与箭头的取消同样干净', () => {
    const svgBefore = document.querySelector('svg')!.outerHTML
    startAxesDrag(down(0, 0), livePanel(), axesEl, layout, 'move')
    dragTo(60, 30, 40)
    fire('pointercancel', 60, 30)
    expect(overrideOf('axes_0', 'position')).toBeUndefined()

    startArrowDrag(down(0, 0), livePanel(), arrowEl, layout, 'both')
    dragTo(60, 30, 40)
    fire('pointercancel', 60, 30)
    expect(overrideOf('axes_0.arrows_3', 'endpoints_frac')).toBeUndefined()

    expect(useDocumentStore.getState().past).toHaveLength(0)
    expect(engineRender).not.toHaveBeenCalled()
    expect(document.querySelector('svg')!.outerHTML).toBe(svgBefore)
  })

  it('取消之后紧接着正常拖一次，落点正确（没有被上一轮的 base 污染）', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(300, 0, 20)
    fire('pointercancel', 300, 0)

    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(100, 0, 20)
    fire('pointerup', 100, 0)
    const value = overrideOf('axes_0.title', 'pos_frac') as number[]
    expect(value[0]).toBeCloseTo(textEl.anchor![0] + 100 / layout.width, 6)
  })
})

/* ============================== 4. 历史粒度 =============================== */

describe('历史：一次拖动一条', () => {
  it('一次拖动含一百次 pointermove，只压一条历史', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(120, 60, 100)
    fire('pointerup', 120, 60)
    expect(useDocumentStore.getState().past).toHaveLength(1)
  })

  it('两次独立拖动 = 两条独立历史，绝不被合并', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(80, 0, 30)
    fire('pointerup', 80, 0)
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(0, 60, 30)
    fire('pointerup', 0, 60)
    expect(useDocumentStore.getState().past).toHaveLength(2)
  })

  it('连续两次拖动是累加的 —— 第二次绝不能拿 manifest 上的旧锚点起算', () => {
    // 第二次手势若以 `el.anchor` 为基准，而不是文档里已经写下的那条 override，
    // 第一次在另一个方向上的位移会被 setOverride 的整条替换语义整个覆盖掉：
    // 不报错、界面上也看不出来，用户以为是两次叠加。权威渲染还没回来时
    // （`panelRender` 退回 latest[fileId] 的那段窗口）这就是必然发生的。
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(80, 0, 10)                                   // 只往右
    fire('pointerup', 80, 0)
    const after1 = overrideOf('axes_0.title', 'pos_frac') as number[]
    expect(after1[0]).toBeGreaterThan(textEl.anchor![0])

    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(0, 60, 10)                                   // 只往下
    fire('pointerup', 0, 60)
    const after2 = overrideOf('axes_0.title', 'pos_frac') as number[]

    expect(after2[0]).toBeCloseTo(after1[0], 9)         // 第一次的横向位移还在
    expect(after2[1]).not.toBeCloseTo(after1[1], 6)     // 纵向确实动了
  })

  it('没真的动过（只是点了一下）不产生历史，也不渲染', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    fire('pointerup', 0, 0)
    expect(useDocumentStore.getState().past).toHaveLength(0)
    expect(engineRender).not.toHaveBeenCalled()
  })
})

/* ============================ 5. 撤销 / 重做 ============================== */

describe('undo / redo 恢复正式 override 的准确值', () => {
  it('撤销回到拖动前，重做回到拖动后，两边的值都精确还原', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(160, 0, 40)
    fire('pointerup', 160, 0)
    const after = overrideOf('axes_0.title', 'pos_frac')
    expect(after).toBeDefined()

    useDocumentStore.getState().undo()
    expect(overrideOf('axes_0.title', 'pos_frac')).toBeUndefined()
    useDocumentStore.getState().redo()
    expect(overrideOf('axes_0.title', 'pos_frac')).toEqual(after)
  })

  it('撤销回到一个**已经画好**的变体：不白跑一次引擎', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(160, 0, 40)
    fire('pointerup', 160, 0)
    // 这一版画回来了
    useRenderStore.getState().patch(renderKeyOf(livePanel()), {
      fileId: 'Fig1.pdf',
      manifest,
      svg: MATPLOTLIB_SVG,
      status: 'ready',
      lastPatches: JSON.stringify(livePanel().overrides),
    })

    engineRender.mockClear()
    useDocumentStore.getState().undo()
    syncEngine(useDocumentStore.getState().doc.objects, 'p1')
    expect(engineRender).not.toHaveBeenCalled()
  })

  it('那一版不在渲染态里时，撤销/重做按**当下**的 overrides 重新渲染', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(160, 0, 40)
    fire('pointerup', 160, 0)
    const after = overrideOf('axes_0.title', 'pos_frac')

    useDocumentStore.getState().undo()
    // 编辑期每改一个值就多一条变体，prune 会把没人引用的清掉——撤销之后
    // 那一版完全可能已经不在渲染态里了
    useRenderStore.getState().clear()
    engineRender.mockClear()
    syncEngine(useDocumentStore.getState().doc.objects, 'p1')
    expect(engineRender).toHaveBeenCalledTimes(1)
    // 用的是撤销之后的 overrides，不是事件闭包里那份旧的
    expect(engineRender.mock.calls[0][1]).toEqual([])

    useDocumentStore.getState().redo()
    useRenderStore.getState().clear()
    engineRender.mockClear()
    syncEngine(useDocumentStore.getState().doc.objects, 'p1')
    expect(engineRender).toHaveBeenCalledTimes(1)
    expect(engineRender.mock.calls[0][1]).toEqual(livePanel().overrides)
    expect((engineRender.mock.calls[0][1] as { value: unknown }[])[0].value).toEqual(after)
  })

  it('同一变体在飞时不重复发（撤销→重做回到在途那一版，合并成一次）', async () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(160, 0, 40)
    fire('pointerup', 160, 0)
    expect(engineRender).toHaveBeenCalledTimes(1)

    useDocumentStore.getState().undo()
    useDocumentStore.getState().redo()
    syncEngine(useDocumentStore.getState().doc.objects, 'p1')
    // 那一版正在飞，renderStore 的 busy/queued 兜住了：不该再发一次
    expect(engineRender).toHaveBeenCalledTimes(1)
    await Promise.resolve()
  })

  it('两次拖动分别可撤销，撤一次只退一步', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(80, 0, 20)
    fire('pointerup', 80, 0)
    const first = overrideOf('axes_0.title', 'pos_frac')

    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(0, 60, 20)
    fire('pointerup', 0, 60)
    expect(overrideOf('axes_0.title', 'pos_frac')).not.toEqual(first)

    useDocumentStore.getState().undo()
    expect(overrideOf('axes_0.title', 'pos_frac')).toEqual(first)
    expect(useDocumentStore.getState().past).toHaveLength(1)
  })
})

/* ============================ 6. 渲染失败 ================================= */

describe('权威渲染失败', () => {
  it('历史条目照样在，override 也在——记账与渲染成不成功无关', async () => {
    engineRender.mockRejectedValue(new Error('worker 崩了'))
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(120, 0, 30)
    fire('pointerup', 120, 0)
    await Promise.resolve()
    await Promise.resolve()

    expect(useDocumentStore.getState().past).toHaveLength(1)
    expect(overrideOf('axes_0.title', 'pos_frac')).toBeDefined()
    // 撤销仍然能把它退回去
    useDocumentStore.getState().undo()
    expect(overrideOf('axes_0.title', 'pos_frac')).toBeUndefined()
  })
})

/* ======================= 7. lostpointercapture（QA STATE-02） ======================= */

/**
 * `trackPointer` 把 `lostpointercapture` 与 `pointercancel` 接到同一条取消路径上
 * （指针捕获被别处抢走 = 后续 pointerup 再也到不了我们手里）。上面第 3 节只量了
 * pointercancel，这里补上另一半，并把「取消」量到事务层：拖动开的 interaction
 * 必须收回 `none`、文档不能留开着的 txn，迟到的 move / up 不能让它复活。
 * （2026-09-24 QA 规范 §2 STATE-02；反证：删掉 `lostpointercapture` 的监听即红）
 */
describe('lostpointercapture 与 pointercancel 同一条取消路径', () => {
  const fireLost = () => window.dispatchEvent(new Event('lostpointercapture'))

  it('图内文字：不写 override、不进历史、不渲染、DOM 逐字节还原、无悬空事务', () => {
    const svgBefore = document.querySelector('svg')!.outerHTML
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(150, 80, 50)
    expect(tf('axes_0.title')).toMatch(/^translate\(/)
    expect(useInteractionStore.getState().kind).toBe('element')

    fireLost()

    expect(overrideOf('axes_0.title', 'pos_frac')).toBeUndefined()
    expect(useDocumentStore.getState().past).toHaveLength(0)
    expect(engineRender).not.toHaveBeenCalled()
    expect(tf('axes_0.title')).toBeNull()
    expect(document.querySelector('svg')!.outerHTML).toBe(svgBefore)
    expect(previewSession()).toBeNull()
    expect(useInteractionStore.getState().kind).toBe('none')
    expect(useDocumentStore.getState().txn).toBeNull()

    // 取消之后那一轮的监听已经卸掉：迟到的 move 不再跟指针，迟到的 up 不再提交
    fire('pointermove', 300, 0)
    flushPreviewFrame()
    fire('pointerup', 300, 0)
    expect(tf('axes_0.title')).toBeNull()
    expect(useDocumentStore.getState().past).toHaveLength(0)
    expect(engineRender).not.toHaveBeenCalled()
  })

  it('子图整体拖动与箭头整体拖动：同样干净', () => {
    const svgBefore = document.querySelector('svg')!.outerHTML
    startAxesDrag(down(0, 0), livePanel(), axesEl, layout, 'move')
    dragTo(60, 30, 40)
    fireLost()
    expect(overrideOf('axes_0', 'position')).toBeUndefined()
    expect(useInteractionStore.getState().kind).toBe('none')

    startArrowDrag(down(0, 0), livePanel(), arrowEl, layout, 'both')
    dragTo(60, 30, 40)
    fireLost()
    expect(overrideOf('axes_0.arrows_3', 'endpoints_frac')).toBeUndefined()
    expect(useInteractionStore.getState().kind).toBe('none')

    expect(useDocumentStore.getState().past).toHaveLength(0)
    expect(engineRender).not.toHaveBeenCalled()
    expect(document.querySelector('svg')!.outerHTML).toBe(svgBefore)
  })

  it('被夺走捕获之后立刻正常拖一次：一条历史、一次渲染、落点从原锚点起算', () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(300, 0, 20)
    fireLost()

    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(100, 0, 20)
    fire('pointerup', 100, 0)
    expect(useDocumentStore.getState().past).toHaveLength(1)
    expect(engineRender).toHaveBeenCalledTimes(1)
    const value = overrideOf('axes_0.title', 'pos_frac') as number[]
    expect(value[0]).toBeCloseTo(textEl.anchor![0] + 100 / layout.width, 6)
    expect(value[1]).toBeCloseTo(textEl.anchor![1], 6)
  })
})

/* ================= 8. 松手后权威在途（QA STATE-04 / STATE-05） ================= */

/**
 * 松手写下 override 之后，新变体的权威渲染还在路上（慢请求）。这段窗口里：
 *   * 几何权威必须为空（旧 manifest 只能看不能写）——读 bbox 的写动作明确拒绝，
 *     选区与文档一个字节不动；
 *   * 纯样式修改不依赖 bbox，照常进历史；
 *   * 撤销立刻回到缓存里那份精确旧变体，晚到的那次回包只入库，既不改文档，
 *     也不改当前面板的几何权威与显示来源。
 * （2026-09-24 QA 规范 §2 STATE-04 / STATE-05；反证：对齐改读 `panelRender` 即红）
 */
describe('松手后权威在途：旧 manifest 不得作为几何写的输入', () => {
  let resolveRender: (v: unknown) => void = () => {}
  beforeEach(() => {
    engineRender.mockImplementation(
      () =>
        new Promise((r) => {
          resolveRender = r
        }),
    )
  })

  const dragTitle = () => {
    startElementDrag(down(0, 0), livePanel(), textEl, layout)
    dragTo(120, 0, 20)
    fire('pointerup', 120, 0)
  }

  it('在途期间：权威为空、对齐被拒且选区与文档不动；纯样式修改照常进历史', async () => {
    dragTitle()
    expect(engineRender).toHaveBeenCalledTimes(1)
    expect(exactPanelManifest(useRenderStore.getState(), livePanel())).toBeNull()

    useUiStore.setState({ selectedGids: ['axes_0.title', 'axes_0.arrows_3'] })
    const overridesBefore = structuredClone(livePanel().overrides)
    const res = alignSelectedPanelElements('p1', 'left')
    expect(res).toEqual({ ok: false, reason: 'syncing' })
    expect(livePanel().overrides).toEqual(overridesBefore)
    expect(useDocumentStore.getState().past).toHaveLength(1)
    expect(useUiStore.getState().selectedGids).toEqual(['axes_0.title', 'axes_0.arrows_3'])

    // 颜色不读 bbox：不受权威闸影响
    setOverride('p1', 'axes_0.title', 'color', '#ff0000', 'none')
    expect(overrideOf('axes_0.title', 'color')).toBe('#ff0000')
    expect(useDocumentStore.getState().past).toHaveLength(2)

    // 拖动那一版回来了；它已经不是文档当前的变体（又加了颜色），仍然不是权威
    resolveRender({ rev: 3, manifest, svg: MATPLOTLIB_SVG, warnings: [] })
    await Promise.resolve()
    await Promise.resolve()
    expect(exactPanelManifest(useRenderStore.getState(), livePanel())).toBeNull()
  })

  it('在途期间撤销：立刻回到精确旧变体；晚到的回包不改文档、不改当前权威与显示来源', async () => {
    const lateManifest: Manifest = { ...manifest, stem: 'Fig1-late' }
    dragTitle()
    expect(overrideOf('axes_0.title', 'pos_frac')).toBeDefined()

    runUndoRedo(false)
    expect(livePanel().overrides).toEqual([])
    expect(exactPanelManifest(useRenderStore.getState(), livePanel())?.stem).toBe('Fig1')

    resolveRender({ rev: 9, manifest: lateManifest, svg: MATPLOTLIB_SVG, warnings: [] })
    await Promise.resolve()
    await Promise.resolve()

    const after = useRenderStore.getState()
    expect(livePanel().overrides).toEqual([])
    // 晚到的那一版照样入库（重做的落点、另一个副本都可能要它），挂在拖动那一版的键上
    const lateEntry = Object.values(after.byKey).find((v) => v.manifest?.stem === 'Fig1-late')
    expect(lateEntry).toBeDefined()
    expect(JSON.parse(lateEntry!.lastPatches!)[0]).toMatchObject({ gid: 'axes_0.title', prop: 'pos_frac' })
    // 但当前面板的几何权威与显示来源仍然是撤销之后那一版
    expect(exactPanelManifest(after, livePanel())?.stem).toBe('Fig1')
    const view = panelDisplayView(after, livePanel())
    expect(view?.kind).toBe('exact')
    expect(view && 'sourceKey' in view ? view.sourceKey : null).toBe(renderKeyOf(livePanel()))
  })
})

describe.each([
  { kind: '旧项目', make: oldProject, patches: [] },
  { kind: '新项目', make: emptyProject, patches: [PROJECT_CENTERING_OVERRIDE] },
])('$kind Inspector 的固定标题字号预览', ({ make, patches }) => {
  const gid = textEl.gid
  const title: ManifestElement = {
    ...textEl, anchor: [0.5125, 0.08325],
    editable: [{ prop: 'fontsize', type: 'number', value: 9, unit: 'pt' }],
  }
  // 来自单行字形版 SVG，保留真正决定能否缩放的层级与变换。
  const svg = '<svg viewBox="0 0 200 100"><g><g id="axes_0.title"><g transform="translate(85.103676 13.593071) scale(0.09 -0.09)"><use href="#A"/></g></g></g></svg>'
  const key = renderKeyOf(panelOf(patches))
  let writer: ReturnType<typeof useTextStyleAdapter>
  let root: Root
  function Harness() {
    writer = useTextStyleAdapter(livePanel(), [title], ['fontsize'])
    return null
  }
  beforeEach(async () => {
    // 固定标题凭据来自引擎画出的 SVG。新项目里这一帧就已经有居中标记，
    // 不能用未编辑的原件 PDF 充当它，也不能让待决的居中变化借用旧凭据。
    await useDocumentStore.getState().switchDocument(make(), 'd_title')
    useDocumentStore.getState().commit(literal('加面板'), d => {
      d.objects.push({ ...panelOf(), fileKind: 'runtime' })
    })
    useDocumentStore.setState({ past: [], future: [] })
    expect(livePanel().overrides).toEqual(patches)
    useRenderStore.getState().clear()
    useRenderStore.setState({ latest: { 'Fig1.pdf': key } })
    useRenderStore.getState().patch(key, {
      fileId: 'Fig1.pdf', rev: 1, status: 'ready', lastPatches: JSON.stringify(patches),
      manifest: { ...manifest, elements: [axesEl, title] }, svg,
      preview: { ...VECTOR_PREVIEW, fixed_title: { gid, size_pt: 9, max_pt: 27 } },
    })
    useMountedSvgStore.getState().set('p1', svg)
    document.body.innerHTML = `<div data-element-svg="p1">${svg}</div>`
    root = createRoot(document.createElement('div'))
    act(() => root.render(<Harness />))
  })
  afterEach(() => {
    act(() => root.unmount())
    useMountedSvgStore.getState().set('p1', null)
  })

  it('自动保存补上快照后，仍只给正在编辑、挂着精确 SVG 的这个面板缩放', () => {
    const panel: PanelObject = { ...livePanel(), figureSnapshot: {
      version: 1, sourceId: 'Fig1.pdf', patchHash: 'patch', receiptId: 'receipt', snapshotId: 'snapshot',
    } }
    useDocumentStore.setState(({ doc }) => ({ doc: { ...doc, objects: [panel] } }))
    useUiStore.setState({ elementPanelId: 'p1' })
    expect(fixedTitleScale('p1', gid, 18)).toEqual({ s: 2, ox: 0.5125, oy: 0.08325 })
    useUiStore.setState({ elementPanelId: 'p2' })
    expect(fixedTitleScale('p1', gid, 18)).toBeNull()
    useUiStore.setState({ elementPanelId: 'p1' })
    useMountedSvgStore.getState().set('p1', null)
    expect(fixedTitleScale('p1', gid, 18)).toBeNull()
  })

  it('PDF 标题按实际字宽修正中心，只影响预览，不进入覆盖记录', () => {
    const pdf_dx_pt = { '900': 0, '1350': 0.04, '1800': -0.02 }
    useRenderStore.getState().patch(key, {
      preview: { ...VECTOR_PREVIEW, fixed_title: { gid, size_pt: 9, max_pt: 27, pdf_dx_pt } },
    })
    // 第二个字号仍然从原始字形计算，不在第一帧上累加。
    for (const [pt, dx] of [[13.5, 0.04], [18, -0.02]] as const) {
      act(() => writer.write('fontsize', pt))
      flushPreviewFrame()
      const matrix = tf(gid)!.slice(7, -1).split(',').map(Number)
      expect(matrix[4]).toBeCloseTo(200 * 0.5125 * (1 - pt / 9) + dx, 10)
      expect(matrix[5]).toBeCloseTo(100 * 0.08325 * (1 - pt / 9), 10)
      expect(livePanel().overrides.filter(o => o.gid === gid)).toEqual([{ gid, prop: 'fontsize', value: pt }])
    }
    expect(engineRender).not.toHaveBeenCalled()
    act(() => writer.endGesture())
    expect(engineRender).toHaveBeenCalledTimes(1)
    expect(useDocumentStore.getState().past).toHaveLength(1)
  })

  it('PDF 的测量表或目标项是 null 时不拿它做零位移缩放', () => {
    for (const raw of [null, { '1350': null }]) {
      const pdf_dx_pt = raw as unknown as Record<string, number>
      useRenderStore.getState().patch(key, {
        preview: { ...VECTOR_PREVIEW, fixed_title: { gid, size_pt: 9, max_pt: 27, pdf_dx_pt } },
      })
      expect(fixedTitleScale('p1', gid, 13.5)).toBeNull()
    }
  })

  it('PDF 只能使用同一字号的测量值，缺少或损坏时让权威渲染接手', () => {
    const pdf_dx_pt = { '900': 0, '1350': 0, '1800': NaN }
    useRenderStore.getState().patch(key, {
      preview: { ...VECTOR_PREVIEW, fixed_title: { gid, size_pt: 9, max_pt: 27, pdf_dx_pt } },
    })
    expect(fixedTitleScale('p1', gid, 13.5)).not.toBeNull()
    expect(fixedTitleScale('p1', gid, 13.501)).toBeNull()
    expect(fixedTitleScale('p1', gid, 13.57)).toBeNull()
    expect(fixedTitleScale('p1', gid, 18)).toBeNull()
    act(() => writer.write('fontsize', 13.5))
    flushPreviewFrame()
    expect(tf(gid)).not.toBeNull()
    act(() => writer.writeOnce('fontsize', 13.57))
    flushPreviewFrame()
    expect(tf(gid)).toBeNull()
    expect(overrideOf(gid, 'fontsize')).toBe(13.57)
    expect(engineRender).toHaveBeenCalled()
  })

  it('连续改字号绕同一锚点现算，一次定稿只提交最后的值', () => {
    act(() => writer.write('fontsize', 13.5))
    flushPreviewFrame()
    expect(tf(gid)).toMatch(/^matrix\(1\.5,0,0,1\.5,-51\.2/)
    act(() => writer.write('fontsize', 18))
    flushPreviewFrame()
    expect(tf(gid)).toMatch(/^matrix\(2,0,0,2,-102\.4/)
    expect(engineRender).not.toHaveBeenCalled()
    expect(overrideOf(gid, 'fontsize')).toBe(18)
    act(() => writer.endGesture())
    expect(useDocumentStore.getState().past).toHaveLength(1)
    expect(engineRender).toHaveBeenCalledTimes(1)
    expect(engineRender.mock.calls[0][1]).toEqual(livePanel().overrides)
    expect(previewSession()?.awaitKey).toBe(renderKeyOf(livePanel()))
  })

  it.each([true, false])('越过排版界限时清掉上一帧，不漏真实编辑（已刷帧=%s）', flushed => {
    act(() => writer.write('fontsize', 18))
    if (flushed) flushPreviewFrame()
    act(() => writer.writeOnce('fontsize', 32))
    flushPreviewFrame()
    expect(tf(gid)).toBeNull()
    expect(overrideOf(gid, 'fontsize')).toBe(32)
    expect(engineRender).toHaveBeenCalled()
  })

  it('等待渲染时撤销不留缩放', () => {
    act(() => writer.writeOnce('fontsize', 18))
    // 离散提交在处理器返回前已写入，不能再等一次 rAF。
    expect(tf(gid)).not.toBeNull()
    runUndoRedo(false)
    // 对应 PanelView 对 overrides 变化的 effect。
    settleUnbackedCommit('p1', livePanel().overrides)
    flushPreviewFrame()
    expect(overrideOf(gid, 'fontsize')).toBeUndefined()
    expect(tf(gid)).toBeNull()
  })

  it('只认同一个项目、已挂载的原稿与已证实的字形结构', () => {
    const scale = () => fixedTitleScale('p1', gid, 18)
    expect(scale()).toEqual({ s: 2, ox: 0.5125, oy: 0.08325 })
    expect(fixedTitleScale('p1', gid, 28)).toBeNull()
    expect(fixedTitleScale('p1', gid, NaN)).toBeNull()
    useMountedSvgStore.getState().set('p1', null)
    expect(scale()).toBeNull()
    useMountedSvgStore.getState().set('p1', svg + ' ')
    expect(scale()).toBeNull()
    useMountedSvgStore.getState().set('p1', svg)
    useRenderStore.getState().patch(key, { projectId: 'other-project' })
    expect(scale()).toBeNull()
    useRenderStore.getState().patch(key, { projectId: undefined })
    expect(scale()).not.toBeNull()
    const group = document.querySelector('[id="axes_0.title"]')!
    const glyphs = group.firstElementChild!
    group.setAttribute('transform', 'translate(3 1)')
    expect(scale()).toBeNull()
    group.removeAttribute('transform')
    glyphs.setAttribute('transform', 'translate(85 13) rotate(10) scale(0.09 -0.09)')
    expect(scale()).toBeNull()
    glyphs.setAttribute('transform', 'translate(85 13) scale(0.08 -0.08)')
    expect(scale()).toBeNull()
    glyphs.setAttribute('transform', 'translate(85 13) scale(0.09 -0.09)')
    expect(scale()).not.toBeNull()
    useRenderStore.getState().patch(key, { preview: VECTOR_PREVIEW })
    expect(scale()).toBeNull()
  })

  it('渲染之后改变了居中方式，不能沿用上一版的预览凭据', () => {
    expect(fixedTitleScale('p1', gid, 18)?.s).toBe(2)
    const changed = patches.length === 0 ? [PROJECT_CENTERING_OVERRIDE] : []
    const panel = { ...livePanel(), overrides: [...changed, { gid, prop: 'fontsize', value: 13.5 }] }
    useDocumentStore.setState(({ doc }) => ({ doc: { ...doc, objects: [panel] } }))
    expect(fixedTitleScale('p1', gid, 18)).toBeNull()
  })

  it('另一项尚未渲染的编辑不能借上次字号的凭据', () => {
    act(() => setOverride('p1', gid, 'text', 'A new title', 'none'))
    expect(fixedTitleScale('p1', gid, 14)).toBeNull()
    act(() => writer.writeOnce('fontsize', 14))
    flushPreviewFrame()
    expect(tf(gid)).toBeNull()
    expect(overrideOf(gid, 'text')).toBe('A new title')
    expect(overrideOf(gid, 'fontsize')).toBe(14)
  })
})
