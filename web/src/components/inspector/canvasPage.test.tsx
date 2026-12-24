/**
 * 画布页（审计 T31；2026-10-07 §9.3：折叠行互不排斥并跨会话记住、子开关变暗不卸载、真禁用、
 * 预设下拉含「自定义」、导出摘要行）：宽、高与横竖交换同一行；开关行不走
 * 44px 标签列（「对齐参考线」在 320px 属性栏里不再折行——折行本身 jsdom 量
 * 不到，这里钉的是结构：开关的标签没有固定宽度、文字占满剩余宽度）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject } from '@/types/document'
import { literal } from '@/i18n'
import { ROW_GRID_COLS } from '../ui/Field'
import { CanvasPage } from './CanvasPage'
import { hydrateExportDefaults } from '@/lib/exportDefaults'
import { DEFAULT_PROFILE_ID, loadProfile } from '@/lib/profile'
import { PAGE_MM_MAX, PAGE_MM_MIN, setPageSetup } from '@/store/actions'
import { useProfileStore } from '@/store/profileStore'
import journalVectors from '../../../../tests/golden/journal_vectors.json'
import { loadCatalog } from '@/lib/journals'
import { selectJournal } from '@/store/actions'
import { useJournalCatalogStore } from '@/store/journalCatalogStore'
import { startWorkspaceModeSync } from '@/store/workspace'
import { useWorkspaceStore } from '@/store/workspaceStore'
import type { CanvasObject, PanelObject } from '@/types/document'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
// Radix 的 Select 打开时会 scrollIntoView / 查 pointer capture；jsdom 没有
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false

let container: HTMLDivElement
let root: Root

beforeEach(async () => {
  localStorage.clear()
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_canvaspage')
  useUiStore.setState({ snapEnabled: true, showGrid: true })
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() =>
    root.render(
      <TooltipProvider>
        <CanvasPage />
      </TooltipProvider>,
    ),
  )
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
})

const disclosure = (title: string) =>
  [...container.querySelectorAll<HTMLButtonElement>('button[aria-expanded]')].find((b) =>
    b.textContent?.includes(title),
  )!
/** 折叠行的开关按钮（稳定锚点 data-fold） */
const fold = (id: string) => container.querySelector<HTMLButtonElement>(`[data-fold="${id}"] > button`)!

describe('CanvasPage', () => {
  it('宽、高与横竖交换在同一行', () => {
    const row = container.querySelector('[data-page-size-row]')!
    expect(row.querySelectorAll('input').length).toBe(2)
    const swap = row.querySelector<HTMLButtonElement>('button[aria-label="横竖交换"]')
    expect(swap).not.toBeNull()
    const before = useDocumentStore.getState().doc.page
    expect(before.w).not.toBe(before.h)
    act(() => swap!.click())
    const after = useDocumentStore.getState().doc.page
    expect([after.w, after.h]).toEqual([before.h, before.w])
  })

  it('用户改页面尺寸的入口（横竖交换 / 方向 / 预设 / 宽高）都置 page.userSized；背景、页边距不置', () => {
    const userSized = () => useDocumentStore.getState().doc.page.userSized
    expect(userSized()).toBeUndefined()
    act(() => container.querySelector<HTMLButtonElement>('button[aria-label="横竖交换"]')!.click())
    expect(userSized()).toBe(true)
    // 复位后再走方向开关
    act(() => useDocumentStore.getState().commit(literal('复位'), (d) => { delete d.page.userSized }))
    const opt = [...container.querySelectorAll<HTMLButtonElement>('[data-page-orientation] [data-value]')].find(
      (b) => b.getAttribute('aria-checked') !== 'true',
    )!
    act(() => opt.click())
    expect(userSized()).toBe(true)
    act(() => useDocumentStore.getState().commit(literal('复位'), (d) => { delete d.page.userSized }))
    act(() => setPageSetup({ bg: '#ffffff' }, literal('背景')))
    expect(userSized()).toBeUndefined()
  })

  it('正方形画布没有方向：两档都禁用，不摆一个点了也不变的控件（Codex #829 P2）', () => {
    const opts = () => [...container.querySelectorAll<HTMLButtonElement>('[data-page-orientation] [data-value]')]
    expect(opts()).toHaveLength(2)
    expect(opts().every((b) => !b.disabled)).toBe(true)
    act(() => useDocumentStore.setState((s) => ({ doc: { ...s.doc, page: { ...s.doc.page, w: 150, h: 150 } } })))
    expect(opts().every((b) => b.disabled)).toBe(true)
    expect(opts().some((b) => b.getAttribute('aria-checked') === 'true')).toBe(false)
  })

  it('折叠行互不排斥（§9.3）：打开自动对齐时背景仍开着；再点同一组只收起它自己', () => {
    act(() => fold('canvas-bg').click())
    act(() => fold('canvas-snap').click())
    expect(fold('canvas-bg').getAttribute('aria-expanded')).toBe('true')
    expect(fold('canvas-snap').getAttribute('aria-expanded')).toBe('true')
    act(() => fold('canvas-snap').click())
    expect(fold('canvas-snap').getAttribute('aria-expanded')).toBe('false')
    expect(fold('canvas-bg').getAttribute('aria-expanded')).toBe('true')
  })

  it('展开状态跨卸载与跨会话记住（canvas:* 键写进 localStorage）', () => {
    act(() => fold('canvas-guides').click())
    act(() => root.render(<TooltipProvider><div /></TooltipProvider>))
    act(() =>
      root.render(
        <TooltipProvider>
          <CanvasPage />
        </TooltipProvider>,
      ),
    )
    expect(fold('canvas-guides').getAttribute('aria-expanded')).toBe('true')
    const saved = JSON.parse(localStorage.getItem('tavotto.inspector') ?? '{}')
    expect(saved.canvasFolds?.['canvas:guides']).toBe(true)
  })

  it('关掉自动对齐：子开关不卸载，留在原位禁用变暗', () => {
    act(() => fold('canvas-snap').click())
    const rows = () => [...container.querySelectorAll<HTMLElement>('[data-fold="canvas-snap"] [data-toggle-row]')]
    expect(rows()).toHaveLength(4)
    act(() => useUiStore.setState({ snapEnabled: false }))
    expect(rows()).toHaveLength(4)
    const dim = rows().filter((r) => r.hasAttribute('data-dim'))
    expect(dim).toHaveLength(3)
    for (const r of dim) expect(r.querySelector('button')!.disabled).toBe(true)
  })

  it('透明背景时背景色是真禁用（色块与 hex 都 disabled），不是 pointer-events-none', () => {
    act(() => useDocumentStore.getState().commit(literal('透明'), (d) => {
      d.page.transparent = true
    }))
    act(() => fold('canvas-bg').click())
    const field = container.querySelector('[data-fold="canvas-bg"] [data-color-field]') as HTMLElement
    expect(field.className).not.toContain('pointer-events-none')
    expect((field.querySelector('input[type="color"]') as HTMLInputElement).disabled).toBe(true)
  })

  it('尺寸对不上任何预设时下拉显示「自定义」；导出摘要行打开同一个导出对话框', () => {
    act(() => useDocumentStore.getState().commit(literal('改尺寸'), (d) => {
      d.page.w = 123
      d.page.h = 77
    }))
    expect(container.querySelector('[data-page-preset="custom"]')).not.toBeNull()
    act(() => container.querySelector<HTMLButtonElement>('[data-canvas-export-summary]')!.click())
    expect(useUiStore.getState().exportOpen).toBe(true)
    act(() => useUiStore.getState().setExportOpen(false))
  })

  it('「自定义」只在它就是当前尺寸时出现：尺寸对上预设时下拉里没有这一档（Codex #829）', async () => {
    const options = async () => {
      const trigger = container.querySelector<HTMLElement>('[role="combobox"]')!
      await act(async () => trigger.click())
      const found = [...document.body.querySelectorAll<HTMLElement>('[role="option"]')]
      await act(async () => {
        document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      })
      return found
    }
    // 单栏预设的宽度读规范（不在测试里写死数字）
    const preset = { id: 'single', w: loadProfile(DEFAULT_PROFILE_ID).widths_mm.single as number, h: 60 }
    act(() => useDocumentStore.getState().commit(literal('预设尺寸'), (d) => {
      d.page.w = preset.w
      d.page.h = preset.h
    }))
    const presetOpts = await options()
    expect(presetOpts.length).toBeGreaterThan(0) // 前提：真把下拉打开了
    expect(presetOpts.some((o) => o.querySelector('[data-page-preset="custom"]'))).toBe(false)
    expect(container.querySelector(`[role="combobox"] [data-page-preset="${preset.id}"]`)).not.toBeNull()

    act(() => useDocumentStore.getState().commit(literal('改尺寸'), (d) => {
      d.page.w = 123
      d.page.h = 77
    }))
    expect(container.querySelector('[role="combobox"] [data-page-preset="custom"]')).not.toBeNull()
    const customOpts = await options()
    const custom = customOpts.find((o) => o.querySelector('[data-page-preset="custom"]'))
    expect(custom).toBeDefined()
    expect(custom!.getAttribute('data-state')).toBe('checked')
  })

  it('导出摘要跟着取回的后端默认值重读：画布页先挂着、取回后不停在空缓存的 600 ppi（Codex #829）', async () => {
    const summary = () => container.querySelector('[data-canvas-export-summary]')!.textContent ?? ''
    expect(summary()).toContain('600 dpi') // 前提：挂载时本机缓存是空的
    const prev = globalThis.fetch
    globalThis.fetch = (async () =>
      new Response(
        JSON.stringify({ defaults: { dpi: '1200', formats: ['tiff'], withProof: false, strictInspection: false } }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )) as typeof fetch
    try {
      await act(async () => {
        await hydrateExportDefaults()
      })
    } finally {
      globalThis.fetch = prev
    }
    expect(summary()).toContain('TIFF · 1200 dpi')
  })

  it.each([
    [['pdf'], 'PDF', false],
    [['pdf', 'eps'], 'PDF · EPS', false],
    [['png'], 'PNG · 900 dpi', true],
    [['pdf', 'png'], 'PDF · PNG · 900 dpi', true],
  ])('导出摘要只在有位图格式时报 dpi：%j（Codex #829 P2，判据 hasRaster）', async (formats, text, raster) => {
    const summary = () => container.querySelector('[data-canvas-export-summary]')!.textContent ?? ''
    const prev = globalThis.fetch
    globalThis.fetch = (async () =>
      new Response(
        JSON.stringify({ defaults: { dpi: '900', formats, withProof: false, strictInspection: false } }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )) as typeof fetch
    try {
      await act(async () => {
        await hydrateExportDefaults()
      })
    } finally {
      globalThis.fetch = prev
    }
    // 先验落点：取回的格式确实进了摘要
    expect(summary()).toContain(text)
    expect(summary().includes('dpi')).toBe(raster)
  })

  it('收起时也报得出网格状态；页面尺寸的组头不再复述下面那两个框', () => {
    // 「辅助显示」收着：摘要里要带网格间距，不能只说一个「网格」
    expect(disclosure('辅助显示').getAttribute('aria-expanded')).toBe('false')
    const gridSize = useUiStore.getState().gridSize
    expect(disclosure('辅助显示').textContent).toContain(`网格 ${gridSize} mm`)
    // 页面尺寸的组头右侧原来挂着「150.0 × 100.0 mm」——与 24px 下面的 W / H 框
    // 是同一对数，还是两种格式（打磨 L9 删掉）。判据钉住「组头里不再有那个数」，
    // 同时确认它并没有连着从可编辑的框里一起消失
    const page = useDocumentStore.getState().doc.page
    const section = [...container.querySelectorAll('section')].find((s) =>
      s.querySelector('h3')?.textContent?.includes('页面尺寸'),
    )!
    expect(section.querySelector('header')!.textContent).toBe('页面尺寸')
    const values = [...section.querySelectorAll('input')].map((i) => i.value)
    expect(values).toContain(String(page.w))
  })

  it('开关行：与数值行同一张行网格（控件从同一条竖线起排），整行可点', () => {
    act(() => fold('canvas-snap').click())
    const rows = [...container.querySelectorAll<HTMLLabelElement>('[data-toggle-row]')]
    const guides = rows.find((r) => r.textContent?.includes('对齐参考线'))
    expect(guides).toBeDefined()
    expect(guides!.tagName).toBe('LABEL')
    // 列模板与 Row 的 grid 同出 `ui/Field.ROW_GRID_COLS`（标签 --insp-label · 控件 · 20px 状态槽）
    expect(guides!.className).toContain(ROW_GRID_COLS)
    const label = guides!.querySelector('span')!
    const before = useUiStore.getState().snapToGuides
    act(() => label.click())
    expect(useUiStore.getState().snapToGuides).toBe(!before)
  })
})

describe('CanvasPage 页面预设宽度读当前出版规范', () => {
  const defaults = () => loadProfile(DEFAULT_PROFILE_ID)
  const bind = (snapshot: Record<string, unknown>) =>
    act(() =>
      useDocumentStore.getState().commit(literal('绑定规范'), (d) => {
        d.profile = { id: 'custom-test-spec', snapshot }
      }),
    )
  /** 打开下拉、返回各档（id → 选项节点），再关上 */
  const openOptions = async () => {
    await act(async () => container.querySelector<HTMLElement>('[role="combobox"]')!.click())
    const found = [...document.body.querySelectorAll<HTMLElement>('[role="option"]')]
    return found
  }
  const pick = async (id: string) => {
    const opts = await openOptions()
    const o = opts.find((x) => x.querySelector(`[data-page-preset="${id}"]`))!
    expect(o).toBeDefined()
    await act(async () => o.click())
    return o
  }

  it('默认规范下选「单栏 / 双栏」写入的页面宽度 = 规范 widths_mm', async () => {
    const w = defaults().widths_mm
    await pick('single')
    expect(useDocumentStore.getState().doc.page.w).toBe(w.single)
    await pick('double')
    expect(useDocumentStore.getState().doc.page.w).toBe(w.double)
  })

  it('绑定自定义规范（单栏 90）：预设跟着变，hint 文案含该宽度', async () => {
    const d = defaults()
    bind({ ...d, widths_mm: { ...d.widths_mm, single: 90 } })
    const opts = await openOptions()
    const single = opts.find((x) => x.querySelector('[data-page-preset="single"]'))!
    expect(single.textContent).toContain('90 mm')
    await act(async () => single.click())
    expect(useDocumentStore.getState().doc.page.w).toBe(90)
  })

  it('规范缺 widths_mm 或值不是正数：退回内置默认规范的宽度，预设仍可用', async () => {
    const builtin = loadProfile(DEFAULT_PROFILE_ID).widths_mm
    const { widths_mm: _drop, ...rest } = defaults()
    void _drop
    bind(rest)
    await pick('single')
    expect(useDocumentStore.getState().doc.page.w).toBe(builtin.single)
    bind({ ...defaults(), widths_mm: { ...defaults().widths_mm, single: 0, double: -3 } })
    await pick('double')
    expect(useDocumentStore.getState().doc.page.w).toBe(builtin.double)
  })

  it('规范宽度超出页面能取的范围：不摆一个夹取后就对不上的预设，退回内置默认规范（#1190 评审 P2）', async () => {
    const builtin = loadProfile(DEFAULT_PROFILE_ID).widths_mm
    bind({ ...defaults(), widths_mm: { ...defaults().widths_mm, single: PAGE_MM_MAX + 200, double: PAGE_MM_MIN - 5 } })
    await pick('single')
    expect(useDocumentStore.getState().doc.page.w).toBe(builtin.single)
    await pick('double')
    expect(useDocumentStore.getState().doc.page.w).toBe(builtin.double)
    // 选完之后页面就是那一档，不是「自定义」
    expect(container.querySelector('[data-page-preset="custom"]')).toBeNull()
  })

  it('规范清单还没取回时由画布页发起取回：跟随全局清单的绑定不停在内置规范上（#1190 评审 P1）', async () => {
    const real = useProfileStore.getState().load
    let calls = 0
    const remount = () => {
      act(() => root.unmount())
      root = createRoot(container)
      act(() =>
        root.render(
          <TooltipProvider>
            <CanvasPage />
          </TooltipProvider>,
        ),
      )
    }
    try {
      useProfileStore.setState({ loaded: false, load: async () => void calls++ })
      remount()
      expect(calls, '没取回过：要发起一次').toBe(1)
      useProfileStore.setState({ loaded: true })
      remount()
      expect(calls, '已经取回过：不重复发起').toBe(1)
    } finally {
      useProfileStore.setState({ load: real })
    }
  })
})

describe('CanvasPage 页面预设跟着所选期刊（ADR 0155）', () => {
  const doc = () => useDocumentStore.getState().doc
  const trigger = () => container.querySelector('[data-page-preset-select] [data-select-trigger]')!
  const openOptions = async () => {
    await act(async () => container.querySelector<HTMLElement>('[data-page-preset-select] [data-select-trigger]')!.click())
    return [...document.body.querySelectorAll<HTMLElement>('[data-select-option]')]
  }

  beforeEach(() => {
    useJournalCatalogStore.setState({ catalog: loadCatalog(journalVectors.catalog) })
  })
  afterEach(() => {
    useJournalCatalogStore.setState({ catalog: loadCatalog() })
  })

  it('期刊自有栏位：下拉里是它自己的栏名与宽度，当前宽度对上哪栏就显示哪栏的名字', async () => {
    act(() => selectJournal('fx-cols-inherit')) // 栏位 57 / 121 / 184，页宽 150 → 121
    expect(doc().page.w).toBe(121)
    expect(trigger().textContent).toContain('2 栏')
    const opts = await openOptions()
    const text = opts.map((o) => o.textContent).join('|')
    expect(text).toContain('1 栏')
    expect(text).toContain('57 mm')
    expect(text).toContain('2 栏')
    expect(text).toContain('121 mm')
    expect(text).not.toContain('单栏')
  })

  it('选一栏只改页宽（高度不动），是一步撤销', async () => {
    act(() => selectJournal('fx-cols-inherit'))
    const h = doc().page.h
    const before = useDocumentStore.getState().past.length
    const opts = await openOptions()
    const col3 = opts.find((x) => x.querySelector('[data-page-preset="col3"]'))!
    await act(async () => col3.click())
    expect(doc().page.w).toBe(184)
    expect(doc().page.h).toBe(h)
    expect(useDocumentStore.getState().past.length).toBe(before + 1)
    act(() => {
      useDocumentStore.getState().undo()
    })
    expect(doc().page.w).toBe(121)
    expect(doc().page.h).toBe(h)
  })

  it('宽度对不上期刊任何一栏：显示既有的「自定义」', () => {
    act(() => selectJournal('fx-cols-inherit'))
    act(() => useDocumentStore.getState().commit(literal('改宽'), (d) => void (d.page.w = 111)))
    expect(container.querySelector('[data-page-preset-select] [data-select-trigger] [data-page-preset="custom"]')).not.toBeNull()
  })

  it('期刊没规定栏宽：预设仍是课题组的单栏 / 双栏', async () => {
    act(() => selectJournal('fx-delta'))
    const opts = await openOptions()
    expect(opts.some((o) => o.querySelector('[data-page-preset="single"]'))).toBe(true)
    expect(opts.some((o) => o.querySelector('[data-page-preset="double"]'))).toBe(true)
  })
})

/**
 * UI 审计 B2：单图编辑按原图尺寸导出，页面尺寸这时不生效——画布页不再把 150 × 100 的版面当主角摆出来，
 * 降成一行摘要（点开仍能改，加第二张图后用得上）。
 */
describe('单图编辑时的画布页', () => {
  const panel = {
    id: 'p1',
    type: 'panel',
    name: 'Fig1_kinetics',
    fileId: 'Fig1_kinetics.pdf',
    fileKind: 'pdf',
    nativeW: 73.5,
    nativeH: 57.8,
    overrides: [],
    x: 10,
    y: 10,
    w: 73.5,
    h: 57.8,
  } as PanelObject

  const remount = () => {
    act(() => root.unmount())
    root = createRoot(container)
    act(() =>
      root.render(
        <TooltipProvider>
          <CanvasPage />
        </TooltipProvider>,
      ),
    )
  }

  afterEach(() => useWorkspaceStore.getState().clear())

  it('头部讲单图编辑与导出尺寸；多图排版的页面设置整组不显示', async () => {
    act(() =>
      useDocumentStore.getState().commit(literal('图'), (d) => {
        d.objects = [panel as CanvasObject]
      }),
    )
    act(() => useWorkspaceStore.getState().enterFastEdit('p1'))
    remount()
    expect(container.querySelector('[data-single-export-size]')?.textContent?.replace(/\s/g, ' ')).toContain('73.5 × 57.8 mm')
    expect(container.querySelector('[data-page-size-row]'), '单图没有页面宽高').toBeNull()
    expect(container.querySelector('[data-page-preset-select]'), '单图没有页面预设').toBeNull()
    expect(container.querySelector('[data-fold="canvas-page"]'), '单图没有多图排版页面摘要行').toBeNull()
    expect(container.querySelector('[data-fold="canvas-bg"]'), '背景照旧').not.toBeNull()
  })

  it('只有一张图：「单图 / 页面」切换写回画布；两张图时没有这一行（ADR 0253）', () => {
    const stop = startWorkspaceModeSync()
    act(() =>
      useDocumentStore.getState().commit(literal('图'), (d) => {
        d.objects = [panel as CanvasObject]
      }),
    )
    const radios = () => [...container.querySelectorAll<HTMLButtonElement>('[data-testid="canvas-view-mode"] [role="radio"]')]
    expect(radios().map((r) => r.getAttribute('aria-checked'))).toEqual(['true', 'false'])
    act(() => radios()[1]!.click())
    expect(useDocumentStore.getState().doc.pageView).toBe(true)
    expect(useWorkspaceStore.getState().mode).toBe('layout')
    expect(container.querySelector('[data-page-size-row]'), '切到页面：页面尺寸回来').not.toBeNull()
    act(() => radios()[0]!.click())
    expect(useDocumentStore.getState().doc.pageView).toBeUndefined()
    expect(useWorkspaceStore.getState().mode).toBe('fast_edit')
    act(() =>
      useDocumentStore.getState().commit(literal('第二张'), (d) => {
        d.objects.push({ ...panel, id: 'p2' } as CanvasObject)
      }),
    )
    expect(radios()).toHaveLength(0)
    stop()
  })

  it('按期刊选的项目：排版里的预设下拉显示该期刊的栏名（只看宽度）', () => {
    useJournalCatalogStore.setState({ catalog: loadCatalog(journalVectors.catalog) })
    act(() =>
      useDocumentStore.getState().commit(literal('图'), (d) => {
        d.objects = [panel as CanvasObject]
      }),
    )
    act(() => selectJournal('fx-cols-inherit')) // 页宽 → 121，高度不动
    remount()
    expect(container.querySelector('[data-page-preset-select] [role="combobox"]')?.textContent).toContain('2 栏')
    useJournalCatalogStore.setState({ catalog: loadCatalog() })
  })

  it('排版里照旧：页面尺寸是主角，没有摘要行', () => {
    expect(container.querySelector('[data-single-export-size]')).toBeNull()
    expect(container.querySelector('[data-page-size-row]')).not.toBeNull()
    expect(container.querySelector('[data-fold="canvas-page"]')).toBeNull()
  })
})
