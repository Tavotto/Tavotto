/**
 * 刻度任务卡：「刻度在哪、朝哪、要不要次刻度」在同一处完成。
 *
 * 审计 T13 / T25 之后的三条：每组设置只有一处控件（显示边只在示意图上，方向
 * 只有一组分段，恢复只有一个动作）；次刻度关着时从属字段收起；刻度组页分
 * 「刻度 / 文字」两段，X / Y / Z 同一套页、字段名相同，Z 没有的由 manifest 说了算。
 *
 * 要钉住的（修改前全部不成立，见
 * `docs/ux/img/ux-consistency-pass/before/zh-1440-axes-ticks.png`——
 * 子图页只有四边开关，刻度短线固定画在框外，方向与次刻度在别的元素里）：
 *   1. 选中子图即可设方向与次刻度，写到对应轴的 ticks 元素；
 *   2. 上/下边用 X 的设置，左/右边用 Y 的；
 *   3. 示意图真读 direction（in 朝内 / out 朝外 / inout 两侧）；
 *   4. 开次刻度后出现更短的次刻度短线，关掉那条边则主次一起变关闭样式；
 *   5. manifest 没有的字段不出控件；
 *   6. 卡承接掉的字段不在通用列表里重复出现，但逐字段恢复仍在；
 *   7. 从刻度组元素进入是同一套控件（只给它自己那个轴）。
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
import { type PanelObject } from '@/types/document'
import { ElementInspector } from './ElementInspector'
import { tickElementOf, tickHostOf } from './tickAdapter'
import { oldProject } from '@/test/oldProject'

const engineRender = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: (id: string, patches: unknown[], opts?: EngineRenderOptions) =>
    engineRender(id, patches, opts),
}))
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

/* -------------------------------- 测试数据 -------------------------------- */

const f = (prop: string, type: EditableField['type'], value: unknown, extra = {}): EditableField =>
  ({ prop, type, value, ...extra }) as EditableField

/** 与 engine/manifest.py `_axes_fields` 同形的四边开关与网格 */
const axesEl: ManifestElement = {
  gid: 'axes_0',
  role: 'axes',
  label: '子图 1',
  bbox: [0.12, 0.11, 0.77, 0.77],
  draggable: true,
  resizable: true,
  editable: [
    f('ticks_bottom', 'bool', true, { group: '网格与边框' }),
    f('ticks_top', 'bool', false, { group: '网格与边框' }),
    f('ticks_left', 'bool', true, { group: '网格与边框' }),
    f('ticks_right', 'bool', false, { group: '网格与边框' }),
    f('spine_bottom', 'bool', true, { group: '网格与边框' }),
    f('spine_top', 'bool', true, { group: '网格与边框' }),
    f('spine_left', 'bool', true, { group: '网格与边框' }),
    f('spine_right', 'bool', true, { group: '网格与边框' }),
    f('grid_x', 'bool', false, { group: '网格与边框' }),
    f('grid_y', 'bool', false, { group: '网格与边框' }),
  ],
} as unknown as ManifestElement

/** 与 `_tick_fields` 同形 */
const ticksFields = (over: Record<string, unknown> = {}): EditableField[] => [
  f('fontsize', 'number', 8.5, { min: 3, max: 24, step: 0.5, unit: 'pt' }),
  f('color', 'color', '#000000'),
  f('rotation', 'number', 0, { min: -90, max: 90, step: 5, unit: '°' }),
  f('visible', 'bool', true),
  f('direction', 'enum', over.direction ?? 'out', {
    options: ['out', 'in', 'inout'],
    group: '刻度线',
  }),
  f('length', 'number', over.length ?? 3.5, { min: 0, max: 12, step: 0.5, unit: 'pt', group: '刻度线' }),
  f('width', 'number', 0.8, { min: 0.1, max: 3, step: 0.1, unit: 'pt', group: '刻度线' }),
  f('format', 'enum', 'auto', { options: ['auto', 'plain'], group: '刻度线' }),
  f('major_mode', 'enum', 'auto', { options: ['auto', 'step', 'fixed'], group: '刻度定位' }),
  f('minor_visible', 'bool', over.minor_visible ?? false, { group: '刻度定位' }),
  f('minor_mode', 'enum', 'auto', { options: ['auto', 'step'], group: '刻度定位' }),
]

const xTicksEl: ManifestElement = {
  gid: 'axes_0.xticks',
  role: 'ticks',
  label: 'X 刻度文字',
  bbox: [0.12, 0.85, 0.77, 0.05],
  draggable: false,
  editable: ticksFields(),
} as unknown as ManifestElement

const yTicksEl: ManifestElement = {
  gid: 'axes_0.yticks',
  role: 'ticks',
  label: 'Y 刻度文字',
  bbox: [0.05, 0.11, 0.06, 0.77],
  draggable: false,
  editable: ticksFields(),
} as unknown as ManifestElement

const makeManifest = (x = xTicksEl, y = yTicksEl): Manifest =>
  ({
    rev: 1,
    size_mm: [101.6, 76.2],
    elements: [axesEl, x, y],
  }) as unknown as Manifest

let manifest = makeManifest()

const panelOf = (): PanelObject =>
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
    overrides: [],
  }) as unknown as PanelObject

const livePanel = (): PanelObject => {
  const p = useDocumentStore.getState().doc.objects.find((o) => o.id === 'p1')
  if (p?.type !== 'panel') throw new Error('测试面板没了')
  return p
}
const overrideOf = (gid: string, prop: string) =>
  livePanel().overrides.find((o) => o.gid === gid && o.prop === prop)?.value

/* --------------------------------- 挂载 ---------------------------------- */

let root: Root
let host: HTMLDivElement

function Harness() {
  const panel = useDocumentStore((s) => s.doc.objects.find((o) => o.id === 'p1')) as PanelObject
  return (
    <TooltipProvider>
      <ElementInspector panel={panel} />
    </TooltipProvider>
  )
}

async function mount(gid: string) {
  useUiStore.setState({ elementPanelId: 'p1', selectedGids: [gid] })
  host = document.createElement('div')
  document.body.appendChild(host)
  const svgHost = document.createElement('div')
  svgHost.setAttribute('data-element-svg', 'p1')
  svgHost.innerHTML = MATPLOTLIB_SVG
  document.body.appendChild(svgHost)
  root = createRoot(host)
  await act(async () => {
    root.render(<Harness />)
  })
}

const textOf = () => host.textContent ?? ''
const buttons = () => Array.from(host.querySelectorAll('button'))
const byAria = (name: string) => buttons().find((b) => b.getAttribute('aria-label') === name)
const radios = () => buttons().filter((b) => b.getAttribute('role') === 'radio')
/** 「X 刻度 / Y 刻度」是看哪一条轴的页——页签（role=tab），不是取值（radio） */
const tabs = () => buttons().filter((b) => b.getAttribute('role') === 'tab')
/** 方向档位按可达名找（图标按钮的 aria-label，不是 tooltip） */
const DIR_NAME = { in: '朝内', out: '朝外', inout: '内外' } as const
const dirBtn = (dir: keyof typeof DIR_NAME) => byAria(DIR_NAME[dir])!
/** 展开「更多」折叠区 */
async function openMore() {
  const btn = buttons().find((b) => b.textContent?.trim().split(', ')[0] === '更多')
  if (btn && btn.getAttribute('aria-expanded') !== 'true') {
    await act(async () => {
      btn.click()
    })
  }
}
/** 摘要行（刻度放在哪 / 小刻度 / 数字格式 / 字体和颜色，2026-10-01 设计稿 A5）默认收起；要量里面的控件先点开 */
const foldBtn = (id: string) => host.querySelector<HTMLButtonElement>(`[data-fold="${id}"] > button`)
async function openFold(id: string) {
  const btn = foldBtn(id)
  if (btn && btn.getAttribute('aria-expanded') !== 'true') {
    await act(async () => {
      btn.click()
    })
  }
}
async function openAllFolds() {
  for (const id of ['placement', 'minor', 'numformat', 'fontcolor']) await openFold(id)
}
/** 某个行标签在整页出现几次（只数叶子 span，labeledWithState 是两层嵌套） */
const countLabel = (text: string) =>
  Array.from(host.querySelectorAll('span')).filter(
    (s) => s.textContent?.trim() === text && s.children.length === 0,
  ).length
const majorPath = (side: string) =>
  host.querySelector(`[data-tick-major="${side}"]`) as SVGPathElement | null
const minorPath = (side: string) =>
  host.querySelector(`[data-tick-minor="${side}"]`) as SVGPathElement | null

beforeEach(async () => {
  manifest = makeManifest()
  engineRender.mockReset()
  engineRender.mockResolvedValue({ rev: 2, manifest, svg: MATPLOTLIB_SVG, warnings: [] })
  resetPreview()
  setHistoryMode('gesture')
  localStorage.clear()
  document.body.innerHTML = ''
  useSelectionStore.getState().clear()
  useRenderStore.getState().clear()
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_ticks')
  useDocumentStore.getState().commit(literal('加面板'), (d) => {
    d.objects.push(panelOf())
  })
  useRenderStore.getState().patch(renderKeyOf(panelOf()), {
    fileId: 'Fig1.pdf',
    manifest,
    svg: MATPLOTLIB_SVG,
    rev: 1,
    status: 'ready',
    lastPatches: '[]',
  })
  useRenderStore.setState({ latest: { 'Fig1.pdf': renderKeyOf(panelOf()) } })
  useDocumentStore.setState({ past: [], future: [] })
})

afterEach(async () => {
  await act(async () => {
    root?.unmount()
  })
  resetPreview()
  useUiStore.setState({ selectedGids: [] })
})

/* --------------------------------- 宿主映射 ------------------------------- */

describe('刻度宿主映射', () => {
  it('子图 gid → 该轴的刻度元素', () => {
    expect(tickElementOf(manifest, 'axes_0', 'x')?.gid).toBe('axes_0.xticks')
    expect(tickElementOf(manifest, 'axes_0', 'y')?.gid).toBe('axes_0.yticks')
    expect(tickElementOf(manifest, 'axes_9', 'x')).toBeUndefined()
  })

  it('刻度元素 gid → 轴与宿主子图', () => {
    expect(tickHostOf(xTicksEl)).toEqual({ axesGid: 'axes_0', axis: 'x' })
    expect(tickHostOf({ gid: 'axes_1.zticks', role: 'ticks' })).toEqual({ axesGid: 'axes_1', axis: 'z' })
    expect(tickHostOf({ gid: 'axes_0.title', role: 'title' })).toBeNull()
  })

  it('原生刻度组使用共用的小刻度控件，编辑写到选中的轴侧', async () => {
    const left: ManifestElement = {
      ...yTicksEl,
      gid: 'axis.y.left.ticks',
      tick_host: { axes_gid: 'axes_0', axis: 'y' },
      editable: [
        f('fontsize', 'number', 8.5, { unit: 'pt' }),
        f('minor_visible', 'bool', false),
        f('minor_mode', 'enum', 'auto', { options: ['auto', 'step'] }),
      ],
    }
    const right = { ...left, gid: 'axis.y.right.ticks' }
    manifest = { ...manifest, elements: [axesEl, left, right] }
    expect(tickElementOf(manifest, 'axes_0', 'y')).toBeUndefined()
    useRenderStore.getState().patch(renderKeyOf(panelOf()), { manifest })
    engineRender.mockResolvedValue({ rev: 2, manifest, svg: MATPLOTLIB_SVG, warnings: [] })
    await mount(right.gid)
    await openFold('minor')
    const control = byAria('Y 轴的次刻度')!
    expect(control.getAttribute('aria-checked')).toBe('false')
    await act(async () => control.click())
    const panel = useDocumentStore.getState().doc.objects.find((o) => o.id === 'p1')
    expect(panel).toMatchObject({ overrides: [{ gid: right.gid, prop: 'minor_visible', value: true }] })
  })
})

/* ------------------------------ 子图页的刻度卡 ---------------------------- */

describe('选中子图即可配置刻度', () => {
  it('首屏有 X/Y 切换、次刻度、方向、长度、宽度——不需要理解元素树', async () => {
    await mount('axes_0')
    expect(textOf()).toContain('X 刻度')
    expect(textOf()).toContain('Y 刻度')
    expect(textOf()).toContain('次刻度')
    expect(textOf()).toContain('方向')
    expect(textOf()).toContain('长度')
    expect(textOf()).toContain('宽度')
  })

  it('四边点按仍在（现有操作不退化）', async () => {
    await mount('axes_0')
    for (const p of ['底部刻度', '顶部刻度', '左侧刻度', '右侧刻度']) {
      // 可达名由 propLabel 给；这里只断言四个刻度开关与四个边框开关都还在
      void p
    }
    const switches = Array.from(host.querySelectorAll('[role="switch"]'))
    expect(switches.length).toBeGreaterThanOrEqual(10) // 4 ticks + 4 spines + 2 grid
  })

  it('默认显示 X 轴的设置；切到 Y 后写到 yticks', async () => {
    await mount('axes_0')
    // X（默认）：把方向切成朝内
    await act(async () => {
      dirBtn('in').click()
    })
    expect(overrideOf('axes_0.xticks', 'direction')).toBe('in')
    expect(overrideOf('axes_0.yticks', 'direction')).toBeUndefined()

    // 切到 Y 刻度
    const yTab = tabs().find((b) => b.textContent?.includes('Y 刻度'))!
    await act(async () => {
      yTab.click()
    })
    await act(async () => {
      dirBtn('inout').click()
    })
    expect(overrideOf('axes_0.yticks', 'direction')).toBe('inout')
    expect(overrideOf('axes_0.xticks', 'direction')).toBe('in')
  })

  it('三档方向写的是 manifest 声明的真实值', async () => {
    await mount('axes_0')
    for (const [tip, value] of [
      ['in', 'in'],
      ['inout', 'inout'],
      ['out', 'out'],
    ] as const) {
      await act(async () => {
        dirBtn(tip).click()
      })
      expect(overrideOf('axes_0.xticks', 'direction')).toBe(value)
    }
  })

  it('次刻度开关写 minor_visible，不造 major_visible', async () => {
    await mount('axes_0')
    const toggle = byAria('X 轴的次刻度')!
    expect(toggle).toBeTruthy()
    await act(async () => {
      toggle.click()
    })
    expect(overrideOf('axes_0.xticks', 'minor_visible')).toBe(true)
    // 引擎没有 major_visible，界面也不该冒出一个
    expect(livePanel().overrides.some((o) => o.prop === 'major_visible')).toBe(false)
  })

  /**
   * 2026-09-15 全面打磨 E6（T13 定过同一件事）：开关旁常驻的「只要主刻度 /
   * 主刻度 + 次刻度」删掉——行标签写着「次刻度」、开关自己就是开与关，那句话
   * 把同一件事说第三遍。判据两半：① 两种措辞都不在页面上；② 开关还在（只删
   * 说明，不删控件）。
   */
  it('次刻度开关旁不再常驻一句「开着 / 关着」的说明（E6）', async () => {
    await mount('axes_0')
    const row = host.querySelector('[data-prop="minor_visible"]')!
    expect(row.querySelector('[role="switch"]'), '开关不该跟着说明一起消失').toBeTruthy()
    for (const word of ['只要主刻度', '主刻度 + 次刻度']) {
      expect(host.textContent ?? '').not.toContain(word)
    }
  })
})

/* ------------------------------ 示意图读真实状态 -------------------------- */

describe('状态图反映真实刻度形态（内 / 外两带各是一个开关）', () => {
  const dOf = (el: Element | null) => el?.getAttribute('d') ?? ''
  const half = (side: string, dir: 'in' | 'out') =>
    host.querySelector(`[data-tick-major="${side}"][data-tick-half="${dir}"]`)
  const zone = (side: string, zone: 'inner' | 'outer') =>
    host.querySelector(`[data-tick-zone="${side}:${zone}"]`) as SVGGElement | null

  it('out：只有框外那一半是实线；in：只有框里那一半；inout：两半都实', async () => {
    await mount('axes_0')
    // 底边（X）：框外 = 从 y=122 往下到 130；框里 = 往上到 114
    expect(half('bottom', 'out')?.getAttribute('data-tick-on')).toBe('true')
    expect(half('bottom', 'in')?.getAttribute('data-tick-on')).toBe('false')
    expect(dOf(half('bottom', 'out'))).toContain('L74 130')
    expect(dOf(half('bottom', 'in'))).toContain('L74 114')
    expect(zone('bottom', 'outer')?.getAttribute('aria-checked')).toBe('true')
    expect(zone('bottom', 'inner')?.getAttribute('aria-checked')).toBe('false')

    await act(async () => {
      dirBtn('in').click()
    })
    expect(half('bottom', 'in')?.getAttribute('data-tick-on')).toBe('true')
    expect(half('bottom', 'out')?.getAttribute('data-tick-on')).toBe('false')

    await act(async () => {
      dirBtn('inout').click()
    })
    expect(half('bottom', 'in')?.getAttribute('data-tick-on')).toBe('true')
    expect(half('bottom', 'out')?.getAttribute('data-tick-on')).toBe('true')
  })

  it('内侧带的命中矩形在框里、外侧带在框外（命中区与视觉语义一致，四边都查）', async () => {
    await mount('axes_0')
    // 与 TickAndSpineDiagram 的 BOX 同一份数：x 38..182，y 22..122
    const box = { x0: 38, x1: 182, y0: 22, y1: 122 }
    const rectOf = (side: string, z: 'inner' | 'outer') => {
      // 命中区是带 fill="transparent" 的那个矩形；前面那个是悬停底（不吃指针），量它量错主语
      const r = zone(side, z)!.querySelector('rect[fill="transparent"]')!
      const x = Number(r.getAttribute('x'))
      const y = Number(r.getAttribute('y'))
      return { x0: x, y0: y, x1: x + Number(r.getAttribute('width')), y1: y + Number(r.getAttribute('height')) }
    }
    expect(rectOf('bottom', 'inner').y1).toBeLessThanOrEqual(box.y1)
    expect(rectOf('bottom', 'outer').y0).toBeGreaterThanOrEqual(box.y1)
    expect(rectOf('top', 'inner').y0).toBeGreaterThanOrEqual(box.y0)
    expect(rectOf('top', 'outer').y1).toBeLessThanOrEqual(box.y0)
    expect(rectOf('left', 'inner').x0).toBeGreaterThanOrEqual(box.x0)
    expect(rectOf('left', 'outer').x1).toBeLessThanOrEqual(box.x0)
    expect(rectOf('right', 'inner').x1).toBeLessThanOrEqual(box.x1)
    expect(rectOf('right', 'outer').x0).toBeGreaterThanOrEqual(box.x1)
    // 两带之间留着中性带（边线本身是边框开关），不紧贴
    expect(rectOf('bottom', 'inner').y1).toBeLessThan(box.y1)
    expect(rectOf('bottom', 'outer').y0).toBeGreaterThan(box.y1)
  })

  it('刻度朝内时点框里那一带即可控制（不再要求点框外）', async () => {
    await mount('axes_0')
    await act(async () => {
      dirBtn('in').click()
    })
    // 现在下边只有向内刻度：点框里那一带 = 关掉它 = 这一边没有刻度了
    await act(async () => {
      zone('bottom', 'inner')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(overrideOf('axes_0', 'ticks_bottom')).toBe(false)
    expect(overrideOf('axes_0.xticks', 'direction')).toBe('in') // 方向没动
    // 再点框外那一带：这一边重新打开，方向里加上向外——in + out = inout
    await act(async () => {
      zone('bottom', 'outer')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(overrideOf('axes_0', 'ticks_bottom')).toBe(true)
    expect(overrideOf('axes_0.xticks', 'direction')).toBe('inout')
  })

  it('两带各自开关：先加向内成 inout，再去掉向外成 in', async () => {
    await mount('axes_0')
    await act(async () => {
      zone('bottom', 'inner')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(overrideOf('axes_0.xticks', 'direction')).toBe('inout')
    await act(async () => {
      zone('bottom', 'outer')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(overrideOf('axes_0.xticks', 'direction')).toBe('in')
    expect(overrideOf('axes_0', 'ticks_bottom')).toBeUndefined()
  })

  it('一次点击 = 一条历史（方向 + 显隐两条 override 同一次 commit）', async () => {
    await mount('axes_0')
    // 上边默认隐藏、轴朝外：点上边框里那一带 = 打开上边 + 方向加向内（inout）
    const before = useDocumentStore.getState().past.length
    await act(async () => {
      zone('top', 'inner')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(overrideOf('axes_0', 'ticks_top')).toBe(true)
    expect(overrideOf('axes_0.xticks', 'direction')).toBe('inout')
    expect(useDocumentStore.getState().past.length).toBe(before + 1)
    await act(async () => {
      useDocumentStore.getState().undo()
    })
    expect(overrideOf('axes_0', 'ticks_top')).toBeUndefined()
    expect(overrideOf('axes_0.xticks', 'direction')).toBeUndefined()
  })

  it('方向是整条轴的：连带改到的另一边要点名', async () => {
    await mount('axes_0')
    // 上边隐藏：动下边的方向不牵连任何人
    expect(zone('bottom', 'inner')?.getAttribute('data-tick-coupled')).toBeNull()
    await act(async () => {
      zone('top', 'inner')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    // 上下都可见了（inout）：去掉下边的向内 = 方向改 out，上边跟着只剩向外
    expect(zone('bottom', 'inner')?.getAttribute('data-tick-coupled')).toBe('top')
    // 关掉下边的向外则只是隐藏下边（方向不动）：不牵连
    await act(async () => {
      zone('bottom', 'inner')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(overrideOf('axes_0.xticks', 'direction')).toBe('out')
    expect(zone('bottom', 'outer')?.getAttribute('data-tick-coupled')).toBeNull()
  })

  it('X 与 Y 各自的方向互不影响', async () => {
    await mount('axes_0')
    await act(async () => {
      dirBtn('in').click()
    })
    const yTab = tabs().find((b) => b.textContent?.includes('Y 刻度'))!
    await act(async () => {
      yTab.click()
    })
    await act(async () => {
      dirBtn('inout').click()
    })
    expect(half('bottom', 'in')?.getAttribute('data-tick-on')).toBe('true')
    expect(half('bottom', 'out')?.getAttribute('data-tick-on')).toBe('false')
    expect(half('left', 'in')?.getAttribute('data-tick-on')).toBe('true')
    expect(half('left', 'out')?.getAttribute('data-tick-on')).toBe('true')
  })

  it('次刻度关着时没有次刻度短线；打开后出现在开着的那一半，且明显更短', async () => {
    await mount('axes_0')
    expect(minorPath('bottom')).toBeNull()
    await act(async () => {
      byAria('X 轴的次刻度')!.click()
    })
    const minor = minorPath('bottom')
    expect(minor).toBeTruthy()
    expect(minor?.getAttribute('data-tick-half')).toBe('out')
    // 主刻度 8、次刻度 4：从边线 122 出发，主到 130、次到 126
    expect(dOf(minor)).toContain('L56 126')
    expect(dOf(half('bottom', 'out'))).toContain('L74 130')
    // 只影响 X：左边（Y）不该冒出次刻度
    expect(minorPath('left')).toBeNull()
  })

  it('关掉某一边后，该边两带都是关闭样式（虚线），主次刻度都不画实线', async () => {
    await mount('axes_0')
    await act(async () => {
      byAria('X 轴的次刻度')!.click()
    })
    // 上边默认关：两半都虚线，没有次刻度
    expect(half('top', 'out')?.getAttribute('stroke-dasharray')).toBe('2 2')
    expect(half('top', 'in')?.getAttribute('stroke-dasharray')).toBe('2 2')
    expect(minorPath('top')).toBeNull()
    // 下边是开的（朝外）：框外那一半实线 + 次刻度在
    expect(half('bottom', 'out')?.getAttribute('stroke-dasharray')).toBeNull()
    expect(minorPath('bottom')?.getAttribute('stroke-dasharray')).toBeNull()
  })
})

/* ------------------------------ 属性页的精确控制 -------------------------- */

describe('刻度卡的方向四档与显示边', () => {
  it('「隐藏」= 这条轴两边都不显示刻度线，方向不动；选回一个方向即回到脚本的边', async () => {
    await mount('axes_0')
    await act(async () => {
      byAria('隐藏')!.click()
    })
    expect(overrideOf('axes_0', 'ticks_bottom')).toBe(false)
    expect(overrideOf('axes_0', 'ticks_top')).toBe(false)
    expect(overrideOf('axes_0.xticks', 'direction')).toBeUndefined()
    // 左右（Y）不受牵连
    expect(overrideOf('axes_0', 'ticks_left')).toBeUndefined()
    expect(byAria('隐藏')!.getAttribute('aria-checked')).toBe('true')
    await act(async () => {
      byAria('朝内')!.click()
    })
    expect(overrideOf('axes_0.xticks', 'direction')).toBe('in')
    expect(overrideOf('axes_0', 'ticks_bottom')).toBeUndefined() // 回到脚本：下边开
    expect(overrideOf('axes_0', 'ticks_top')).toBeUndefined()
  })

  it('两边都用示意图关掉后，方向档显示为「隐藏」（派生态，不是第四个真值）', async () => {
    await mount('axes_0')
    const outer = host.querySelector('[data-tick-zone="bottom:outer"]') as SVGGElement
    await act(async () => {
      outer.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(overrideOf('axes_0', 'ticks_bottom')).toBe(false)
    expect(byAria('隐藏')!.getAttribute('aria-checked')).toBe('true')
    expect(livePanel().overrides.some((o) => o.value === 'hidden')).toBe(false)
  })

  it('「在哪几条边显示」只在示意图上一处：卡里没有第二排开关，示意图的带键盘可切', async () => {
    await mount('axes_0')
    // 以前这里有一排「上边 / 下边」Toggle，与示意图的内 / 外两带重复表达同一组设置
    expect(byAria('上边刻度线')).toBeUndefined()
    expect(host.querySelectorAll('[role="group"][aria-label="在哪几条边显示刻度线"]')).toHaveLength(0)
    const outer = host.querySelector('[data-tick-zone="top:outer"]') as SVGGElement
    expect(outer.getAttribute('aria-checked')).toBe('false')
    await act(async () => {
      outer.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(overrideOf('axes_0', 'ticks_top')).toBe(true)
    expect(
      (host.querySelector('[data-tick-zone="top:outer"]') as SVGGElement).getAttribute('aria-checked'),
    ).toBe('true')
  })

  it('改过的边在示意图上标出，恢复只有一个动作：一次把示意图承接的修改全部回到脚本', async () => {
    await mount('axes_0')
    const outer = host.querySelector('[data-tick-zone="top:outer"]') as SVGGElement
    await act(async () => {
      outer.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(overrideOf('axes_0', 'ticks_top')).toBe(true)
    expect(
      (host.querySelector('[data-tick-zone="top:outer"]') as SVGGElement).getAttribute('data-tick-modified'),
    ).toBe('true')
    // 没有逐边的「上边刻度线 ×」chip
    expect(byAria('恢复上边刻度线到脚本')).toBeUndefined()
    const reset = host.querySelector('[data-tick-reset-all]') as HTMLButtonElement
    expect(reset).toBeTruthy()
    const before = useDocumentStore.getState().past.length
    await act(async () => {
      reset.click()
    })
    expect(overrideOf('axes_0', 'ticks_top')).toBeUndefined()
    expect(useDocumentStore.getState().past.length).toBe(before + 1)
    expect(host.querySelector('[data-tick-reset-all]')).toBeNull()
  })

  it('次刻度长度 / 宽度是自己的字段，写 minor_length / minor_width', async () => {
    manifest = makeManifest(
      { ...xTicksEl, editable: [...ticksFields(), f('minor_length', 'number', 2, { min: 0, max: 12, step: 0.5, unit: 'pt' }), f('minor_width', 'number', 0.6, { min: 0.1, max: 3, step: 0.1, unit: 'pt' })] } as ManifestElement,
      yTicksEl,
    )
    useRenderStore.getState().patch(renderKeyOf(panelOf()), { manifest })
    // 开次刻度会触发一次渲染：mock 得回**这份**manifest，否则渲染回来的
    // 又是没有 minor_length 字段的那份，行就消失了（fixture 与被测代码无关）
    engineRender.mockResolvedValue({ rev: 2, manifest, svg: MATPLOTLIB_SVG, warnings: [] })
    await mount('axes_0')
    // 次刻度关着：它的长度 / 宽度收起（写了看不见）
    expect(host.querySelector('input[data-inspector-prop="minor_length"]')).toBeNull()
    expect(host.querySelector('input[data-inspector-prop="minor_width"]')).toBeNull()
    await act(async () => {
      byAria('X 轴的次刻度')!.click()
    })
    const input = host.querySelector(
      'input[data-inspector-prop="minor_length"]',
    ) as HTMLInputElement
    expect(input).toBeTruthy()
    expect(host.querySelector('input[data-inspector-prop="minor_width"]')).toBeTruthy()
    await act(async () => {
      input.focus()
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(input, '4')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(overrideOf('axes_0.xticks', 'minor_length')).toBe(4)
    expect(overrideOf('axes_0.xticks', 'length')).toBeUndefined()
  })

  it('方向字段带 data-prop 锚点：问题面板能定位到它', async () => {
    await mount('axes_0.xticks')
    const anchor = host.querySelector('[data-prop="direction"]')
    expect(anchor).toBeTruthy()
    expect(anchor?.getAttribute('data-gid')).toBe('axes_0.xticks')
    expect(anchor?.querySelector('[role="radiogroup"]')).toBeTruthy()
  })
})

/* ------------------------------- 能力边界 -------------------------------- */

describe('manifest 是能力权威', () => {
  it('没有 direction 字段（3D 轴）就不出方向控件', async () => {
    const noDir: ManifestElement = {
      ...xTicksEl,
      editable: ticksFields().filter((x) => x.prop !== 'direction'),
    }
    manifest = makeManifest(noDir, { ...yTicksEl, editable: ticksFields().filter((x) => x.prop !== 'direction') })
    useRenderStore.getState().patch(renderKeyOf(panelOf()), {
      fileId: 'Fig1.pdf', manifest, svg: MATPLOTLIB_SVG, rev: 1, status: 'ready', lastPatches: '[]',
    })
    await mount('axes_0')
    expect(textOf()).not.toContain('方向')
    // 次刻度还在（它是另一条能力）
    expect(textOf()).toContain('次刻度')
    // 没有 direction 时示意图按 matplotlib 默认 out 画
    expect(majorPath('bottom')?.getAttribute('data-tick-direction')).toBe('out')
  })

  it('刻度元素整个不存在时只剩状态图，不崩', async () => {
    manifest = { ...makeManifest(), elements: [axesEl] } as unknown as Manifest
    useRenderStore.getState().patch(renderKeyOf(panelOf()), {
      fileId: 'Fig1.pdf', manifest, svg: MATPLOTLIB_SVG, rev: 1, status: 'ready', lastPatches: '[]',
    })
    await mount('axes_0')
    expect(majorPath('bottom')).toBeTruthy()
    expect(textOf()).not.toContain('次刻度')
  })
})

/* ------------------------- 从刻度组元素进入同一套控件 ---------------------- */

describe('刻度组元素页', () => {
  it('有字重与字形的刻度组复用文字样式行，两项只写入选中的轴侧', async () => {
    const ticks = {
      ...xTicksEl,
      gid: 'axis.x.bottom.ticks',
      tick_host: { axes_gid: 'axes_0', axis: 'x' } as const,
      editable: [
        ...xTicksEl.editable,
        f('weight', 'enum', 'normal', { options: ['normal', 'bold'] }),
        f('style', 'enum', 'normal', { options: ['normal', 'italic'] }),
      ],
    }
    manifest = makeManifest(ticks)
    useRenderStore.getState().patch(renderKeyOf(panelOf()), { manifest })
    engineRender.mockResolvedValue({ rev: 2, manifest, svg: MATPLOTLIB_SVG, warnings: [] })
    await mount(ticks.gid)
    const labels = host.querySelector('[data-tick-section="labels"]')!
    const bold = labels.querySelector<HTMLButtonElement>('[data-prop="weight"] button[aria-pressed]')!
    const italic = labels.querySelector<HTMLButtonElement>('[data-prop="style"] button[aria-pressed]')!
    await act(async () => bold.click())
    await act(async () => italic.click())
    expect(overrideOf(ticks.gid, 'weight')).toBe('bold')
    expect(overrideOf(ticks.gid, 'style')).toBe('italic')
    expect(overrideOf(yTicksEl.gid, 'weight')).toBeUndefined()
  })

  it('只给它自己那个轴，不出 X/Y 切换', async () => {
    await mount('axes_0.xticks')
    expect(textOf()).toContain('方向')
    // 次刻度收在摘要行「小刻度」里：默认收着，点开才有开关
    expect(foldBtn('minor')).toBeTruthy()
    expect(textOf()).not.toContain('次刻度')
    await openFold('minor')
    expect(textOf()).toContain('次刻度')
    // 没有「Y 刻度」这个切换项——切过去会写到另一个元素
    expect(tabs().some((b) => b.textContent?.includes('Y 刻度'))).toBe(false)
  })

  it('写的是选中的那个刻度元素', async () => {
    await mount('axes_0.yticks')
    await act(async () => {
      dirBtn('in').click()
    })
    expect(overrideOf('axes_0.yticks', 'direction')).toBe('in')
    expect(overrideOf('axes_0.xticks', 'direction')).toBeUndefined()
  })

  it('被卡承接的字段不在通用列表里重复出现（连「更多」展开后也不重复）', async () => {
    await mount('axes_0.xticks')
    expect(host.querySelectorAll('[role="radiogroup"][aria-label="方向"]')).toHaveLength(1)
    // **必须展开「更多」再查一遍**：direction / length / width / minor_visible
    // 本来就住在折叠区里，只查首屏的话即使 consumed 完全失效也照样绿（空门禁）
    await openMore()
    await openAllFolds()
    expect(host.querySelectorAll('[role="radiogroup"][aria-label="方向"]')).toHaveLength(1)
    expect(host.querySelectorAll('[role="combobox"][aria-label="方向"]')).toHaveLength(0)
    expect(host.querySelectorAll('[role="switch"][aria-label="X 轴的次刻度"]')).toHaveLength(1)
    expect(countLabel('次刻度')).toBe(1)
    expect(countLabel('长度')).toBe(1)
    expect(countLabel('宽度')).toBe(1)
  })

  it('没被承接的能力仍然可达：主刻度方式在摘要行「刻度放在哪」；次刻度方式随次刻度开关条件出现', async () => {
    await mount('axes_0.xticks')
    await openFold('placement')
    await openFold('minor')
    expect(foldBtn('placement')!.parentElement!.textContent).toContain('主刻度方式')
    // 次刻度关着：方式 / 格式收起
    expect(textOf()).not.toContain('次刻度方式')
    await act(async () => {
      byAria('X 轴的次刻度')!.click()
    })
    expect(foldBtn('minor')!.parentElement!.textContent).toContain('次刻度方式')
  })

  it('页面分「刻度线 / 刻度数字」两段 + 一组摘要行；字号在数字段，颜色在摘要行，方向 / 长度在刻度线段', async () => {
    await mount('axes_0.yticks')
    const sections = Array.from(host.querySelectorAll('[data-tick-section]')).map((s) =>
      s.getAttribute('data-tick-section'),
    )
    expect(sections).toEqual(['marks', 'labels'])
    // 分段名（2026-10-01 用户拍板）：刻度线 / 刻度数字
    expect(host.querySelector('[data-tick-section="marks"] h3, [data-tick-section="marks"] p')?.textContent).toBe('刻度线')
    expect(host.querySelector('[data-tick-section="labels"] h3, [data-tick-section="labels"] p')?.textContent).toBe('刻度数字')
    const marks = host.querySelector('[data-tick-section="marks"]')!
    const labels = host.querySelector('[data-tick-section="labels"]')!
    expect(marks.querySelector('[data-prop="direction"]')).toBeTruthy()
    expect(marks.querySelector('[data-prop="length"]')).toBeTruthy()
    expect(labels.querySelector('[data-prop="fontsize"]')).toBeTruthy()
    expect(labels.querySelector('[data-prop="direction"]')).toBeNull()
    // 颜色不在面上：它与字体收进摘要行「字体和颜色」，收着时不在 DOM 里
    expect(host.querySelector('[data-prop="color"]')).toBeNull()
    await openFold('fontcolor')
    expect(foldBtn('fontcolor')!.parentElement!.querySelector('[data-prop="color"]')).toBeTruthy()
    // 没有「更多」折叠：摘要行就是那四条，没有第三处
    expect(buttons().some((b) => b.textContent?.trim().split(', ')[0] === '更多')).toBe(false)
    expect(
      Array.from(host.querySelectorAll('[data-summary-rows] > [data-fold]')).map((e) => e.getAttribute('data-fold')),
    ).toEqual(['placement', 'minor', 'numformat', 'fontcolor'])
  })

  it('「文字」段的「显示」排在段首，关掉后其余行退到禁用一档而不是消失（二审 A6）', async () => {
    await mount('axes_0.yticks')
    const labels = host.querySelector('[data-tick-section="labels"]')!
    const props = Array.from(labels.querySelectorAll('[data-prop]')).map((e) => e.getAttribute('data-prop'))
    expect(props[0]).toBe('visible')
    const body = labels.querySelector('[data-tick-labels-body]')!
    expect(body.className).not.toContain('opacity-40')
    const sw = labels.querySelector('[data-prop="visible"] [role="switch"]') as HTMLButtonElement
    expect(sw, '「显示」该是一颗开关').toBeTruthy()
    await act(async () => sw.click())
    expect(labels.querySelector('[data-tick-labels-body]')!.className).toContain('opacity-40')
    expect(labels.querySelector('[data-prop="fontsize"]'), '关着时字号那一行仍在').toBeTruthy()
  })

  it('改过的次刻度从属字段即使次刻度关着也显示（不因折叠而不可发现）', async () => {
    await mount('axes_0.xticks')
    expect(textOf()).not.toContain('次刻度方式')
    useDocumentStore.getState().commit(literal('改次刻度方式'), (d) => {
      const p = d.objects.find((o) => o.id === 'p1')
      if (p?.type === 'panel') p.overrides.push({ gid: 'axes_0.xticks', prop: 'minor_mode', value: 'step' })
    })
    await act(async () => {})
    // 摘要行「小刻度」仍收着，但认领的字段在场——点开就看得到（不因折叠而不可发现）
    await openFold('minor')
    expect(foldBtn('minor')!.parentElement!.textContent).toContain('次刻度方式')
  })

  it('摘要行右边只写当前值，不写内容清单；展开后右值收起（2026-10-01 设计稿 A5）', async () => {
    await mount('axes_0.xticks')
    const value = (id: string) =>
      host.querySelector(`[data-fold="${id}"] [data-summary-value]`)?.textContent
    // 次刻度关着 → 「不显示」；主刻度方式 → 引擎给的选项名
    expect(value('minor')).toBe('不显示')
    expect(value('placement')).toBeTruthy()
    expect(value('placement')).not.toContain('间隔')
    await openFold('minor')
    expect(value('minor')).toBeUndefined()
  })

  it('逐字段恢复到脚本仍在：改过方向后出现恢复按钮，点掉即回退', async () => {
    await mount('axes_0.xticks')
    await act(async () => {
      dirBtn('in').click()
    })
    const reset = byAria('恢复方向')
    expect(reset).toBeTruthy()
    await act(async () => {
      reset!.click()
    })
    expect(overrideOf('axes_0.xticks', 'direction')).toBeUndefined()
  })
})

/* ------------------------- 3D 的 Z 刻度（#142 评审 P1） -------------------- */

describe('刻度组页不再画第二张状态图（2026-09-14 审计 A5）', () => {
  it('子图页有状态图；刻度组页只留「在子图页编辑刻度线与边框 ›」，点了选中子图', async () => {
    await mount('axes_0')
    expect(host.querySelector('[role="group"][aria-label="刻度与边框状态图"]')).toBeTruthy()
    await act(async () => root!.unmount())
    await mount('axes_0.xticks')
    expect(host.querySelector('[role="group"][aria-label="刻度与边框状态图"]')).toBeNull()
    const link = host.querySelector<HTMLButtonElement>('[data-tick-spines-link]')!
    expect(link.textContent).toContain('在子图页编辑刻度线与边框')
    await act(async () => link.click())
    expect(useUiStore.getState().selectedGids).toEqual(['axes_0'])
  })
})

describe('3D 图的 Z 刻度', () => {
  /**
   * 3D axes 会发 `axes_i.zticks`（manifest.py 的 `tick_axes` 在 is3d 时多一条），
   * 而刻度卡只有 X / Y 两个适配器。旧代码里 `selfAxis === 'z'` 落进 else 分支
   * 退回 `all`，于是：**控件写到 xticks / yticks，而 Z 自己的字段又被 consumed
   * 规则从通用列表里拿掉了**——用户改的是 Z、动的是 X，Z 的真控件同时消失。
   *
   * 引擎给 3D 摘掉了 direction 与 visible，length / width / minor_* 仍在。
   */
  const z3dFields = () =>
    ticksFields().filter((x) => x.prop !== 'direction' && x.prop !== 'visible')

  const zTicksEl: ManifestElement = {
    gid: 'axes_0.zticks',
    role: 'ticks',
    label: 'Z 刻度文字',
    bbox: [0.05, 0.11, 0.06, 0.77],
    draggable: false,
    editable: z3dFields(),
  } as unknown as ManifestElement

  const mount3d = async (depth = zTicksEl) => {
    manifest = {
      rev: 1,
      size_mm: [101.6, 76.2],
      elements: [
        { ...axesEl, role: 'axes3d' },
        { ...xTicksEl, editable: z3dFields() },
        { ...yTicksEl, editable: z3dFields() },
        depth,
      ],
    } as unknown as Manifest
    useRenderStore.getState().patch(renderKeyOf(panelOf()), {
      fileId: 'Fig1.pdf', manifest, svg: MATPLOTLIB_SVG, rev: 1, status: 'ready', lastPatches: '[]',
    })
    await mount('axes_0.zticks')
  }

  it('不摆出写到 X / Y 的刻度卡', async () => {
    await mount3d()
    // 没有 X/Y 切换，也没有方向 radiogroup——那些控件写的都是别的元素
    expect(radios().some((b) => b.textContent?.includes('X 刻度'))).toBe(false)
    expect(radios().some((b) => b.textContent?.includes('Y 刻度'))).toBe(false)
    expect(host.querySelectorAll('[role="switch"][aria-label="X 轴的次刻度"]')).toHaveLength(0)
  })

  it('Z 与 X / Y 同一套页、同一套字段名（长度 / 宽度 / 次刻度），没有的能力由 manifest 说了算', async () => {
    await mount3d()
    const card = host.querySelector('[data-tick-card="z"]')!
    expect(card).toBeTruthy()
    expect(countLabel('长度')).toBe(1)
    expect(countLabel('宽度')).toBe(1)
    // 次刻度收在摘要行「小刻度」里，点开才有开关
    await openFold('minor')
    expect(textOf()).toContain('次刻度')
    // 二维那套的完整属性名不再在这里出现（同一件事两个名字）。按叶子标签数，别按整页文字
    // 子串找：分区头「刻度」与下一行的「长度」相邻时拼起来也含「刻度长度」
    expect(countLabel('刻度长度')).toBe(0)
    expect(countLabel('刻度粗细')).toBe(0)
    // 3D 没有 direction / minor_length：不摆
    expect(host.querySelector('[data-prop="direction"]')).toBeNull()
    expect(host.querySelector('[data-prop="minor_length"]')).toBeNull()
    expect(byAria('Z 轴的次刻度')).toBeTruthy()
    // 两段顺序与二维一致
    expect(
      Array.from(host.querySelectorAll('[data-tick-section]')).map((s) => s.getAttribute('data-tick-section')),
    ).toEqual(['marks', 'labels'])
  })

  it('保留固定细分的 Z 轴次刻度长度，不补一个不存在的开关', async () => {
    await mount3d({ ...zTicksEl, editable: [
      f('fontsize', 'number', 18), f('length', 'number', 8),
      f('minor_length', 'number', 4, { min: 0, max: 12, step: 0.5, unit: 'pt' }),
    ] })
    await openFold('minor')
    expect(host.querySelector('[data-prop="minor_visible"]')).toBeNull()
    const inputs = host.querySelectorAll<HTMLInputElement>('input[data-inspector-prop="minor_length"]')
    expect(inputs).toHaveLength(1)
    expect(inputs[0].value).toBe('4')
  })

  it('改 Z 的长度写到 zticks，不碰 xticks / yticks', async () => {
    await mount3d()
    const len = host.querySelector(
      '[data-tick-card="z"] input[data-inspector-prop="length"]',
    ) as HTMLInputElement
    expect(len).toBeTruthy()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(len, '7')
      len.dispatchEvent(new Event('input', { bubbles: true }))
      len.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(overrideOf('axes_0.zticks', 'length')).toBe(7)
    expect(overrideOf('axes_0.xticks', 'length')).toBeUndefined()
    expect(overrideOf('axes_0.yticks', 'length')).toBeUndefined()
  })
})

/* --------------------------------- 键盘 ---------------------------------- */

describe('键盘可达', () => {
  it('四边开关是可聚焦的 switch，Enter 可切换', async () => {
    await mount('axes_0')
    const sw = Array.from(host.querySelectorAll('[role="switch"]')).find(
      (s) => s.getAttribute('aria-label')?.includes('顶部') || s.getAttribute('tabindex') === '0',
    ) as HTMLElement
    expect(sw).toBeTruthy()
    expect(sw.getAttribute('tabindex')).toBe('0')
    // 内 / 外两带也是可聚焦的 switch，Enter 即切换
    const inner = host.querySelector('[data-tick-zone="top:inner"]') as SVGGElement
    expect(inner.getAttribute('tabindex')).toBe('0')
    expect(inner.getAttribute('role')).toBe('switch')
    await act(async () => {
      inner.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(overrideOf('axes_0', 'ticks_top')).toBe(true)
  })

  it('方向是 radiogroup，每个档位都是 radio', async () => {
    await mount('axes_0')
    const group = host.querySelectorAll('[role="radiogroup"]')
    expect(group.length).toBeGreaterThan(0)
    expect(radios().length).toBeGreaterThanOrEqual(3)
  })
})
