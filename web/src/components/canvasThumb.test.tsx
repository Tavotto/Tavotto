/**
 * 缩略图 `CanvasThumb`：版本列表（`VersionDrawer`，喂列表端点发来的草图）与导出对话框用的是同一份绘制组件。
 *
 * 2026-10 审计 A3 起左栏的画布列表并进「大纲」，行里不再画缩略图，所以此前「画布列表 vs 版本列表
 * DOM 逐字相同」那条对比随之失去一侧而撤掉；组件自己画得对不对在下面的用例与 `VersionDialog.test.tsx` 的内容判据里。
 */
import { readFileSync } from 'node:fs'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchTimeline: vi.fn(),
  outlineText: vi.fn(),
  fetchVersionDoc: vi.fn(),
}))

import { autoOffsetOf, rememberAutoOffset } from '@/store/pathTextActions'
import { fetchVersionDoc, fetchTimeline, outlineText, type LayoutVersionMeta } from '@/lib/api'
import { literal } from '@/i18n'
import { TEXT_BASELINE_BELOW_CENTER_PER_MILLE } from '@/lib/typography'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { CanvasThumb } from '@/components/CanvasThumb'
import { ExportPreviewScope } from '@/components/ExportPreviewScope'
import { useExportPreviewStatus } from '@/hooks/useExportPreviewStatus'
import { MathFormula } from '@/components/ui/MathFormula'
import { TimelinePanel } from '@/components/VersionDialog'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { isTimelineOpen, useUiStore } from '@/store/uiStore'
import { emptyProject, type CanvasObject, type PanelObject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

/** 右栏只在「时间线」页签亮着时才挂时间线面板（同 `Inspector`） */
function TimelineHost() {
  const open = useUiStore(isTimelineOpen)
  return open ? <TimelinePanel /> : null
}
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
globalThis.fetch = vi.fn(async () => new Response('{}', { status: 200 })) as typeof fetch

const PAGE = { w: 150, h: 100 }

/** 内存里的文档对象（画布列表那一侧喂的东西） */
const docObjects = [
  {
    id: 'p1',
    type: 'panel',
    fileId: 'a.pdf',
    fileKind: 'pdf',
    nativeW: 40,
    nativeH: 30,
    overrides: [{ gid: 'g1', prop: 'pos_frac', value: [0.1, 0.2] }],
    x: 4,
    y: 6,
    w: 40,
    h: 30,
  },
  {
    id: 't1',
    type: 'text',
    text: '第一张版上的说明',
    x: 5,
    y: 50,
    w: 30,
    h: 6,
    sizePt: 8,
    bold: false,
    color: '#000000',
    align: 'left',
  },
] as CanvasObject[]

/**
 * 同样这两个对象在**后端草图**里的样子（`app.py::_version_sketch`）：
 * 没有 overrides、没有 nativeW/H、没有字号颜色，只有画得出来所需的那几个字段。
 */
const version: LayoutVersionMeta = {
  id: 'v1',
  name: '09-06 21:30',
  ts: 1_757_000_000_000,
  auto: true,
  description: '',
  objects: 2,
  page: PAGE,
  canvasId: 'c_t',
  canvasName: 'Figure 1',
  sketch: {
    page: PAGE,
    objects: [
      { type: 'panel', x: 4, y: 6, w: 40, h: 30, fileId: 'a.pdf', fileKind: 'pdf' },
      { type: 'text', x: 5, y: 50, w: 30, h: 6, text: '第一张版上的说明' },
    ],
  },
}

let container: HTMLDivElement
let root: Root

async function render(node: React.ReactNode) {
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root.render(<TooltipProvider>{node}</TooltipProvider>)
  })
  await act(async () => {
    await Promise.resolve()
  })
  const svg = container.querySelector('[data-canvas-thumb]')
  expect(svg, '这一侧根本没画缩略图').not.toBeNull()
  return svg as SVGElement
}

async function teardown() {
  if (root) await act(async () => root.unmount())
  container?.remove()
}

beforeEach(async () => {
  document.body.innerHTML = ''
  localStorage.clear()
  vi.clearAllMocks()
  vi.mocked(fetchTimeline).mockResolvedValue({ versions: [version] })
  vi.mocked(fetchVersionDoc).mockResolvedValue({ ...version, doc: emptyProject().canvases[0] as never })
  useAssetStore.setState({ byId: { 'a.pdf': { id: 'a.pdf', mtime: 7 } } } as never)
  useUiStore.setState({ rightOpen: true, rightTab: 'timeline' })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_thumbpair')
  useDocumentStore.getState().commit(literal('准备'), (d) => {
    d.page = { ...d.page, ...PAGE }
    d.objects = docObjects
  })
})

afterEach(async () => {
  await teardown()
  useUiStore.setState({ rightTab: 'properties' })
})

describe('版本列表的缩略图', () => {
  it('面板挂的是素材库同一条预览链路（草图只带素材身份，URL 由组件拼）', async () => {
    const svg = await render(<TimelineHost />)
    const href = svg.querySelector('[data-thumb-panel]')?.getAttribute('href') ?? ''
    expect(href).toContain('a.pdf')
    // mtime 来自素材库、不在草图里 —— 草图带上它才是把 /api/panels 的职责抄一份
    expect(href).toContain('m=7')
  })
})

it('uses the saved Figure for an export thumbnail without running the source', async () => {
  const panel: PanelObject = {
    ...docObjects[0] as PanelObject,
    figureSnapshot: { version: 1, sourceId: 'a.pdf', snapshotId: 'saved', receiptId: 'receipt', patchHash: 'patch' },
  }
  const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:saved-thumb')
  try {
    await vi.mocked(fetch).withImplementation(async (url) => String(url).includes('/api/figure-preview')
      ? Response.json({ preview_source: 'figure_snapshot', figure_snapshot: panel.figureSnapshot,
        size_mm: [40, 30], svg: '<svg viewBox="0 0 40 30"></svg>' })
      : Response.json({}), async () => {
      const svg = await render(<CanvasThumb page={PAGE} objects={[panel]} editedPanel={() => panel} />)
      expect(svg.querySelector('[data-thumb-panel]')?.getAttribute('href')).toBe('blob:saved-thumb')
      const posts = vi.mocked(fetch).mock.calls.filter(([, request]) => request?.method === 'POST')
      expect(posts.some(([url, request]) => String(url).includes('/api/figure-preview') &&
        JSON.parse(String(request?.body)).figure_snapshot.snapshotId === 'saved')).toBe(true)
      expect(posts.some(([url]) => String(url).includes('/api/engine/preview_png'))).toBe(false)
    })
  } finally {
    createUrl.mockRestore()
  }
})

describe('透明背景（导出对话框用）：默认行为一字不变', () => {
  const objs = [{ id: 't', type: 'text', x: 2, y: 2, w: 20, h: 6, text: '标题' }] as never
  const draw = async (el: React.ReactElement) => {
    await teardown()
    return render(el)
  }

  it('不传 transparent、传 false：DOM 逐字相同；没有棋盘格图案，页面仍是纸白', async () => {
    const plain = (await draw(<CanvasThumb page={PAGE} objects={objs} />)).outerHTML
    const off = (await draw(<CanvasThumb page={PAGE} objects={objs} transparent={false} />)).outerHTML
    expect(off).toBe(plain)
    expect(plain).not.toContain('pattern')
    expect(plain).not.toContain('data-thumb-transparent')
    expect(plain).toContain('fill="var(--color-paper)"')
  })

  it('transparent：页面和画布用同一对不透明纸色画棋盘格；对象照画', async () => {
    const svg = await draw(<CanvasThumb page={PAGE} objects={objs} transparent />)
    const page = svg.querySelector('[data-thumb-page]')!
    const id = svg.querySelector('pattern')!.id
    expect(page.getAttribute('fill')).toBe(`url(#${id})`)
    const squares = [...svg.querySelectorAll('pattern rect')]
    expect(squares.map(r => r.getAttribute('fill'))).toEqual([
      'var(--color-paper)', 'var(--color-paper-checker)', 'var(--color-paper-checker)',
    ])
    for (const square of squares) expect(square.getAttribute('fill-opacity') ?? '1').toBe('1')
    expect(svg.textContent).toContain('标题')
  })
})

describe('flush / pxWidth（导出预览的缩放舞台用）：默认行为一字不变', () => {
  const panelObjs = [{ id: 'p', type: 'panel', fileId: 'Fig1.pdf', x: 0, y: 0, w: PAGE.w / 2, h: PAGE.h }] as never
  const draw = async (el: React.ReactElement) => {
    await teardown()
    return render(el)
  }

  it('不传、传 false / undefined：DOM 逐字相同；面板取缩略图档 200', async () => {
    const plain = (await draw(<CanvasThumb page={PAGE} objects={panelObjs} />)).outerHTML
    const off = (await draw(<CanvasThumb page={PAGE} objects={panelObjs} flush={false} pxWidth={undefined} />)).outerHTML
    expect(off).toBe(plain)
    expect(plain).toContain('w=200')
  })

  it('flush：页面顶满盒子（viewBox 就是页面本身），不画外框与圆角', async () => {
    const svg = await draw(<CanvasThumb page={PAGE} objects={[]} flush />)
    expect(svg.getAttribute('viewBox')).toBe(`0 0 ${PAGE.w} ${PAGE.h}`)
    const page = svg.querySelector('[data-thumb-page]')!
    expect(page.getAttribute('stroke')).toBe('none')
    expect(page.getAttribute('rx')).toBe('0')
  })

  it('flush 与带圆角的缩略图同在一页（导出对话框：页签 + 大预览）：大预览的裁切解析到无圆角的那一份', async () => {
    await teardown()
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    await act(async () => {
      root.render(
        <>
          <CanvasThumb page={PAGE} objects={panelObjs} />
          <CanvasThumb page={PAGE} objects={panelObjs} flush />
        </>,
      )
    })
    const [tab, big] = [...container.querySelectorAll('[data-canvas-thumb]')]
    const clipOf = (svg: Element) => {
      const ref = svg.querySelector('g[clip-path]')!.getAttribute('clip-path')!
      // 浏览器按 id 解析 url(#…)：同一个 id 有两份时取文档里的第一份
      return document.getElementById(/url\(#(.+)\)/.exec(ref)![1])!.querySelector('rect')!
    }
    expect(clipOf(big).getAttribute('rx')).toBe('0')
    expect(Number(clipOf(tab).getAttribute('rx'))).toBeGreaterThan(0)
  })

  it('pxWidth：按每张面板自己的显示宽度挑档（放大后更清晰）', async () => {
    // 面板占页宽一半；页面显示 3000 设备像素 → 面板 1500 → 1600 档
    const svg = await draw(<CanvasThumb page={PAGE} objects={panelObjs} flush pxWidth={3000} />)
    expect(svg.querySelector('[data-thumb-panel]')!.getAttribute('href')).toContain('w=1600')
  })
})

it('页签和预览合用排字请求，切文档后晚到的旧文字不能覆盖当前预览', async () => {
  const label = {
    id: 'wide', type: 'text', text: 'MMMM MMMM', x: 10, y: 20, w: 26, h: 12.35,
    sizePt: 14, bold: false, color: '#112233', align: 'left',
  } as const
  const objects = [label, { ...label, id: 'off', hidden: true }]
  let resolve!: (response: Awaited<ReturnType<typeof outlineText>>) => void
  vi.mocked(outlineText).mockReturnValueOnce(new Promise(done => { resolve = done }))
  const svg = await render(<>
    <CanvasThumb exportPreview page={PAGE} objects={objects} />
    <CanvasThumb exportPreview page={PAGE} objects={objects} />
    <CanvasThumb page={PAGE} objects={objects} />
  </>)
  expect(outlineText).toHaveBeenCalledTimes(1)
  expect(vi.mocked(outlineText).mock.calls[0][0]).toHaveLength(1)
  expect(svg.querySelector('[data-thumb-text]')?.textContent).toBe(label.text)
  await act(async () => { await useDocumentStore.getState().switchDocument(emptyProject(), 'new-doc') })
  await act(async () => resolve({ ok: true, results: [{ paths: [] }] }))
  expect(container.querySelectorAll('[data-thumb-outlined]')).toHaveLength(0)
  expect(outlineText).toHaveBeenCalledTimes(1)
})

it('导出预览的路径文字读取导出尺寸的轮廓，不改画布上的自动离线', async () => {
  const line = {
    id: 'line', type: 'path', x: 2, y: 3, w: 70, h: 10, strokePt: 3, color: '#112233',
    subpaths: [{ closed: false, nodes: [{ p: [0, 1] }, { p: [1, 0] }] }],
  } as CanvasObject & { type: 'path' }
  const label: CanvasObject = {
    id: 'export-on-path', type: 'pathText', text: 'Label', lineId: line.id, subpaths: line.subpaths,
    x: 2, y: 3, w: 70, h: 10, sizePt: 12, bold: false, color: '#112233', rotationDeg: 60,
  }
  rememberAutoOffset(label.id, 1)
  let resolve!: (response: Awaited<ReturnType<typeof outlineText>>) => void
  vi.mocked(outlineText).mockReturnValueOnce(new Promise(done => { resolve = done }))
  const svg = await render(<CanvasThumb exportPreview page={PAGE} objects={[line, label]} />)
  expect(svg.querySelector('textPath')?.textContent).toBe('Label')
  expect(svg.querySelector('[data-thumb-path-text]')?.getAttribute('transform')).toContain('rotate(60 37 8)')
  expect(vi.mocked(outlineText).mock.calls[0][0][0]).toMatchObject({ x_mm: 2, y_mm: 3, line_width_pt: 3, rotation_deg: 60 })
  await act(async () => resolve({ ok: true, results: [{ paths: [line], auto_offset_pt: 4 }] }))
  expect(svg.querySelector('[data-thumb-outlined="pathText"] path')).toBeTruthy()
  expect(svg.querySelector('textPath')).toBeNull()
  expect(autoOffsetOf(label.id)).toBe(1)
})

describe('exportPreview（导出预览用）：文字按导出出来的样子画；不给时一字不变', () => {
  const label = {
    id: 'l',
    type: 'text',
    text: '(a)',
    x: 2,
    y: 3,
    w: 8,
    h: 5,
    sizePt: 9,
    bold: true,
    color: '#112233',
    align: 'left',
  } as CanvasObject
  const draw = async (el: React.ReactElement) => {
    await teardown()
    return render(el)
  }
  const textOf = (svg: SVGElement) => svg.querySelector('[data-thumb-text] text') as SVGTextElement

  it('不传、或显式关闭导出预览：DOM 逐字相同（画布列表 / 版本列表的示意画法）', async () => {
    const plain = (await draw(<CanvasThumb page={PAGE} objects={[label]} />)).outerHTML
    const off = (await draw(<CanvasThumb page={PAGE} objects={[label]} exportPreview={false} />)).outerHTML
    expect(off).toBe(plain)
    expect(plain).not.toContain('data-thumb-text')
  })

  it('给了：字号按 pt 折成页面 mm，粗细、颜色、字体族都取对象自己的（没设过字体族 = 文档衬线）', async () => {
    const svg = await draw(<CanvasThumb page={PAGE} objects={[label]} exportPreview />)
    const t = textOf(svg)
    expect(Number(t.getAttribute('font-size'))).toBeCloseTo((9 * 25.4) / 72, 9)
    expect(t.getAttribute('font-weight')).toBe('700')
    expect(t.getAttribute('font-style')).toBe('normal')
    expect(t.getAttribute('fill')).toBe('#112233')
    expect(t.getAttribute('style')).toContain('var(--font-doc)')
    expect(t.textContent).toBe('(a)')
    const sans = await draw(
      <CanvasThumb page={PAGE} objects={[{ ...label, fontFamily: 'sans-serif', italic: true } as CanvasObject]} exportPreview />,
    )
    expect(textOf(sans).getAttribute('style')).toContain('Helvetica')
    expect(textOf(sans).getAttribute('font-style')).toBe('italic')
  })

  it('对齐与多行：左对齐锚在左边 + 内边距，居中锚在框中线，右对齐锚在右边 − 内边距；每行一个 tspan，行盒按 lineHeight 排', async () => {
    const lines = { ...label, text: '第一行\n第二行', padding: 1, lineHeight: 1.5 } as CanvasObject
    const size = (9 * 25.4) / 72
    const at = async (align: string) => {
      const svg = await draw(<CanvasThumb page={PAGE} objects={[{ ...lines, align } as CanvasObject]} exportPreview />)
      const t = textOf(svg)
      return { anchor: t.getAttribute('text-anchor'), spans: [...t.children].map((s) => [Number(s.getAttribute('x')), Number(s.getAttribute('y')), s.textContent]) }
    }
    const left = await at('left')
    expect(left.anchor).toBe('start')
    const shift = size * TEXT_BASELINE_BELOW_CENTER_PER_MILLE / 1000
    expect(left.spans).toEqual([
      [3, expect.closeTo(3 + 1 + 0.5 * 1.5 * size + shift, 9), '第一行'],
      [3, expect.closeTo(3 + 1 + 1.5 * 1.5 * size + shift, 9), '第二行'],
    ])
    expect((await at('center')).anchor).toBe('middle')
    expect((await at('center')).spans[0][0]).toBe(6)
    expect((await at('right')).anchor).toBe('end')
    expect((await at('right')).spans[0][0]).toBe(9)
  })

  it('单行文字与竖排退路都将描边画在框内，内边距从描边内缘起算', async () => {
    const border = 0.75 * 25.4 / 72
    for (const writingMode of [undefined, 'vertical'] as const) {
      const framed = { ...label, padding: 0.5, borderColor: '#123456', writingMode } as CanvasObject
      const svg = await draw(<CanvasThumb page={PAGE} objects={[framed]} exportPreview />)
      const rect = svg.querySelector('[data-thumb-text] rect')!
      const letters = textOf(svg).querySelector('tspan')!
      expect(Number(rect.getAttribute('x'))).toBeCloseTo(label.x + border / 2)
      expect(Number(rect.getAttribute('width'))).toBeCloseTo(label.w - border)
      expect(Number(letters.getAttribute(writingMode ? 'y' : 'x'))).toBeCloseTo(
        (writingMode ? label.y : label.x) + 0.5 + border,
      )
    }
  })

  it('上下标与画布同一份 richText 解析：^{…} 画成小号抬高的一段，记号本身不画出来', async () => {
    const svg = await draw(
      <CanvasThumb page={PAGE} objects={[{ ...label, text: 'h^{-1}' } as CanvasObject]} exportPreview />,
    )
    const t = textOf(svg)
    expect(t.textContent).toBe('h-1')
    const sup = t.querySelector('tspan tspan')!
    expect(sup.textContent).toBe('-1')
    expect(Number(sup.getAttribute('font-size'))).toBeCloseTo(((9 * 25.4) / 72) * 0.62, 9)
    expect(Number(sup.getAttribute('baseline-shift'))).toBeGreaterThan(0)
  })
})

describe('标注里的公式（ADR 0152 §七）：缩略图 / 导出预览不再画 `$…$` 源码', () => {
  const formula = {
    id: 'm',
    type: 'text',
    text: 'k = $x^2$ ok',
    textFormat: 'latex',
    x: 2,
    y: 3,
    w: 60,
    h: 5,
    sizePt: 9,
    bold: false,
    color: '#112233',
    align: 'left',
  } as const
  const okBox = { ok: true, width: 2, ascent: 0.8, descent: 0.2, segments: [['M', 0, 0], ['L', 2, 0], ['Z']] }
  const stub = (result: unknown) =>
    vi.stubGlobal('fetch', async () =>
      new Response(JSON.stringify({ ok: true, results: [result] }), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    )

  beforeEach(async () => {
    const { __resetMathForTests } = await import('@/lib/mathtext')
    __resetMathForTests()
  })
  afterEach(() => vi.unstubAllGlobals())

  it('排好后：公式是 <path>（轮廓与画布同一份），两侧文字各一段，源码不再出现', async () => {
    stub(okBox)
    await teardown()
    const svg = await render(<CanvasThumb page={PAGE} objects={[formula]} exportPreview />)
    await act(async () => {
      await vi.waitFor(() => expect(svg.querySelector('path[data-thumb-math]')).not.toBeNull())
    })
    const path = svg.querySelector('path[data-thumb-math]')!
    expect(path.getAttribute('d')).toBe('M 0 0 L 2 0 Z')
    expect(path.getAttribute('fill')).toBe('#112233')
    const size = (9 * 25.4) / 72
    expect(path.getAttribute('transform')).toMatch(/scale\(/)
    expect(Number(/scale\(([\d.]+)\)/.exec(path.getAttribute('transform')!)![1])).toBeCloseTo(size, 6)
    const texts = [...svg.querySelectorAll('[data-thumb-math-line] text')].map((t) => t.textContent)
    expect(texts).toEqual(['k = ', ' ok'])
    expect(svg.textContent).not.toContain('$')
  })

  it('公式落在前一段文字之后，后一段文字紧接公式之后（宽度累计）', async () => {
    stub(okBox)
    await teardown()
    const svg = await render(<CanvasThumb page={PAGE} objects={[formula]} exportPreview />)
    await act(async () => {
      await vi.waitFor(() => expect(svg.querySelector('path[data-thumb-math]')).not.toBeNull())
    })
    const size = (9 * 25.4) / 72
    const [a, b] = [...svg.querySelectorAll<SVGTextElement>('[data-thumb-math-line] text')]
    const mx = Number(/translate\(([\d.]+) /.exec(svg.querySelector('path[data-thumb-math]')!.getAttribute('transform')!)![1])
    expect(Number(a.getAttribute('x'))).toBeCloseTo(2, 6)
    expect(mx).toBeGreaterThan(Number(a.getAttribute('x')))
    expect(Number(b.getAttribute('x'))).toBeCloseTo(mx + 2 * size, 6)
  })

  it('还没排好：照源码画（$…$）', async () => {
    vi.stubGlobal('fetch', () => new Promise<Response>(() => {}))
    await teardown()
    const svg = await render(<CanvasThumb page={PAGE} objects={[formula]} exportPreview />)
    expect(svg.querySelector('[data-thumb-math-line]')!.textContent).toBe('k = $x^2$ ok')
    expect(svg.querySelector('path[data-thumb-math]')).toBeNull()
  })

  function MathStatus() {
    return <output>{useExportPreviewStatus()}</output>
  }

  it.each([
    ['offline', 'single'], ['no_runtime', 'single'], ['child_failed: TimeoutExpired', 'single'], ['missing', 'single'],
    ['offline', 'multiline'], ['offline', 'vertical'],
  ])(
    '公式排版中断（%s / %s）：标记未完成，重试成功后画布和预览一起恢复',
    async (reason, layout) => {
      function request() {
        let resolve!: (response: Response) => void
        let reject!: (reason: unknown) => void
        const promise = new Promise<Response>((done, fail) => { resolve = done; reject = fail })
        return { promise, resolve, reject }
      }
      const first = request()
      const retry = request()
      const fetch = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(retry.promise)
      vi.stubGlobal('fetch', fetch)
      const outlined = layout !== 'single'
      // 竖排和多行会提前收到独立的导出轮廓，此时画布仍在等同一条公式。
      const objects: CanvasObject[] = [layout === 'multiline' ? { ...formula, text: 'Line 1\nk = $x^2$ ok', h: 14 }
        : layout === 'vertical' ? { ...formula, writingMode: 'vertical', h: 36 } : formula]
      if (outlined) {
        const stroke = {
          type: 'path', x: 2, y: 3, w: 4, h: 4, strokePt: 1, color: formula.color, fill: null,
          subpaths: [{ closed: false, nodes: [{ p: [0, 1] }, { p: [1, 0] }] }],
        }
        const reply = { ok: true, results: [{ paths: [stroke] }] }
        vi.mocked(outlineText).mockResolvedValueOnce(reply).mockResolvedValueOnce(reply)
      }
      const view = (attempt: number) => (
        <>
          <MathFormula src="x^2" family="serif" sizePx={12} />
          <ExportPreviewScope>
            <CanvasThumb key={attempt} page={PAGE} objects={objects} exportPreview />
            <MathStatus />
          </ExportPreviewScope>
        </>
      )
      const status = () => container.querySelector('output')?.textContent
      await render(view(0))
      expect(container.querySelectorAll('[data-thumb-outlined="text"] path')).toHaveLength(outlined ? 1 : 0)
      expect(status()).toBe('loading')
      expect(fetch).toHaveBeenCalledTimes(1)
      await act(async () => {
        if (reason === 'offline') first.reject(new TypeError('offline'))
        else first.resolve(Response.json({ ok: true, results: reason === 'missing' ? [] : [{ ok: false, error: reason }] }))
      })
      expect(status()).toBe('incomplete')
      await act(async () => root.render(<TooltipProvider>{view(0)}</TooltipProvider>))
      expect(fetch).toHaveBeenCalledTimes(1)
      await act(async () => root.render(<TooltipProvider>{view(1)}</TooltipProvider>))
      expect(status()).toBe('loading')
      expect(fetch).toHaveBeenCalledTimes(2)
      await act(async () => retry.resolve(Response.json({ ok: true, results: [okBox] })))
      expect(status()).toBe('')
      expect(container.querySelector('[data-math-state="ok"]')).not.toBeNull()
      if (outlined) expect(container.querySelectorAll('[data-thumb-outlined="text"] path')).toHaveLength(1)
      else expect(container.querySelector('path[data-thumb-math]')?.getAttribute('d')).toBe('M 0 0 L 2 0 Z')
    },
  )

  it('公式语法错误在预览和导出都保留原文，不提示重试', async () => {
    stub({ ok: false, error: 'syntax' })
    await render(<ExportPreviewScope><CanvasThumb page={PAGE} objects={[formula]} exportPreview /><MathStatus /></ExportPreviewScope>)
    expect(container.querySelector('[data-thumb-math-line]')?.textContent).toBe('k = $x^2$ ok')
    expect(container.querySelector('output')?.textContent).toBe('')
  })

  it('排不出来：照源码画（$…$），与画布同一个退路', async () => {
    stub({ ok: false, error: 'bad', width: 2, segments: [['M', 0, 0], ['Z']] })
    await teardown()
    const svg = await render(<CanvasThumb page={PAGE} objects={[formula]} exportPreview />)
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30))
    })
    expect(svg.querySelector('path[data-thumb-math]')).toBeNull()
    expect(svg.querySelector('[data-thumb-math-line]')!.textContent).toBe('k = $x^2$ ok')
  })

  it('小缩略图：画读出来的字，不是存着的串（`\\textit{}` 命令去掉，公式读成近似 Unicode）；旧写法原样', async () => {
    await teardown()
    const small = { ...formula, text: 'a \\textit{b} $x^2$, $\\sigma=\\frac{F}{A}$' } as CanvasObject
    expect((await render(<CanvasThumb page={PAGE} objects={[small]} />)).querySelector('text')!.textContent).toBe(
      'a b x², σ=F/A',
    )
    // 草图里没有 textFormat 的旧标注：原样
    await teardown()
    const legacy = { ...formula, textFormat: undefined, text: '\\textit{b}' } as CanvasObject
    expect((await render(<CanvasThumb page={PAGE} objects={[legacy]} />)).querySelector('text')!.textContent).toBe('\\textit{b}')
  })

  it('小缩略图的字用 --font-glance：Segoe UI 在前（Windows 上上下标不回退到衬线），其后才是界面栈', async () => {
    await teardown()
    const small = { ...formula, text: 'E $E_a$' } as CanvasObject
    const t = (await render(<CanvasThumb page={PAGE} objects={[small]} />)).querySelector('text')!
    expect(t.getAttribute('style')).toContain('var(--font-glance)')
    const css = readFileSync(`${process.cwd()}/src/index.css`, 'utf8') // vitest 在 web/ 下跑
    expect(/--font-glance:\s*([^;]+);/.exec(css)?.[1].trim()).toBe("'Segoe UI', var(--font-sans)")
  })
})

describe('面板的裁剪 / 旋转 / 翻转：导出预览与画布一致（用户反馈：裁短的照片在整版预览里仍是整张）', () => {
  const draw = async (objs: unknown) => {
    await teardown()
    return render(<CanvasThumb page={PAGE} objects={objs as never} flush pxWidth={600} />)
  }

  it('裁剪：整图按未裁剪尺寸摆放、裁到面板框（只露裁剪那块），落位不变；取图档位按整图宽度', async () => {
    const svg = await draw([
      { id: 'p', type: 'panel', fileId: 'Fig1.pdf', x: 10, y: 20, w: 30, h: 40, crop: { x: 0.25, y: 0.1, w: 0.5, h: 0.8 } },
    ])
    const img = svg.querySelector('image[data-thumb-panel]') as SVGImageElement
    expect(img.hasAttribute('data-thumb-crop')).toBe(true)
    // 整图 60 × 50，左上角在 (10 − 0.25×60, 20 − 0.1×50)
    expect([img.getAttribute('x'), img.getAttribute('y'), img.getAttribute('width'), img.getAttribute('height')].map(Number)).toEqual([-5, 15, 60, 50])
    const id = /url\(#(.+)\)/.exec(img.getAttribute('clip-path') ?? '')?.[1]
    const rect = svg.querySelector(`clipPath[id="${id}"] rect`)!
    expect([rect.getAttribute('x'), rect.getAttribute('y'), rect.getAttribute('width'), rect.getAttribute('height')]).toEqual(['10', '20', '30', '40'])
    // 面板占页宽 30/150、整图宽 60 → 600 px 舞台上整图约 240 px：比按裁后宽度（120 px）取的档位高
    const crisp = Number(/w=(\d+)/.exec(img.getAttribute('href') ?? '')?.[1])
    const plainSvg = await draw([{ id: 'p', type: 'panel', fileId: 'Fig1.pdf', x: 10, y: 20, w: 30, h: 40 }])
    const plainW = Number(/w=(\d+)/.exec(plainSvg.querySelector('image')?.getAttribute('href') ?? '')?.[1])
    expect(crisp).toBeGreaterThan(plainW)
  })

  it('旋转 90°：内容框宽高对调、绕包围盒中心旋转；翻转在中心处镜像', async () => {
    const svg = await draw([{ id: 'p', type: 'panel', fileId: 'Fig1.pdf', x: 0, y: 0, w: 40, h: 20, rotation: 90, flipH: true }])
    const img = svg.querySelector('image[data-thumb-panel]')!
    expect([img.getAttribute('x'), img.getAttribute('y'), img.getAttribute('width'), img.getAttribute('height')]).toEqual(['10', '-10', '20', '40'])
    const t = img.parentElement!.getAttribute('transform') ?? ''
    expect(t).toContain('rotate(90 20 10)')
    expect(t).toContain('scale(-1 1)')
  })

  it('没有裁剪 / 旋转 / 翻转 / 透明度：仍是一张平铺的 image（与从前逐字节相同）', async () => {
    const svg = await draw([{ id: 'p', type: 'panel', fileId: 'Fig1.pdf', x: 1, y: 2, w: 30, h: 40 }])
    const img = svg.querySelector('image[data-thumb-panel]')!
    expect(img.hasAttribute('transform') || img.parentElement!.hasAttribute('transform')).toBe(false)
    expect(img.getAttribute('x')).toBe('1')
  })
})
