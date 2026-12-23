/** n7（新手夜跑 12-14～12-21 edit-and-export）：属性页改了字号，浮动工具条要显示同一个已生效的值 */
/**
 * 文字的浮动栏（图内文字 = 审计 T14，画布文字 = 审计 T27，**同一条判据**）：
 *   1. 停靠的属性页开着 → 缩减档（只剩字号 / 加粗 / 斜体）；关着 → 完整档；
 *      narrow 断点下侧栏是覆盖层，那时浮动栏整个让位（既有规则），不在这里量；
 *   2. 落位避让同一张图里别的文字：贴上方会压住标题时不再压上去。
 *
 * jsdom 没有布局：矩形由用例按 gid / 容器直接给（`getBoundingClientRect` 打桩），
 * 工具条自身尺寸打桩到 offsetWidth / offsetHeight——规则本身在 `position.test.ts`
 * 里逐条量过，这里量的是 ContextBar 把障碍物与容器**真的喂进去了**。
 */
import { literal } from '@/i18n'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { MATPLOTLIB_SVG } from '@/lib/__fixtures__/matplotlibSvg'
import type { EditableField, EngineRenderOptions, Manifest, ManifestElement } from '@/lib/api'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { resetPreview, setHistoryMode } from '@/store/svgPreviewStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { ContextBar } from './ContextBar'
import { TextStyleBar } from '@/components/inspector/TextStyleBar'
import { useDocumentStore as useDoc } from '@/store/documentStore'
import { usePanelDisplayManifest } from '@/store/renderStore'

const engineRender = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: (id: string, patches: unknown[], opts?: EngineRenderOptions) =>
    engineRender(id, patches, opts),
}))

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const f = (prop: string, type: EditableField['type'], value: unknown, extra = {}): EditableField =>
  ({ prop, type, value, ...extra }) as EditableField

const textFields = () => [
  f('text', 'text', 'x'),
  f('fontsize', 'number', 9, { min: 3, max: 36, step: 0.5, unit: 'pt' }),
  f('color', 'color', '#000000'),
  f('weight', 'enum', 'normal', { options: ['normal', 'bold'] }),
  f('style', 'enum', 'normal', { options: ['normal', 'italic'] }),
  f('fontfamily', 'enum', 'serif', { options: ['serif', 'sans-serif', 'monospace'] }),
]

const titleEl: ManifestElement = {
  gid: 'axes_0.title',
  role: 'title',
  label: '标题',
  bbox: [0.25, 0.02, 0.5, 0.08],
  draggable: true,
  editable: textFields(),
}
/** 紧贴在标题下方的图例项（`21-legend-entry` 的形状） */
const entryEl: ManifestElement = {
  gid: 'axes_0.legend.texts_0',
  role: 'legend_text',
  label: '图例项',
  bbox: [0.3, 0.16, 0.3, 0.05],
  draggable: false,
  editable: textFields(),
}
const nextEntryEl: ManifestElement = {
  gid: 'axes_0.legend.texts_1',
  role: 'legend_text',
  label: '图例项 2',
  bbox: [0.3, 0.23, 0.3, 0.05],
  draggable: false,
  editable: textFields(),
}

const manifest: Manifest = {
  stem: 'Fig2',
  size_mm: [101.6, 76.2],
  elements: [
    { gid: 'figure', role: 'figure', label: '整图', bbox: [0, 0, 1, 1], editable: [], draggable: false },
    titleEl,
    entryEl,
    nextEntryEl,
  ],
}

const panelOf = (): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    x: 0,
    y: 0,
    w: 101.6,
    h: 76.2,
    fileId: 'Fig2.pdf',
    fileKind: 'pdf',
    nativeW: 101.6,
    nativeH: 76.2,
    script: 'fig2.py',
    overrides: [],
  }) as unknown as PanelObject

const livePanel = (): PanelObject => {
  const p = useDocumentStore.getState().doc.objects.find((o) => o.id === 'p1')
  if (p?.type !== 'panel') throw new Error('测试面板没了')
  return p
}

/* ------------------------------- 假布局 ---------------------------------- */

/** 图的 SVG 容器在窗口里的位置；元素矩形按 manifest 的 bbox 映上去 */
const HOST = { left: 100, top: 300, width: 400, height: 300 }
const BAR = { w: 220, h: 32 }
const rectOf = (el: Element): DOMRect => {
  let box: { left: number; top: number; width: number; height: number } | null = null
  if (el.hasAttribute('data-element-svg')) box = HOST
  else {
    const gid = el.getAttribute('id')
    const m = gid ? manifest.elements.find((e) => e.gid === gid) : null
    if (m) {
      const [bx, by, bw, bh] = m.bbox
      box = {
        left: HOST.left + bx * HOST.width,
        top: HOST.top + by * HOST.height,
        width: bw * HOST.width,
        height: bh * HOST.height,
      }
    }
  }
  const b = box ?? { left: 0, top: 0, width: 0, height: 0 }
  return {
    ...b,
    x: b.left,
    y: b.top,
    right: b.left + b.width,
    bottom: b.top + b.height,
    toJSON: () => b,
  } as DOMRect
}

const originalRect = Element.prototype.getBoundingClientRect
const originalW = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth')
const originalH = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetHeight')

function stubLayout() {
  Element.prototype.getBoundingClientRect = function () {
    return rectOf(this)
  }
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
    configurable: true,
    get() {
      return (this as HTMLElement).hasAttribute('data-context-bar') ? BAR.w : 0
    },
  })
  Object.defineProperty(HTMLElement.prototype, 'offsetHeight', {
    configurable: true,
    get() {
      return (this as HTMLElement).hasAttribute('data-context-bar') ? BAR.h : 0
    },
  })
}
function restoreLayout() {
  Element.prototype.getBoundingClientRect = originalRect
  if (originalW) Object.defineProperty(HTMLElement.prototype, 'offsetWidth', originalW)
  if (originalH) Object.defineProperty(HTMLElement.prototype, 'offsetHeight', originalH)
}

/* --------------------------------- 挂载 ---------------------------------- */

let root: Root

async function mount(ui: Partial<ReturnType<typeof useUiStore.getState>>) {
  useUiStore.setState({
    elementPanelId: 'p1',
    selectedGids: [],
    editingTextId: null,
    cropTargetId: null,
    tool: 'select',
    layout: 'wide',
    leftOpen: false,
    rightOpen: false,
    rightTab: 'properties',
    ...ui,
  })
  const svgHost = document.createElement('div')
  svgHost.setAttribute('data-element-svg', 'p1')
  svgHost.setAttribute('data-object-id', 'p1')
  svgHost.innerHTML = MATPLOTLIB_SVG
  document.body.appendChild(svgHost)
  const mountEl = document.createElement('div')
  document.body.appendChild(mountEl)
  root = createRoot(mountEl)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <ContextBar />
      </TooltipProvider>,
    )
  })
}

async function selectGid(gid: string) {
  await act(async () => {
    useUiStore.setState({ selectedGids: [gid] })
  })
}

const bar = () => document.querySelector<HTMLElement>('[data-context-bar]')

beforeEach(async () => {
  engineRender.mockReset()
  engineRender.mockResolvedValue({ rev: 2, manifest, svg: MATPLOTLIB_SVG, warnings: [] })
  resetPreview()
  setHistoryMode('gesture')
  localStorage.clear()
  document.body.innerHTML = ''
  useSelectionStore.getState().clear()
  useRenderStore.getState().clear()
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_text_bar_compact')
  useDocumentStore.getState().commit(literal('加面板'), (d) => {
    d.objects.push(panelOf())
  })
  useRenderStore.getState().patch(renderKeyOf(livePanel()), {
    fileId: 'Fig2.pdf',
    manifest,
    svg: MATPLOTLIB_SVG,
    rev: 1,
    status: 'ready',
    lastPatches: '[]',
  })
  useRenderStore.setState({ latest: { 'Fig2.pdf': renderKeyOf(livePanel()) } })
  useDocumentStore.setState({ past: [], future: [] })
  stubLayout()
})

afterEach(async () => {
  restoreLayout()
  await act(async () => {
    root?.unmount()
  })
  document.body.innerHTML = ''
  resetPreview()
})



const sizeInput = (scope: Element) =>
  scope.querySelector<HTMLInputElement>('input[data-inspector-prop="sizePt"]') ??
  Array.from(scope.querySelectorAll<HTMLInputElement>('input[inputmode="decimal"]'))[0] ??
  null

function Side() {
  const panel = useDoc((s) => s.doc.objects.find((o) => o.id === 'p1')) as PanelObject
  const m = usePanelDisplayManifest(panel)
  const el = m?.elements.find((e) => e.gid === 'axes_0.title')
  return el ? <TextStyleBar panel={panel} element={el} /> : null
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
const IDLE = 700 // > IDLE_COMMIT_MS（600）

async function typeInto(input: HTMLInputElement, text: string) {
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  await act(async () => {
    set.call(input, text)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const sizeOverride = () => livePanel().overrides.find((o) => o.gid === 'axes_0.title' && o.prop === 'fontsize')?.value

async function mountBoth() {
  await mount({ rightOpen: true, rightTab: 'properties' })
  await selectGid('axes_0.title')
  const side = document.createElement('div')
  document.body.appendChild(side)
  const root2 = createRoot(side)
  await act(async () => {
    root2.render(
      <TooltipProvider>
        <Side />
      </TooltipProvider>,
    )
  })
  const a = sizeInput(side)!
  await act(async () => a.focus())
  return { a, root2 }
}

describe('n7 字号框停笔自动生效', () => {
  it('停笔 0.6 秒后生效：浮动栏与属性页读到同一个已生效的值；回车 / 失焦仍立即提交', async () => {
    const { a, root2 } = await mountBoth()
    expect(sizeInput(bar()!)!.value).toBe('9')
    await typeInto(a, '18')
    // 还没停够：草稿 18，生效值仍是 9
    expect(sizeOverride()).toBeUndefined()
    expect(sizeInput(bar()!)!.value).toBe('9')
    await act(async () => sleep(IDLE))
    expect(sizeOverride()).toBe(18)
    expect(sizeInput(bar()!)!.value).toBe('18')
    expect(a.value).toBe('18')
    await typeInto(a, '20')
    await act(async () => {
      a.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(sizeOverride()).toBe(20)
    expect(sizeInput(bar()!)!.value).toBe('20')
    await act(async () => root2.unmount())
  })

  it('敲到一半的中间值不生效：低于下限的 1 不触发，接着敲成 18 才生效', async () => {
    const { a, root2 } = await mountBoth()
    await typeInto(a, '1') // 字号下限 3
    await act(async () => sleep(IDLE))
    expect(sizeOverride()).toBeUndefined()
    expect(sizeInput(bar()!)!.value).toBe('9')
    await typeInto(a, '18')
    await act(async () => sleep(IDLE))
    expect(sizeOverride()).toBe(18)
    await typeInto(a, '') // 清空 / 非数字也不生效
    await act(async () => sleep(IDLE))
    expect(sizeOverride()).toBe(18)
    await act(async () => root2.unmount())
  })

  it('同一次编辑里连续几次自动生效，撤销只算一步', async () => {
    const { a, root2 } = await mountBoth()
    const before = useDocumentStore.getState().past.length
    await typeInto(a, '12')
    await act(async () => sleep(IDLE))
    await typeInto(a, '18')
    await act(async () => sleep(IDLE))
    await typeInto(a, '24')
    await act(async () => sleep(IDLE))
    expect(sizeOverride()).toBe(24)
    await act(async () => a.blur()) // 失焦收尾这一轮
    expect(useDocumentStore.getState().past.length).toBe(before + 1)
    await act(async () => {
      useDocumentStore.getState().undo()
    })
    expect(sizeOverride()).toBeUndefined()
    await act(async () => root2.unmount())
  })

  it('敲了数字立刻按方向键：框里显示的值就是文档里的值，挂着的旧草稿不再写进去', async () => {
    const { a, root2 } = await mountBoth()
    await typeInto(a, '18')
    await act(async () => {
      a.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
    })
    const shown = a.value
    await act(async () => sleep(IDLE))
    expect(String(sizeOverride())).toBe(shown)
    expect(sizeInput(bar()!)!.value).toBe(shown)
    await act(async () => root2.unmount())
  })

  it('画布文字：连续两次自动生效后撤销一次回到原值（不被 450 ms 的安静计时拆开）', async () => {
    useDocumentStore.getState().commit(literal('加文字'), (d) => {
      d.objects.push({ id: 't1', type: 'text', x: 10, y: 10, w: 40, h: 5, text: 'UI', sizePt: 10 } as never)
    })
    await mount({ elementPanelId: null, rightOpen: true, rightTab: 'properties' })
    const node = document.createElement('div')
    node.setAttribute('data-object-id', 't1')
    document.body.appendChild(node)
    await act(async () => {
      useSelectionStore.getState().set(['t1'])
    })
    const input = sizeInput(bar()!)!
    await act(async () => input.focus())
    const sizeOf = () => (useDocumentStore.getState().doc.objects.find((o) => o.id === 't1') as { sizePt?: number }).sizePt
    await typeInto(input, '12')
    await act(async () => sleep(IDLE))
    expect(sizeOf()).toBe(12)
    await typeInto(input, '18')
    await act(async () => sleep(IDLE))
    expect(sizeOf()).toBe(18)
    await act(async () => input.blur())
    await act(async () => {
      useDocumentStore.getState().undo()
    })
    expect(sizeOf()).toBe(10)
  })

  it('NumberField 自己守界：commitOnIdle 下越界 / 空 / 非数字的草稿不提交，合法值只提交一次', async () => {
    const { NumberField } = await import('@/components/ui/Input')
    const onChange = vi.fn()
    const el = document.createElement('div')
    document.body.appendChild(el)
    const r = createRoot(el)
    await act(async () => r.render(<NumberField value={9} min={3} max={36} commitOnIdle onChange={onChange} />))
    const input = el.querySelector('input')!
    await act(async () => input.focus())
    for (const bad of ['1', '', 'abc', '99']) {
      await typeInto(input, bad)
      await act(async () => sleep(IDLE))
    }
    expect(onChange).not.toHaveBeenCalled()
    await typeInto(input, '18')
    await act(async () => sleep(IDLE))
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith(18)
    await act(async () => r.unmount())
  })

  it('不开 commitOnIdle 的数字框不受影响（几何字段照旧只在回车 / 失焦提交）', async () => {
    const { NumberField } = await import('@/components/ui/Input')
    const onChange = vi.fn()
    const el = document.createElement('div')
    document.body.appendChild(el)
    const r = createRoot(el)
    await act(async () => r.render(<NumberField value={9} onChange={onChange} />))
    const input = el.querySelector('input')!
    await act(async () => input.focus())
    await typeInto(input, '18')
    await act(async () => sleep(IDLE))
    expect(onChange).not.toHaveBeenCalled()
    await act(async () => r.unmount())
  })
})
