/**
 * 画布对象的右键菜单（Prompt 18）：
 *   右键选择逻辑（ObjectView）· 五种菜单形态按对象与选区给 · 每一项只调既有 action ·
 *   readiness 入口只打开接入中心 · 键盘 / 子菜单 / Esc / 点外部 / aria · 与 ContextBar 不同时出现。
 *
 * jsdom 没有布局：越界翻转（Radix `avoidCollisions`）在这里量不到，真浏览器那一遍看它。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { FIGSIZE_SOURCE_POLICY } from '@/lib/artifactValidation'
import type { EngineRenderOptions, PanelCapability, PanelInfo } from '@/lib/api'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ChartBindDialog } from '@/components/chart/ChartBindDialog'
import { alignSelectedTo, changeZOrder } from '@/store/actions'
import { useArrangeStore } from '@/store/arrangeStore'
import { useAssetStore } from '@/store/assetStore'
import { useChartBindStore } from '@/store/chartBindStore'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import { useProjectReadinessStore } from '@/store/projectReadinessStore'
import { useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import '@/hooks/useKeyboard'
import { useUiStore } from '@/store/uiStore'
import { useWorkspaceStore } from '@/store/workspace'
import {
  type ArrowObject,
  type CanvasObject,
  type PanelObject,
  type ShapeObject,
  type TextObject,
} from '@/types/document'
import { ContextBar } from './context-bar/ContextBar'
import { ObjectView } from './ObjectView'
import { QuickEdit } from './QuickEdit'
import { SyncOverridesHost } from '@/components/inspector/SyncOverridesDialog'
import { useQuickEdit } from './quickEditStore'
import { CHROMIUM_UA, SAFARI_UA, WKWEBVIEW_UA, stubClipboardEngine } from '@/test/asyncClipboard'
import { oldProject } from '@/test/oldProject'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const engineRender = vi.fn()
const engineInvalidate = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: (id: string, patches: unknown[], opts?: EngineRenderOptions) =>
    engineRender(id, patches, opts),
  engineInvalidate: (id: string) => engineInvalidate(id),
  fetchReadiness: () => Promise.reject(new Error('offline')),
}))
vi.mock('@/lib/chartApi', () => ({
  chartInspect: vi.fn(() =>
    Promise.resolve({
      scene_digest: 'd'.repeat(64),
      w_pt: 360,
      h_pt: 252,
      view_box: [0, 0, 360, 252],
      nodes: [{ id: 'curve', tag: 'path' }],
      truncated: false,
    }),
  ),
  chartBind: vi.fn(),
  chartCompute: vi.fn(),
}))

/* ------------------------------ fixtures ---------------------------------- */

const text = (id: string, over: Partial<TextObject> = {}): TextObject =>
  ({
    id,
    type: 'text',
    text: id,
    sizePt: 10,
    bold: false,
    color: '#000000',
    align: 'left',
    x: 10,
    y: 100,
    w: 30,
    h: 8,
    ...over,
  }) as TextObject

const panel = (id: string, over: Partial<PanelObject> = {}): PanelObject =>
  ({
    id,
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
    overrides: [],
    ...over,
  }) as PanelObject

const arrow = (id: string, over: Partial<ArrowObject> = {}): ArrowObject => ({
  id,
  type: 'arrow',
  x: 10,
  y: 20,
  w: 40,
  h: 10,
  start: { rx: 0, ry: 0.5 },
  end: { rx: 1, ry: 0.5 },
  strokePt: 1,
  color: '#111111',
  head: 'end',
  ...over,
})

const shape = (id: string, over: Partial<ShapeObject> = {}): ShapeObject => ({
  id,
  type: 'shape',
  shape: 'rect',
  x: 10,
  y: 20,
  w: 40,
  h: 10,
  strokePt: 1,
  color: '#111111',
  fill: null,
  ...over,
})

const cap = (over: Partial<PanelCapability> = {}): PanelCapability => ({
  status: 'layout_only',
  reason_code: 'no_source_candidate',
  script: null,
  candidates: [],
  can_probe: false,
  can_manual_link: true,
  ...over,
})

const asset = (id: string, over: Partial<PanelInfo> = {}): PanelInfo => ({
  id,
  name: id,
  folder: '.',
  kind: 'pdf',
  native_w_mm: 40,
  native_h_mm: 30,
  mtime: 1,
  ...over,
})

const objs = () => useDocumentStore.getState().doc.objects
const byId = <T extends CanvasObject = CanvasObject>(id: string) => objs().find((o) => o.id === id) as T
const past = () => useDocumentStore.getState().past
const sel = () => useSelectionStore.getState().ids

let root: Root
let mountEl: HTMLDivElement

async function seed(items: CanvasObject[]) {
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_objmenu_' + Math.random())
  useDocumentStore.getState().commit(literal('放对象'), (d) => {
    d.objects.push(...items)
  })
  useDocumentStore.setState({ past: [], future: [] })
}

async function mount(extra?: React.ReactNode) {
  mountEl = document.createElement('div')
  document.body.appendChild(mountEl)
  root = createRoot(mountEl)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <QuickEdit />
        {extra}
      </TooltipProvider>,
    )
  })
}

/** 打开对象菜单：模拟 ObjectView 右键之后的状态（选区已经保证含它） */
async function openOn(id: string, ids: string[] = [id]) {
  await act(async () => {
    useSelectionStore.getState().set(ids)
    useQuickEdit.getState().open({ kind: 'object', id }, 120, 80)
  })
  // Radix 的 DismissableLayer 在下一拍才挂上 pointerdown 监听
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0))
  })
}

const menu = () => document.querySelector<HTMLElement>('[role="menu"][data-quick-menu]')
const items = () => [...document.querySelectorAll<HTMLElement>('[data-quick-item]')]
const item = (key: string) => document.querySelector<HTMLElement>(`[data-quick-item="${key}"]`)
const itemKeys = () => items().map((el) => el.dataset.quickItem)
const click = async (el: HTMLElement | null) => {
  if (!el) throw new Error('没有这一项')
  await act(async () => {
    el.click()
  })
}
// Radix 的方向键把「聚焦下一项」放在 setTimeout(0) 里（RovingFocusGroup），等一拍再看
const key = async (k: string, target: Element | null = document.activeElement) => {
  await act(async () => {
    target?.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }))
    await new Promise((r) => setTimeout(r, 0))
  })
}

// 默认按 Chromium 摆：菜单里有「粘贴」（WebKit / 无 readText 的那一组在「剪贴板组」里单独钉）
let restoreClipboard: () => void = () => {}
beforeEach(async () => {
  restoreClipboard = stubClipboardEngine(CHROMIUM_UA, true)
  localStorage.clear()
  document.body.innerHTML = ''
  if (!('ResizeObserver' in globalThis)) {
    class RO {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    Object.defineProperty(globalThis, 'ResizeObserver', { value: RO, configurable: true, writable: true })
  }
  engineRender.mockReset()
  engineInvalidate.mockReset()
  engineRender.mockResolvedValue({ rev: 1, manifest: { elements: [], size_mm: [100, 80] }, svg: '<svg/>', warnings: [] })
  engineInvalidate.mockResolvedValue({ invalidated: true })
  useRenderStore.getState().clear()
  useAssetStore.setState({ byId: {} })
  useUiStore.setState({
    elementPanelId: null,
    selectedGids: [],
    editingTextId: null,
    cropTargetId: null,
    tool: 'select',
    layout: 'wide',
    leftOpen: false,
    rightOpen: false,
    rightTab: 'assistant',
    registryOpen: false,
    confirm: null,
    status: null,
  })
  useProjectReadinessStore.setState({ focusId: null })
  useArrangeStore.getState().setAlignRef('selection')
  useInteractionStore.getState().end()
  useSelectionStore.getState().clear()
  useQuickEdit.getState().close()
})

afterEach(async () => {
  await act(async () => {
    useQuickEdit.getState().close()
    root?.unmount()
  })
  useSelectionStore.getState().clear()
  document.body.innerHTML = ''
  restoreClipboard()
})

/* -------------------------------------------------------------------------- */
/*  右键选择逻辑（ObjectView.onContextMenu）                                    */
/* -------------------------------------------------------------------------- */

describe('右键先保证目标在选区里', () => {
  const rightClick = async (id: string) => {
    const el = document.querySelector<HTMLElement>(`[data-object-id="${id}"]`)!
    await act(async () => {
      el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))
    })
  }

  beforeEach(async () => {
    await seed([
      text('t1'),
      text('t2'),
      text('t3'),
      text('g1', { groupId: 'G' }),
      text('g2', { groupId: 'G' }),
      text('L', { locked: true }),
      panel('p1'),
    ])
    await mount(
      <>
        {objs().map((o) => (
          <ObjectView key={o.id} obj={o} />
        ))}
      </>,
    )
  })

  it('未选对象右键 → 它成为选区，菜单开在它上面', async () => {
    await rightClick('t2')
    expect(sel()).toEqual(['t2'])
    expect(useQuickEdit.getState().target).toEqual({ kind: 'object', id: 't2' })
  })

  it('已选单对象右键 → 选区保持', async () => {
    useSelectionStore.getState().set(['t1'])
    await rightClick('t1')
    expect(sel()).toEqual(['t1'])
  })

  it('多选中的对象右键 → 整个多选保持（顺序也不变）', async () => {
    useSelectionStore.getState().set(['t3', 't1', 't2'])
    await rightClick('t1')
    expect(sel()).toEqual(['t3', 't1', 't2'])
    expect(menu()?.dataset.quickMenu).toBe('multi')
  })

  it('多选外对象右键 → 切到该对象', async () => {
    useSelectionStore.getState().set(['t1', 't2'])
    await rightClick('t3')
    expect(sel()).toEqual(['t3'])
  })

  it('组成员右键 → 整组进选区，菜单按多选给', async () => {
    await rightClick('g2')
    expect(sel()).toEqual(['g1', 'g2'])
    expect(menu()?.dataset.quickMenu).toBe('multi')
  })

  it('锁定对象在画布上不吃指针（既有产品规则：从图层树解锁），右键到不了它', async () => {
    expect(document.querySelector<HTMLElement>('[data-object-id="L"]')!.style.pointerEvents).toBe('none')
    expect(document.querySelector<HTMLElement>('[data-object-id="t1"]')!.style.pointerEvents).toBe('')
  })

  it('图内编辑态里右键别的对象 = 退出编辑态回到画布层（与左键一条路）', async () => {
    useUiStore.getState().setElementPanel('p1')
    await rightClick('t1')
    expect(useUiStore.getState().elementPanelId).toBeNull()
    expect(sel()).toEqual(['t1'])
  })

  it('图内编辑态里 shift 混排进选区的标注：右键它不退编辑态、选区不动', async () => {
    useUiStore.getState().setElementPanel('p1')
    useSelectionStore.getState().set(['t1', 't2'])
    await rightClick('t2')
    expect(useUiStore.getState().elementPanelId).toBe('p1')
    expect(sel()).toEqual(['t1', 't2'])
  })
})

/* -------------------------------------------------------------------------- */
/*  面板                                                                       */
/* -------------------------------------------------------------------------- */

describe('可编辑面板', () => {
  beforeEach(async () => {
    await seed([panel('p1', { overrides: [{ gid: 'axes_0.title', prop: 'text', value: 'A' }] }), panel('p2')])
    await mount()
  })

  it('菜单结构：编辑 / 重建 / 裁剪 / 适应 / 恢复 / 全部属性 ── 副本 / 锁 / 隐藏 / 层级 ── 删除', async () => {
    await openOn('p1')
    expect(menu()?.dataset.quickMenu).toBe('panel')
    expect(itemKeys()).toEqual([
      'edit-elements',
      'edit-alone',
      'rebuild',
      'crop',
      'fit',
      'reset-overrides',
      'open-inspector',
      'copy',
      'paste',
      'duplicate',
      'lock',
      'hide',
      'z-order',
      'delete',
    ])
    expect(document.querySelector('[data-quick-heading]')?.textContent).toBe('Fig1')
  })

  it('脚本关联的 PNG 原件经核对再重画，不能只刷新画布', async () => {
    const original = panel('image', {
      fileKind: 'raster', fileId: 'test.png', flipH: true, rotation: 90,
      crop: { x: .2, y: .1, w: .6, h: .8 },
    })
    await act(async () => seed([original]))
    engineRender.mockResolvedValueOnce({
      rev: 1, manifest: { elements: [], size_mm: [100, 80] },
      artifact_source: {
        render_policy: FIGSIZE_SOURCE_POLICY, source_id: original.fileId, origin: 'static',
        kind: 'png', bytes_sha256: 'b'.repeat(64), size_bytes: 123,
      },
    })
    await openOn(original.id)
    await click(item('rebuild'))
    expect(engineRender).toHaveBeenCalledWith(original.fileId, [], { source_policy: FIGSIZE_SOURCE_POLICY })
    expect(engineInvalidate).not.toHaveBeenCalled()
    expect(useRenderStore.getState().tracked[original.fileId]).toBeUndefined()
    expect(objs()[0]).toMatchObject({
      crop: original.crop, flipH: true, rotation: 90,
      artifactValidation: { sourceId: original.fileId, bytesSha256: 'b'.repeat(64) },
    })
    expect(past()).toHaveLength(1)
    await act(async () => { useDocumentStore.getState().undo() })
    expect(objs()).toEqual([original])
  })

  it('单独编辑这张图 → 切到它自己的单图画布（模式变单图编辑）、菜单关掉；排版里的两张图不动（#3004）', async () => {
    await openOn('p2')
    const layout = useDocumentStore.getState().activeCanvasId
    await click(item('edit-alone'))
    expect(useDocumentStore.getState().activeCanvasId).not.toBe(layout)
    expect(useDocumentStore.getState().doc.objects.filter((o) => o.type === 'panel')).toHaveLength(1)
    expect(useQuickEdit.getState().target).toBeNull()
  })

  it('没有 override 就没有「恢复图内修改」', async () => {
    await openOn('p2')
    expect(item('reset-overrides')).toBeNull()
    expect(itemKeys()).toContain('rebuild')
  })

  it('编辑图内元素 → enterElementEdit（进编辑态、菜单关掉）', async () => {
    await openOn('p2')
    await click(item('edit-elements'))
    expect(useUiStore.getState().elementPanelId).toBe('p2')
    expect(useQuickEdit.getState().target).toBeNull()
    expect(menu()).toBeNull()
  })

  it('重新构建 → 作废这张图的会话再按当前 overrides 渲染；文档与历史不动', async () => {
    await openOn('p1')
    const before = JSON.stringify(objs())
    await click(item('rebuild'))
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0))
    })
    expect(engineInvalidate).toHaveBeenCalledWith('Fig1.pdf')
    expect(engineRender).toHaveBeenCalledTimes(1)
    expect(engineRender.mock.calls[0][1]).toEqual([{ gid: 'axes_0.title', prop: 'text', value: 'A' }])
    expect(JSON.stringify(objs())).toBe(before)
    expect(past()).toHaveLength(0)
    expect(useUiStore.getState().status?.key).toBe('status.panelRebuilt')
  })

  it('裁剪 → 进裁剪态', async () => {
    await openOn('p2')
    await click(item('crop'))
    expect(useUiStore.getState().cropTargetId).toBe('p2')
  })

  it('旋转过的面板：裁剪 disabled 且常驻原因（不是静默无反应）', async () => {
    useDocumentStore.getState().commit(literal('转'), (d) => {
      const o = d.objects.find((x) => x.id === 'p2') as PanelObject
      o.rotation = 90
    })
    await openOn('p2')
    const crop = item('crop')!
    expect(crop.getAttribute('aria-disabled')).toBe('true')
    expect(crop.textContent).toContain('旋转')
    await click(crop)
    expect(useUiStore.getState().cropTargetId).toBeNull()
  })

  it('适应内容 → fitPanels：一条历史', async () => {
    useDocumentStore.getState().commit(literal('拉长'), (d) => {
      const o = d.objects.find((x) => x.id === 'p2') as PanelObject
      o.w = 80
      o.h = 30
    })
    useDocumentStore.setState({ past: [], future: [] })
    await openOn('p2')
    await click(item('fit'))
    expect(past()).toHaveLength(1)
    expect(past()[0].label.key).toBe('history.fitPanel')
    const p = byId<PanelObject>('p2')
    expect(p.w / p.h).toBeCloseTo(40 / 30, 5)
  })

  it('还原为脚本效果 → 不弹确认直接还原；撤销提示把修改请回来；同文件的另一个实例不动', async () => {
    useDocumentStore.getState().commit(literal('给 p2 也加一条'), (d) => {
      const o = d.objects.find((x) => x.id === 'p2') as PanelObject
      o.overrides = [{ gid: 'axes_0.title', prop: 'text', value: 'B' }]
    })
    useDocumentStore.setState({ past: [], future: [] })
    await openOn('p1')
    // 菜单上不写数字：数量只在属性栏（同一份 userEditCount）
    expect(item('reset-overrides')?.textContent).not.toMatch(/\d/)
    await click(item('reset-overrides'))
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0))
    })
    expect(menu()).toBeNull()
    expect(useUiStore.getState().confirm).toBeNull()
    expect(byId<PanelObject>('p1').overrides).toEqual([])
    expect(byId<PanelObject>('p2').overrides).toHaveLength(1)
    expect(past()).toHaveLength(1)
    await act(async () => {
      useUiStore.getState().statusAction!.run()
    })
    expect(byId<PanelObject>('p1').overrides).toHaveLength(1)
  })

  it('打开全部属性 → 选区不动、右栏切到属性页、菜单关掉', async () => {
    await openOn('p1')
    await click(item('open-inspector'))
    expect(sel()).toEqual(['p1'])
    expect(useUiStore.getState().rightTab).toBe('properties')
    expect(useUiStore.getState().rightOpen).toBe(true)
    expect(menu()).toBeNull()
  })

  it('窄屏：打开全部属性把右栏铺开', async () => {
    useUiStore.setState({ layout: 'narrow', rightOpen: false })
    await openOn('p1')
    await click(item('open-inspector'))
    expect(useUiStore.getState().rightOpen).toBe(true)
  })
})

describe('svg 面板：绑定图表', () => {
  beforeEach(async () => {
    useChartBindStore.getState().close()
    await seed([panel('p1', { fileId: 'chart.svg', fileKind: 'svg' })])
    await mount(<ChartBindDialog />)
  })
  afterEach(() => {
    useChartBindStore.getState().close()
  })

  it('右键「绑定图表」→ 关菜单、openFor 打开对话框并盘点场景', async () => {
    await openOn('p1')
    expect(item('bind-chart')).not.toBeNull()
    await click(item('bind-chart'))
    expect(menu()).toBeNull()
    expect(useChartBindStore.getState().open).toBe(true)
    expect(useChartBindStore.getState().panelId).toBe('p1')
    expect(document.querySelector('[data-chart-bind-dialog]')).not.toBeNull()
    await vi.waitFor(() => expect(useChartBindStore.getState().step).toBe('data'))
  })

  it('pdf 面板没有「绑定图表」', async () => {
    await seed([panel('pdf1')])
    await openOn('pdf1')
    expect(item('bind-chart')).toBeNull()
    expect(useChartBindStore.getState().open).toBe(false)
  })
})

describe('仅排版面板', () => {
  beforeEach(async () => {
    await seed([panel('p1', { script: null })])
    await mount()
  })

  it('layout_only：为什么不能编辑？/ 连接源脚本 / 裁剪 / 适应 / 全部属性；没有编辑与重建', async () => {
    useAssetStore.setState({ byId: { 'Fig1.pdf': asset('Fig1.pdf', { capability: cap() }) } })
    await openOn('p1')
    expect(menu()?.dataset.quickMenu).toBe('panel-layout-only')
    expect(itemKeys()).toEqual([
      'why-not-editable',
      'connect-source',
      'crop',
      'fit',
      'open-inspector',
      'copy',
      'paste',
      'duplicate',
      'lock',
      'hide',
      'z-order',
      'delete',
    ])
  })

  it.each(['conflict', 'source_missing', 'needs_probe', 'auto_linkable'] as const)(
    '%s：统一叫「为什么不能编辑？」，落点是接入中心聚焦这张图；不跑脚本、不改选区、不进裁剪',
    async (status) => {
      useAssetStore.setState({
        byId: { 'Fig1.pdf': asset('Fig1.pdf', { capability: cap({ status, can_probe: true }) }) },
      })
      await openOn('p1')
      const why = item('why-not-editable')!
      expect(why.textContent).toBe('为什么不能编辑？')
      await click(why)
      expect(useUiStore.getState().registryOpen).toBe(true)
      expect(useProjectReadinessStore.getState().focusId).toBe('Fig1.pdf')
      expect(sel()).toEqual(['p1'])
      expect(useUiStore.getState().cropTargetId).toBeNull()
      expect(engineRender).not.toHaveBeenCalled()
      expect(engineInvalidate).not.toHaveBeenCalled()
    },
  )

  it('连接源脚本：只在有得连（可试运行 / 可手工关联）时出现，落点同样是接入中心', async () => {
    useAssetStore.setState({
      byId: { 'Fig1.pdf': asset('Fig1.pdf', { capability: cap({ can_manual_link: false, can_probe: false }) }) },
    })
    await openOn('p1')
    expect(item('why-not-editable')).not.toBeNull()
    expect(item('connect-source')).toBeNull()
    await act(async () => useQuickEdit.getState().close())
    useAssetStore.setState({
      byId: { 'Fig1.pdf': asset('Fig1.pdf', { capability: cap({ status: 'needs_probe', can_probe: true }) }) },
    })
    await openOn('p1')
    await click(item('connect-source'))
    expect(useUiStore.getState().registryOpen).toBe(true)
    expect(useProjectReadinessStore.getState().focusId).toBe('Fig1.pdf')
  })

  it('capability 缺席（这一轮还不知道）：什么都不说，不补一个 layout_only', async () => {
    useAssetStore.setState({ byId: { 'Fig1.pdf': asset('Fig1.pdf') } })
    await openOn('p1')
    expect(item('why-not-editable')).toBeNull()
    expect(item('connect-source')).toBeNull()
    expect(item('crop')).not.toBeNull()
  })

  it('readiness 打开失败（取不到报告）也保留选区与菜单目标', async () => {
    useAssetStore.setState({ byId: { 'Fig1.pdf': asset('Fig1.pdf', { capability: cap() }) } })
    await openOn('p1')
    await click(item('why-not-editable'))
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0))
    })
    expect(useProjectReadinessStore.getState().error).toBe('offline')
    expect(useUiStore.getState().registryOpen).toBe(true)
    expect(sel()).toEqual(['p1'])
  })
})

/* -------------------------------------------------------------------------- */
/*  文字 / 箭头 / 形状                                                          */
/* -------------------------------------------------------------------------- */

describe('文字 / 箭头 / 形状', () => {
  beforeEach(async () => {
    await seed([text('t1'), arrow('a1'), shape('s1')])
    await mount()
  })

  it('文字：编辑文字 / 全部属性 ── 副本 / 锁 / 隐藏 / 层级 ── 删除；编辑文字 → setEditingText', async () => {
    await openOn('t1')
    expect(menu()?.dataset.quickMenu).toBe('text')
    expect(itemKeys()).toEqual(['edit-text', 'outline-text', 'open-inspector', 'copy', 'copy-as-svg', 'paste', 'duplicate', 'lock', 'hide', 'z-order', 'delete'])
    await click(item('edit-text'))
    expect(useUiStore.getState().editingTextId).toBe('t1')
  })

  it.each(['a1', 's1'])(
    '%s：更改为 > / 转为路径 / 全部属性 ── 副本 / 锁 / 隐藏 / 层级 ── 删除（颜色 / 线宽留给 ContextBar）',
    async (id) => {
      await openOn(id)
      expect(menu()?.dataset.quickMenu).toBe('mark')
      expect(itemKeys()).toEqual([
        'change-kind',
        'convert-to-path',
        // 路径文字（ADR 0190）：能放字的路径 / 形状 / 箭头都给
        'add-path-text',
        // 「路径查找器 ›」：封闭形状能偏移路径 / 轮廓化描边（ADR 0185 M2）；箭头从 M7 起也能轮廓化描边（端型一起转）
        'pathfinder',
        'open-inspector',
        'copy',
        'copy-as-svg',
        'paste',
        'duplicate',
        'lock',
        'hide',
        'z-order',
        'delete',
      ])
      expect(menu()?.querySelector('input')).toBeNull()
    },
  )

  it('在路径上加文字：放一段路径文字、和它成组、进入输入', async () => {
    await openOn('s1')
    await click(item('add-path-text'))
    const made = objs().at(-1)!
    expect(objs().map((o) => o.id).indexOf(made.id)).toBe(objs().findIndex((o) => o.id === 's1') + 1)
    expect(made.type).toBe('pathText')
    expect(made.groupId).toBeDefined()
    expect(byId('s1').groupId).toBe(made.groupId)
    expect(useUiStore.getState().editingTextId).toBe(made.id)
  })

  // Codex #833：菜单的粘贴只能走异步 readText；WebKit（Safari / 桌面壳）不给非编辑区读、Firefox 默认没有，
  // 那里点了只会报「无法读取剪贴板」——不提供这一项（⌘V 的原生事件照常）
  it.each([
    ['Safari', SAFARI_UA, true],
    ['macOS 桌面壳（WKWebView）', WKWEBVIEW_UA, true],
    ['没有 readText（Firefox 默认）', CHROMIUM_UA, false],
  ] as const)('剪贴板组：%s 上不提供「粘贴」，复制照旧', async (_name, ua, readText) => {
    restoreClipboard()
    restoreClipboard = stubClipboardEngine(ua, readText)
    await openOn('t1')
    expect(item('copy')).not.toBeNull()
    expect(document.querySelector('[data-quick-item="paste"]')).toBeNull()
  })

  it('剪贴板组：Chromium（有 readText）上提供「粘贴」', async () => {
    await openOn('t1')
    expect(document.querySelector('[data-quick-item="paste"]')).not.toBeNull()
  })

  it('创建副本 → duplicateSelected：副本成为选区，一条历史', async () => {
    await openOn('t1')
    await click(item('duplicate'))
    expect(objs()).toHaveLength(4)
    expect(past()).toHaveLength(1)
    expect(past()[0].label.key).toBe('history.duplicateObjects')
    expect(sel()).toHaveLength(1)
    expect(sel()[0]).not.toBe('t1')
  })

  it('锁定 → 下次菜单是解锁；选区保持', async () => {
    await openOn('t1')
    await click(item('lock'))
    expect(byId('t1').locked).toBe(true)
    expect(sel()).toEqual(['t1'])
    await openOn('t1')
    expect(item('lock')).toBeNull()
    await click(item('unlock'))
    expect(byId('t1').locked).toBe(false)
  })

  it('隐藏 → toggleHidden，一条历史', async () => {
    await openOn('t1')
    await click(item('hide'))
    expect(byId('t1').hidden).toBe(true)
    expect(past()[0].label.key).toBe('history.hideObject')
  })

  it('排列层级子菜单：四项带快捷键，每一项调 changeZOrder（标签与直接调 action 逐字相同）', async () => {
    await openOn('t1')
    const sub = item('z-order')!
    expect(sub.getAttribute('aria-haspopup')).toBe('menu')
    expect(sub.getAttribute('aria-expanded')).toBe('false')
    await act(async () => {
      sub.focus()
    })
    await key('ArrowRight', sub)
    expect(sub.getAttribute('aria-expanded')).toBe('true')
    expect(itemKeys().filter((k) => k?.startsWith('z-') && k !== 'z-order')).toEqual([
      'z-top',
      'z-up',
      'z-down',
      'z-bottom',
    ])
    expect(item('z-top')?.textContent).toContain(']')
    await click(item('z-top'))
    expect(objs().at(-1)?.id).toBe('t1')
    expect(past()).toHaveLength(1)
    // 与直接调 action 同一条历史标签
    const viaMenu = past()[0].label
    useSelectionStore.getState().set(['t1'])
    changeZOrder('top')
    useDocumentStore.getState().commit(literal('挪一下'), (d) => {
      d.objects.reverse()
    })
    useSelectionStore.getState().set(['t1'])
    changeZOrder('top')
    expect(past().at(-1)!.label).toEqual(viaMenu)
  })

  it('删除 → deleteSelected：对象没了、菜单关掉', async () => {
    await openOn('a1')
    await click(item('delete'))
    expect(byId('a1')).toBeUndefined()
    expect(menu()).toBeNull()
    expect(past()[0].label.key).toBe('history.deleteObject')
  })
})

/* -------------------------------------------------------------------------- */
/*  「更改为 ›」类型切换（cap-shape-switch）                                      */
/* -------------------------------------------------------------------------- */

/**
 * Codex #833：快速编辑这一屏只画正在编辑的那张图（`CanvasLayers only=`）。粘贴 / 创建副本把新对象落在版面上、
 * 换掉选区——「成功」了却什么都看不见。菜单不摆这两项；动作本身也挡（`clipboard.consumePayload` /
 * `duplicateSelected`，⌘V / ⌘D 同经它们，看护在 `lib/clipboardEvents.test.ts` / `store/actions.test.ts`）。
 */
describe('快速编辑里的剪贴板组', () => {
  beforeEach(async () => {
    await seed([panel('p1', { script: null }), text('t1')])
    await mount()
  })
  afterEach(() => {
    useWorkspaceStore.getState().clear()
  })

  it('排版里：复制 / 粘贴 / 创建副本都在（对照组）', async () => {
    await openOn('p1')
    expect(item('copy')).not.toBeNull()
    expect(item('paste')).not.toBeNull()
    expect(item('duplicate')).not.toBeNull()
  })

  it('单图编辑里：复制 / 粘贴 / 创建副本照常在（2026-10-21 放开：粘出图 = 第二张，进排版）', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    await openOn('p1')
    expect(menu()).not.toBeNull()
    expect(item('copy')).not.toBeNull()
    expect(item('paste')).not.toBeNull()
    expect(item('duplicate')).not.toBeNull()
  })
})

/**
 * 判据的主语说在前面：这几条问的是**文档里那个对象的类型**变没变、**历史栈**长
 * 了几条，不是「菜单里有没有出现那个词」。菜单出现了但点下去什么都没写进文档，
 * 只看措辞的用例照样绿。
 */
describe('更改为 ›：类型切换', () => {
  beforeEach(async () => {
    await seed([
      shape('s1', { shape: 'rect', cornerRadius: 3 }),
      shape('s2', { shape: 'ellipse' }),
      shape('ln', { shape: 'line' }),
      arrow('a1'),
      text('t1'),
      panel('p1'),
    ])
    await mount()
  })

  /** 打开「更改为 ›」子菜单，返回它的触发项 */
  async function openChangeKind() {
    const sub = item('change-kind')!
    expect(sub.getAttribute('aria-haspopup')).toBe('menu')
    await act(async () => sub.focus())
    await key('ArrowRight', sub)
    return sub
  }

  const kindItems = () =>
    itemKeys()
      .filter((k): k is string => !!k?.startsWith('change-to-'))
      .map((k) => k.slice('change-to-'.length))

  it('形状：子菜单给整个形状族，当前那一种带勾（radio 语义）', async () => {
    await openOn('s1')
    await openChangeKind()
    expect(kindItems()).toEqual(['rect', 'ellipse', 'triangle', 'diamond', 'polygon', 'star', 'brace', 'arc'])
    for (const el of items().filter((e) => e.dataset.quickItem?.startsWith('change-to-'))) {
      expect(el.getAttribute('role')).toBe('menuitemradio')
    }
    expect(item('change-to-rect')?.getAttribute('aria-checked')).toBe('true')
    expect(item('change-to-ellipse')?.getAttribute('aria-checked')).toBe('false')
  })

  it('箭头与直线是同一族：只给这两个（不给矩形）', async () => {
    await openOn('a1')
    await openChangeKind()
    expect(kindItems()).toEqual(['line', 'arrow'])
    expect(item('change-to-arrow')?.getAttribute('aria-checked')).toBe('true')
  })

  it('点「椭圆」：文档里那个对象换了类型、id 与几何不动、圆角没跟过来、一条历史', async () => {
    await openOn('s1')
    await openChangeKind()
    const before = byId<ShapeObject>('s1')
    await click(item('change-to-ellipse'))
    const after = byId<ShapeObject>('s1')
    expect(after.shape).toBe('ellipse')
    expect(after.id).toBe('s1')
    expect({ x: after.x, y: after.y, w: after.w, h: after.h }).toEqual({
      x: before.x,
      y: before.y,
      w: before.w,
      h: before.h,
    })
    expect('cornerRadius' in after).toBe(false)
    expect(past()).toHaveLength(1)
    expect(past()[0].label).toMatchObject({
      key: 'history.switchKind',
      values: { name: '椭圆' },
    })
  })

  it('撤销回到原类型，圆角逐字回来', async () => {
    await openOn('s1')
    await openChangeKind()
    await click(item('change-to-triangle'))
    expect(byId<ShapeObject>('s1').shape).toBe('triangle')
    await act(async () => {
      useDocumentStore.getState().undo()
    })
    const back = byId<ShapeObject>('s1')
    expect(back.shape).toBe('rect')
    expect(back.cornerRadius).toBe(3)
  })

  it('直线 → 箭头：换 type，端型给默认，一条历史', async () => {
    await openOn('ln')
    await openChangeKind()
    await click(item('change-to-arrow'))
    const after = byId<ArrowObject>('ln')
    expect(after.type).toBe('arrow')
    expect(after.headEnd).toBe('triangle')
    expect(past()).toHaveLength(1)
  })

  it('文字 / 面板：整个子菜单不出现', async () => {
    await openOn('t1')
    expect(item('change-kind')).toBeNull()
    await act(async () => useQuickEdit.getState().close())
    await openOn('p1')
    expect(item('change-kind')).toBeNull()
  })

  it('多选同族：给切换，且作用于全部——一条历史', async () => {
    await openOn('s1', ['s1', 's2'])
    expect(menu()?.dataset.quickMenu).toBe('multi')
    await openChangeKind()
    // 取值不一致（矩形 + 椭圆）：一个都不勾
    expect(item('change-to-rect')?.getAttribute('aria-checked')).toBe('false')
    expect(item('change-to-ellipse')?.getAttribute('aria-checked')).toBe('false')
    await click(item('change-to-diamond'))
    expect(byId<ShapeObject>('s1').shape).toBe('diamond')
    expect(byId<ShapeObject>('s2').shape).toBe('diamond')
    expect(past()).toHaveLength(1)
    expect(past()[0].label).toMatchObject({
      key: 'history.switchKindCount',
      values: { count: 2, name: '菱形' },
    })
  })

  it('多选跨族（矩形 + 箭头）：整个子菜单不出现', async () => {
    await openOn('s1', ['s1', 'a1'])
    expect(menu()?.dataset.quickMenu).toBe('multi')
    expect(item('change-kind')).toBeNull()
  })

  it('点中的就是当前类型：不进历史（撤销不该多出一条什么都没干的记录）', async () => {
    await openOn('s2')
    await openChangeKind()
    await click(item('change-to-ellipse'))
    expect(byId<ShapeObject>('s2').shape).toBe('ellipse')
    expect(past()).toHaveLength(0)
  })
})

/* -------------------------------------------------------------------------- */
/*  多选                                                                       */
/* -------------------------------------------------------------------------- */

describe('多选', () => {
  beforeEach(async () => {
    await seed([
      text('t1', { x: 10, y: 100, w: 30 }),
      text('t2', { x: 50, y: 120, w: 20 }),
      text('t3', { x: 90, y: 140, w: 10 }),
      text('g1', { groupId: 'G', x: 200 }),
      text('g2', { groupId: 'G', x: 240 }),
    ])
    await mount()
  })

  it('结构：已选 N 个 · 对齐与分布 > · 等宽 / 等高 · 成组 · 排列属性 ── 副本 / 锁 / 隐藏 / 层级 ── 删除 N 个', async () => {
    await openOn('t2', ['t1', 't2', 't3'])
    expect(menu()?.dataset.quickMenu).toBe('multi')
    expect(menu()?.dataset.quickMenuCount).toBe('3')
    expect(document.querySelector('[data-quick-heading]')?.textContent).toBe('已选 3 个对象')
    expect(itemKeys()).toEqual([
      // 三个都是文字：文字转轮廓（ADR 0189）
      'outline-text',
      'arrange',
      'align-samew',
      'align-sameh',
      'group',
      'open-arrange',
      'copy',
      'copy-as-svg',
      'paste',
      'duplicate',
      'lock',
      'hide',
      'z-order',
      'delete',
    ])
    expect(item('delete')?.textContent).toContain('3')
    expect(item('lock')?.textContent).toContain('3')
    expect(sel()).toEqual(['t1', 't2', 't3'])
  })

  it('对齐与分布子菜单：显示当前参照，六向 + 两分布；点左对齐 = alignSelectedTo（同一条历史标签）', async () => {
    await openOn('t2', ['t1', 't2', 't3'])
    const sub = item('arrange')!
    await act(async () => sub.focus())
    await key('ArrowRight', sub)
    expect(document.querySelector('[data-quick-arrange-ref]')?.getAttribute('data-quick-arrange-ref')).toBe('selection')
    expect(document.querySelector('[data-quick-arrange-ref]')?.textContent).toContain('选区')
    expect(itemKeys().filter((k) => k?.startsWith('align-'))).toEqual([
      'align-samew',
      'align-sameh',
      'align-left',
      'align-hcenter',
      'align-right',
      'align-top',
      'align-vcenter',
      'align-bottom',
      'align-hdist',
      'align-vdist',
    ])
    await click(item('align-left'))
    expect(objs().slice(0, 3).map((o) => o.x)).toEqual([10, 10, 10])
    expect(past()).toHaveLength(1)
    const viaMenu = past()[0].label
    useDocumentStore.getState().commit(literal('挪'), (d) => {
      d.objects[1].x = 70
    })
    useSelectionStore.getState().set(['t1', 't2', 't3'])
    alignSelectedTo('left', 'selection')
    expect(past().at(-1)!.label).toEqual(viaMenu)
  })

  it('参照读 arrangeStore：属性页 / 浮动栏切到「画布」，菜单里当场是「画布」', async () => {
    useArrangeStore.getState().setAlignRef('page')
    await openOn('t2', ['t1', 't2', 't3'])
    const sub = item('arrange')!
    await act(async () => sub.focus())
    await key('ArrowRight', sub)
    expect(document.querySelector('[data-quick-arrange-ref]')?.getAttribute('data-quick-arrange-ref')).toBe('page')
    await click(item('align-right'))
    const pw = useDocumentStore.getState().doc.page.w
    expect(objs().slice(0, 3).map((o) => o.x + o.w)).toEqual([pw, pw, pw])
  })

  it('两个对象：分布 disabled 且带原因；点了不动', async () => {
    await openOn('t2', ['t1', 't2'])
    const sub = item('arrange')!
    await act(async () => sub.focus())
    await key('ArrowRight', sub)
    const h = item('align-hdist')!
    expect(h.getAttribute('aria-disabled')).toBe('true')
    expect(h.textContent).toContain('3')
    expect(item('align-left')?.getAttribute('aria-disabled')).toBeNull()
    await click(h)
    expect(past()).toHaveLength(0)
  })

  it('等宽 / 等高 → 同一个 action', async () => {
    await openOn('t3', ['t1', 't2', 't3'])
    await click(item('align-samew'))
    // 参照是选区：等宽 = 选区包围盒的宽（10 … 100 → 90）
    expect(objs().slice(0, 3).map((o) => o.w)).toEqual([90, 90, 90])
    expect(past()[0].label.key).toBe('history.alignWithRef')
  })

  it('成组 → groupSelected；再右键整组：只有取消成组（不再给成组）', async () => {
    await openOn('t2', ['t1', 't2'])
    await click(item('group'))
    expect(byId('t1').groupId).toBeDefined()
    expect(byId('t1').groupId).toBe(byId('t2').groupId)
    expect(past()[0].label.key).toBe('history.group')
    await openOn('t1', ['t1', 't2'])
    expect(item('group')).toBeNull()
    expect(item('ungroup')).not.toBeNull()
    await click(item('ungroup'))
    expect(byId('t1').groupId).toBeUndefined()
    expect(past().at(-1)!.label.key).toBe('history.ungroup')
  })

  it('混合选区（组 + 散对象）：成组与取消成组都给，不替用户猜', async () => {
    await openOn('t1', ['g1', 'g2', 't1'])
    expect(item('group')).not.toBeNull()
    expect(item('ungroup')).not.toBeNull()
  })

  it('打开排列属性 → 属性页，选区不动', async () => {
    await openOn('t2', ['t1', 't2', 't3'])
    await click(item('open-arrange'))
    expect(useUiStore.getState().rightTab).toBe('properties')
    expect(sel()).toEqual(['t1', 't2', 't3'])
  })

  it('创建副本保留多选与成组语义：副本整组成为新选区、组 id 是新的', async () => {
    await openOn('g1', ['g1', 'g2'])
    await click(item('duplicate'))
    expect(objs()).toHaveLength(7)
    expect(sel()).toHaveLength(2)
    const copies = sel().map((id) => byId(id))
    expect(copies[0].groupId).toBe(copies[1].groupId)
    expect(copies[0].groupId).not.toBe('G')
  })

  it('批量锁定：一条历史；混合时两项都给、文案说清', async () => {
    await openOn('t2', ['t1', 't2', 't3'])
    await click(item('lock'))
    expect(objs().slice(0, 3).every((o) => o.locked)).toBe(true)
    expect(past()).toHaveLength(1)
    expect(past()[0].label).toMatchObject({ key: 'history.lockObjects', values: { count: 3 } })
    expect(sel()).toEqual(['t1', 't2', 't3'])
    // 混合：解锁一个再看
    useDocumentStore.getState().commit(literal('解一个'), (d) => {
      d.objects[0].locked = false
    })
    await openOn('t2', ['t1', 't2', 't3'])
    expect(item('lock')?.textContent).toBe('锁定全部')
    expect(item('unlock')?.textContent).toBe('解锁全部')
    await click(item('unlock'))
    expect(objs().slice(0, 3).every((o) => !o.locked)).toBe(true)
  })

  it('批量隐藏：一条历史、撤销整批回来', async () => {
    await openOn('t2', ['t1', 't2', 't3'])
    await click(item('hide'))
    expect(objs().slice(0, 3).every((o) => o.hidden)).toBe(true)
    expect(past()).toHaveLength(1)
    await act(async () => useDocumentStore.getState().undo())
    expect(objs().slice(0, 3).every((o) => !o.hidden)).toBe(true)
  })

  it('层级动作作用于整个选区（action 语义不变）', async () => {
    await openOn('t1', ['t1', 't2'])
    const sub = item('z-order')!
    await act(async () => sub.focus())
    await key('ArrowRight', sub)
    await click(item('z-top'))
    expect(objs().slice(-2).map((o) => o.id)).toEqual(['t1', 't2'])
  })

  it('删除 N 个 → deleteSelected 作用于整个选区', async () => {
    await openOn('t2', ['t1', 't2', 't3'])
    await click(item('delete'))
    expect(objs().map((o) => o.id)).toEqual(['g1', 'g2'])
    expect(past()[0].label).toMatchObject({ key: 'history.deleteObjects', values: { count: 3 } })
  })
})

/* -------------------------------------------------------------------------- */
/*  键盘 / 关闭 / 无障碍 / 与 ContextBar                                        */
/* -------------------------------------------------------------------------- */

describe('键盘、关闭与无障碍', () => {
  beforeEach(async () => {
    await seed([text('t1'), text('t2')])
    await mount(<ContextBar />)
  })

  it('role=menu + aria-label；每一项是 menuitem；子菜单触发项 aria-haspopup', async () => {
    await openOn('t1')
    const m = menu()!
    expect(m.getAttribute('aria-label')).toBe('对象菜单')
    for (const el of items()) expect(el.getAttribute('role')).toBe('menuitem')
    expect(item('z-order')?.getAttribute('aria-haspopup')).toBe('menu')
  })

  it('打开即拿到焦点；↓ 走到第一项，再 ↓ 到下一项，↑ 回来；Home / End', async () => {
    await openOn('t1')
    expect(menu()!.contains(document.activeElement)).toBe(true)
    await key('ArrowDown', menu())
    expect(document.activeElement).toBe(item('edit-text'))
    await key('ArrowDown')
    expect(document.activeElement).toBe(item('outline-text'))
    await key('ArrowUp')
    expect(document.activeElement).toBe(item('edit-text'))
    await key('End')
    expect(document.activeElement).toBe(item('delete'))
    await key('Home')
    expect(document.activeElement).toBe(item('edit-text'))
  })

  it('Enter 激活聚焦项', async () => {
    await openOn('t1')
    await key('ArrowDown', menu())
    await key('Enter')
    expect(useUiStore.getState().editingTextId).toBe('t1')
    expect(menu()).toBeNull()
  })

  it('子菜单：→ 打开并进入，← 收回；Esc 只关子菜单', async () => {
    await openOn('t1')
    await key('ArrowDown', menu())
    await key('End')
    await key('ArrowUp')
    expect(document.activeElement).toBe(item('z-order'))
    await key('ArrowRight')
    expect(item('z-order')?.getAttribute('aria-expanded')).toBe('true')
    expect(item('z-top')).not.toBeNull()
    await key('ArrowDown', item('z-top')!.parentElement)
    expect([item('z-top'), item('z-up')]).toContain(document.activeElement)
    await key('ArrowLeft')
    expect(item('z-top')).toBeNull()
    expect(document.activeElement).toBe(item('z-order'))
    expect(menu()).not.toBeNull()
  })

  it('子菜单开着时按 Esc：整个菜单关掉（Radix 语义），事件同样不冒到全局、选区不动', async () => {
    await openOn('t1')
    await key('ArrowDown', menu())
    await key('End')
    await key('ArrowUp')
    await key('ArrowRight')
    expect(item('z-top')).not.toBeNull()
    const seen = vi.fn()
    window.addEventListener('keydown', seen)
    await key('Escape')
    window.removeEventListener('keydown', seen)
    expect(menu()).toBeNull()
    expect(seen).not.toHaveBeenCalled()
    expect(sel()).toEqual(['t1'])
  })

  it('Esc 关掉菜单，选区不动，而且不冒到全局快捷键（否则 Esc 会清空选区）', async () => {
    await openOn('t1')
    const seen = vi.fn()
    window.addEventListener('keydown', seen)
    await key('Escape')
    window.removeEventListener('keydown', seen)
    expect(menu()).toBeNull()
    expect(useQuickEdit.getState().target).toBeNull()
    expect(sel()).toEqual(['t1'])
    expect(seen).not.toHaveBeenCalled()
  })

  it('菜单里按字母（首字母跳转）不冒到全局：不会切换绘制工具', async () => {
    await openOn('t1')
    const seen = vi.fn()
    window.addEventListener('keydown', seen)
    await key('r', menu())
    window.removeEventListener('keydown', seen)
    expect(seen).not.toHaveBeenCalled()
    expect(useUiStore.getState().tool).toBe('select')
  })

  it('点菜单外面 → 关掉；事件照常落到画布（在另一个对象上右键直接开它的菜单）', async () => {
    await openOn('t1')
    await act(async () => {
      document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))
    })
    expect(menu()).toBeNull()
    expect(useQuickEdit.getState().target).toBeNull()
    // 同一个「外面」若是另一个对象的右键：新菜单直接开在它上面
    await openOn('t2')
    expect(useQuickEdit.getState().target).toEqual({ kind: 'object', id: 't2' })
    expect(menu()?.querySelector('[data-quick-heading]')?.textContent).toBe('t2')
  })

  it('滚轮 / 窗口失焦 → 关掉（锚点失效了，关掉比跟随更诚实）', async () => {
    await openOn('t1')
    await act(async () => {
      window.dispatchEvent(new WheelEvent('wheel'))
    })
    expect(menu()).toBeNull()
    await openOn('t1')
    await act(async () => {
      window.dispatchEvent(new Event('blur'))
    })
    expect(menu()).toBeNull()
  })

  it('关闭后焦点还给打开前的元素（还活着才还），不落在零尺寸锚上', async () => {
    const btn = document.createElement('button')
    document.body.appendChild(btn)
    btn.focus()
    await openOn('t1')
    expect(document.activeElement).not.toBe(btn)
    await key('Escape')
    expect(document.activeElement).toBe(btn)
  })

  it('菜单开着时 ContextBar 让位，关掉后回来', async () => {
    await act(async () => useSelectionStore.getState().set(['t1']))
    expect(document.querySelector('[data-context-bar]')).not.toBeNull()
    await openOn('t1')
    expect(document.querySelector('[data-context-bar]')).toBeNull()
    await key('Escape')
    expect(document.querySelector('[data-context-bar]')).not.toBeNull()
  })

  it('目标对象被删（撤销 / 外部删除）→ 菜单自己关掉', async () => {
    await openOn('t1')
    await act(async () => {
      useDocumentStore.getState().commit(literal('删'), (d) => {
        d.objects = d.objects.filter((o) => o.id !== 't1')
      })
    })
    expect(menu()).toBeNull()
    expect(useQuickEdit.getState().target).toBeNull()
  })

  it('动作抛异常：菜单照样关掉，异常继续往外抛', async () => {
    await openOn('t1')
    const original = useUiStore.getState().setEditingText
    const spy = vi.fn(() => {
      throw new Error('boom')
    })
    useUiStore.setState({ setEditingText: spy })
    let thrown: unknown = null
    const onError = (e: ErrorEvent) => {
      thrown = e.error
      e.preventDefault()
    }
    window.addEventListener('error', onError)
    try {
      await act(async () => {
        try {
          item('edit-text')!.click()
        } catch (e) {
          thrown = e
        }
      })
    } finally {
      window.removeEventListener('error', onError)
      useUiStore.setState({ setEditingText: original })
    }
    expect(String(thrown)).toContain('boom')
    expect(useQuickEdit.getState().target).toBeNull()
  })
})

/* -------------------------------------------------------------------------- */
/*  图内元素弹层没有回归                                                         */
/* -------------------------------------------------------------------------- */

describe('图内元素的弹层（dialog）外壳不回归', () => {
  beforeEach(async () => {
    await seed([panel('p1', { overrides: [{ gid: 'axes_0.title', prop: 'fontsize', value: 12 }] })])
    const p = byId<PanelObject>('p1')
    const { seedExactRender } = await import('@/test/renderFixtures')
    seedExactRender(p, {
      stem: 'Fig1',
      size_mm: [40, 30],
      elements: [
        {
          gid: 'axes_0.title',
          role: 'title',
          label: '标题',
          group: 'axes',
          bbox: [0.1, 0.1, 0.5, 0.2],
          editable: [
            { prop: 'text', type: 'text', value: 'Hi' },
            { prop: 'visible', type: 'bool', value: true },
          ],
        },
      ],
    } as never)
    await mount()
  })

  const openElement = async () => {
    await act(async () => {
      useQuickEdit.getState().open({ kind: 'element', panelId: 'p1', gid: 'axes_0.title' }, 50, 50)
    })
  }

  it('仍是 role=dialog，含文字输入框，带「恢复此元素修改（1）」', async () => {
    await openElement()
    const dlg = document.querySelector('[role="dialog"]')!
    expect(dlg).not.toBeNull()
    expect(dlg.querySelector('[data-rich-text]')).not.toBeNull()
    expect(document.querySelector('[data-quick-item="reset-element"]')?.textContent).toContain('1')
    await click(document.querySelector<HTMLElement>('[data-quick-item="reset-element"]'))
    expect(byId<PanelObject>('p1').overrides).toEqual([])
    expect(past().at(-1)!.label.key).toBe('element.resetElement')
  })

  it('图内副本（ADR 0207）：「恢复」只清 copy_of 以外的、计数不数 copy_of；「隐藏」换成「删除副本」（摘掉全部修改）', async () => {
    const cg = 'axes_0.copy_abcd1234'
    await seed([
      panel('p1', {
        overrides: [
          { gid: cg, prop: 'copy_of', value: { src: 'axes_0.title', text: 'Hi', at: [0.5, 0.5] } },
          { gid: cg, prop: 'fontsize', value: 12 },
        ],
      }),
    ])
    const { seedExactRender } = await import('@/test/renderFixtures')
    const copyManifest = {
      stem: 'Fig1',
      size_mm: [40, 30],
      elements: [
        {
          gid: cg,
          role: 'title',
          label: '标题 的副本',
          bbox: [0.1, 0.1, 0.5, 0.2],
          editable: [
            { prop: 'text', type: 'text', value: 'Hi' },
            { prop: 'visible', type: 'bool', value: true },
          ],
        },
      ],
    } as never
    seedExactRender(byId<PanelObject>('p1'), copyManifest)
    await act(async () => {
      useQuickEdit.getState().open({ kind: 'element', panelId: 'p1', gid: cg }, 50, 50)
    })
    const reset = document.querySelector<HTMLElement>('[data-quick-item="reset-element"]')!
    expect(reset.textContent).toContain('1')
    expect(reset.textContent).not.toContain('2')
    expect(document.querySelector('[data-quick-item="delete-copy"]')?.textContent).toContain('删除副本')
    expect(document.body.textContent).not.toContain('隐藏此元素')
    await click(reset)
    expect(byId<PanelObject>('p1').overrides.map((o) => [o.gid, o.prop])).toEqual([[cg, 'copy_of']])
    seedExactRender(byId<PanelObject>('p1'), copyManifest) // 渲染回来
    await act(async () => {
      useQuickEdit.getState().open({ kind: 'element', panelId: 'p1', gid: cg }, 50, 50)
    })
    await click(document.querySelector<HTMLElement>('[data-quick-item="delete-copy"]'))
    expect(byId<PanelObject>('p1').overrides).toEqual([])
  })

  it('Select 的 portal 不算点在外面；点别处才关；Esc 关', async () => {
    await openElement()
    const portal = document.createElement('div')
    portal.setAttribute('data-radix-popper-content-wrapper', '')
    document.body.appendChild(portal)
    await act(async () => {
      portal.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))
    })
    expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    // 关闭后弹层带 closed 保活播 pop-out（usePresence 的 exit 一档），播完才卸载
    const gone = async () => {
      expect(document.querySelector('[role="dialog"]')?.getAttribute('data-state')).toBe('closed')
      await act(async () => {
        await new Promise((r) => setTimeout(r, 160))
      })
      expect(document.querySelector('[role="dialog"]')).toBeNull()
    }
    await act(async () => {
      document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))
    })
    await gone()
    await openElement()
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    await gone()
  })
})

describe('图内元素弹层的「选中全部同类」（来信 TVM-CKRH）', () => {
  const title = (gid: string, visible = true) => ({
    gid,
    role: 'title',
    label: '标题',
    group: 'axes',
    bbox: [0.1, 0.1, 0.3, 0.1],
    editable: [
      { prop: 'text', type: 'text', value: gid },
      { prop: 'visible', type: 'bool', value: visible },
    ],
  })
  const seedTitles = async (elements: unknown[], lockedGids: string[] = []) => {
    await seed([panel('p1', { lockedGids })])
    const { seedExactRender } = await import('@/test/renderFixtures')
    seedExactRender(byId<PanelObject>('p1'), { stem: 'Fig1', size_mm: [40, 30], elements } as never)
    await mount()
    await act(async () => {
      useQuickEdit.getState().open({ kind: 'element', panelId: 'p1', gid: 'axes_1.title' }, 50, 50)
    })
  }
  const item = () => document.querySelector<HTMLElement>('[data-quick-item="select-same-kind"]')

  it('同角色、可见、未锁定的一起选中，右键的那个排最后（主选），并打开属性页', async () => {
    await seedTitles(
      [
        title('axes_0.title'),
        title('axes_1.title'),
        title('axes_2.title'),
        title('axes_3.title', false),
        title('axes_4.title'),
        { ...title('axes_0.xlabel'), role: 'axis_label' },
      ],
      ['axes_4.title'],
    )
    expect(item()?.textContent).toContain('3')
    useUiStore.getState().setRightTab('assistant')
    await click(item())
    expect(useUiStore.getState().selectedGids).toEqual(['axes_0.title', 'axes_2.title', 'axes_1.title'])
    expect(useUiStore.getState().rightTab).toBe('properties')
  })

  it('混排进来的画布标注一并放下，属性页才出批量表单（Codex #2150）', async () => {
    await seedTitles([title('axes_0.title'), title('axes_1.title')])
    const note = { id: 'n1', type: 'text', x: 0, y: 0, w: 10, h: 5, text: 'x' }
    await act(async () => {
      useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects: [...s.doc.objects, note as never] } }))
      useSelectionStore.getState().set(['p1', 'n1'])
    })
    await click(item())
    expect(useSelectionStore.getState().ids).toEqual(['p1'])
    expect(useUiStore.getState().selectedGids).toEqual(['axes_0.title', 'axes_1.title'])
  })

  it('这一类已经全选着时不摆这一项', async () => {
    useUiStore.getState().setSelectedGids(['axes_0.title', 'axes_1.title'])
    await seedTitles([title('axes_0.title'), title('axes_1.title')])
    expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    expect(item()).toBeNull()
  })

  it('没有同类时不摆这一项', async () => {
    await seedTitles([title('axes_1.title'), { ...title('axes_0.xlabel'), role: 'axis_label' }])
    expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    expect(item()).toBeNull()
  })
})

/* -------------------------------------------------------------------------- */
/*  同步修改（2026-10-01，设计稿 C5 / C11：原在属性栏「源文件与高级」）            */
/* -------------------------------------------------------------------------- */

describe('「把这些修改用到同脚本的其他图…」', () => {
  const edits = [{ gid: 'axes_0.title', prop: 'text', value: 'A' }]
  const sibs = [asset('Fig1.pdf', { script: 'fig.py' }), asset('Fig2.pdf', { script: 'fig.py' })]
  const setPanels = (panels: PanelInfo[]) => useAssetStore.setState({ panels })

  afterEach(() => setPanels([]))

  it('有图内修改 + 有同脚本兄弟图：出现，排在「恢复图内修改」之后、「全部属性」之前', async () => {
    await seed([panel('p1', { overrides: edits })])
    setPanels(sibs)
    await mount()
    await openOn('p1')
    const keys = itemKeys()
    expect(keys).toContain('sync-overrides')
    expect(keys.indexOf('sync-overrides')).toBe(keys.indexOf('reset-overrides') + 1)
    expect(keys.indexOf('sync-overrides')).toBeLessThan(keys.indexOf('open-inspector'))
    expect(item('sync-overrides')?.textContent).toContain('把这些修改用到同脚本的其他图')
  })

  it('没有同脚本兄弟图：不摆', async () => {
    await seed([panel('p1', { overrides: edits })])
    setPanels([asset('Fig1.pdf', { script: 'fig.py' }), asset('Other.pdf', { script: 'other.py' })])
    await mount()
    await openOn('p1')
    expect(item('sync-overrides')).toBeNull()
  })

  it('这张图没有图内修改：不摆', async () => {
    await seed([panel('p1')])
    setPanels(sibs)
    await mount()
    await openOn('p1')
    expect(item('sync-overrides')).toBeNull()
  })

  it('仅排版的图 / 文字 / 多选：不摆', async () => {
    await seed([panel('lo', { script: null, overrides: edits }), text('t1'), panel('p1', { overrides: edits })])
    setPanels(sibs)
    await mount()
    await openOn('lo')
    expect(item('sync-overrides')).toBeNull()
    await act(async () => useQuickEdit.getState().close())
    await openOn('t1')
    expect(item('sync-overrides')).toBeNull()
    await act(async () => useQuickEdit.getState().close())
    await openOn('p1', ['p1', 't1'])
    expect(item('sync-overrides')).toBeNull()
  })

  it('点它：菜单关掉，打开同步窗口并以这张图出发', async () => {
    await seed([panel('p1', { overrides: edits })])
    setPanels(sibs)
    await mount(<SyncOverridesHost />)
    await openOn('p1')
    await click(item('sync-overrides'))
    expect(menu()).toBeNull()
    expect(document.querySelector('[data-dialog="sync-overrides"]')).not.toBeNull()
    // 只列兄弟图，不含它自己
    const targets = [...document.querySelectorAll<HTMLElement>('[data-sync-target]')].map((e) => e.dataset.syncTarget)
    expect(targets).toEqual(['Fig2.pdf'])
  })
})

describe('快捷编辑里的公式字体跟正文（Codex #1496）', () => {
  beforeEach(async () => {
    await seed([panel('p1')])
    const p = byId<PanelObject>('p1')
    const { seedExactRender } = await import('@/test/renderFixtures')
    seedExactRender(p, {
      stem: 'Fig1',
      size_mm: [40, 30],
      elements: [
        {
          gid: 'axes_0.title',
          role: 'title',
          label: '标题',
          group: 'axes',
          bbox: [0.1, 0.1, 0.5, 0.2],
          editable: [
            { prop: 'text', type: 'text', value: 'Hi' },
            { prop: 'fontfamily', type: 'enum', value: 'serif', options: ['serif', 'sans-serif'] },
            { prop: 'visible', type: 'bool', value: true },
          ],
        },
      ],
    } as never)
    await mount()
  })

  it('选中一字点斜体：字体族与文字一条历史，撤销一次两者都退', async () => {
    await act(async () => {
      useQuickEdit.getState().open({ kind: 'element', panelId: 'p1', gid: 'axes_0.title' }, 50, 50)
    })
    const { richViewOf } = await import('@/components/ui/RichTextField')
    const { TextSelection } = await import('prosemirror-state')
    const box = document.querySelector<HTMLElement>('[role="dialog"] [data-rich-text]')!
    const view = richViewOf(box)!
    await act(async () => {
      view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, 0, 1)))
    })
    const before = past().length
    await act(async () => box.focus())
    await click(document.querySelector<HTMLElement>('[data-rich-pill] [data-rich-action="italic"]'))
    const ov = byId<PanelObject>('p1').overrides
    expect(ov).toContainEqual({ gid: 'axes_0.title', prop: 'fontfamily', value: 'serif' })
    expect(ov.find((o) => o.prop === 'text')?.value).toBe('$\\mathit{H}$i')
    expect(past().length).toBe(before + 1)
    await act(async () => {
      useDocumentStore.getState().undo()
    })
    expect(byId<PanelObject>('p1').overrides).toEqual([])
  })
})
