/**
 * `composeTimelineThumb` 的两遍合成（Codex #679 P1 追加，评审 r4141856781）。
 *
 * 根因：「这条标注要不要画」不能在拍节点那一刻靠「面板此刻手里有没有 SVG 字段」猜——
 * 手里有 SVG 字段，到这里也可能解析 / 解码失败，退到合成时才现取的 render（那张图已经
 * 烙进标注了）。判据必须挂在**这个面板最终实际选中的图源**上，而那要等 `renderPanelLayer`
 * 真的预渲染完那个面板才知道。所以 `composeTimelineThumb` 先预渲染全部面板，再按文档原顺序叠放，
 * `bakedInto` 里的标注按各自面板的结局（`'svg'` 才画、`'live'` / `'none'` 不画）决定画不画，
 * 但不挪位置（第三轮，见文件末尾的叠放次序用例）。
 *
 * jsdom 不实现 `HTMLCanvasElement.getContext()` / `toBlob()`，也不会真的解码图片——这里
 * 用一套最小的假 canvas / 假 Image 顶上，只关心**控制流**：`ctx.fillText` 有没有被调用、
 * 调用时的文字是什么，不关心真的画出来的像素长什么样（真实像素只有 e2e 才量得到，见
 * `e2e/layout-timeline.spec.ts`）。「SVG 解析失败」直接用非法 XML 字符串触发
 * `sizedSvgMarkup` 返回 `null`（`timelineThumb.test.ts` 已经在测这个纯函数本身）；
 * 「SVG 解码失败」在真浏览器里是另一条路（`Image.decode()` 拒绝），但落到 `renderPanelLayer`
 * 里是同一个分支（`loadFrom('svg', …)` 返回 `null`），控制流上不需要分开模拟。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { composeTimelineThumb, type BakedAnnotations, type ThumbSources } from './timelineThumb'
import { emptyDocument, type CanvasObject, type PanelObject, type TextObject } from '@/types/document'

const VALID_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'
/** 标签不闭合：`DOMParser` 解析出 `parsererror`，`sizedSvgMarkup` 返回 `null`（见 timelineThumb.test.ts） */
const INVALID_SVG = '<svg><rect></svg>'

const panel = (id: string, x: number, overrides: Partial<PanelObject> = {}): PanelObject => ({
  id,
  type: 'panel',
  fileId: `${id}.pdf`,
  fileKind: 'pdf',
  nativeW: 80,
  nativeH: 60,
  overrides: [],
  x,
  y: 0,
  w: 80,
  h: 60,
  ...overrides,
})

const text = (id: string, label: string, x: number): TextObject => ({
  id,
  type: 'text',
  text: label,
  sizePt: 9,
  bold: false,
  color: '#000',
  align: 'left',
  x,
  y: 10,
  w: 20,
  h: 8,
})

/** 记录每次 `fillText` 的第一个参数（文字内容）——够用来判「这条标注画没画」 */
let fillTextCalls: string[] = []
/** 叠放次序的事件流：`draw:<面板 id>`（面板层合成上主画布）/ `text:<文字>`（标注文字画上主画布） */
let events: string[] = []
let blobCounter = 0
/** blob: 地址 → 那份 SVG 文本（`<title>` 里写着面板 id），让假 Image 知道自己画的是哪个面板 */
let blobText = new Map<string, string>()

class TextBlob extends Blob {
  readonly text0: string
  constructor(parts: BlobPart[], opts?: BlobPropertyBag) {
    super(parts, opts)
    this.text0 = typeof parts[0] === 'string' ? parts[0] : ''
  }
}

const tagOf = (src: string): string => {
  const svg = blobText.get(src)
  if (svg != null) return /<title>([^<]*)<\/title>/.exec(svg)?.[1] ?? ''
  return src.slice(src.lastIndexOf('/') + 1)
}

class FakeImage {
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  naturalWidth = 100
  naturalHeight = 100
  tag = ''
  private _src = ''
  decode(): Promise<void> {
    return Promise.resolve()
  }
  get src(): string {
    return this._src
  }
  set src(v: string) {
    this._src = v
    this.tag = tagOf(v)
    // 真实浏览器里 onload 也是异步到来的；用微任务模拟，不需要假计时器
    queueMicrotask(() => this.onload?.())
  }
}

let bitmapDraw: ((src: unknown, x: number, y: number, w: number, h: number) => void) | undefined

function fakeCtx(el: HTMLCanvasElement): unknown {
  return {
    canvas: el,
    fillStyle: '',
    strokeStyle: '',
    lineWidth: 1,
    globalAlpha: 1,
    font: '',
    textAlign: 'left',
    textBaseline: 'alphabetic',
    save() {},
    restore() {},
    translate() {},
    rotate() {},
    scale() {},
    beginPath() {},
    moveTo() {},
    lineTo() {},
    stroke() {},
    fill() {},
    ellipse() {},
    fillRect() {},
    strokeRect() {},
    // 画在面板层上的是图（记下是哪个面板）；层合成到主画布是 canvas
    drawImage(src: unknown, x: number, y: number, w: number, h: number) {
      if (!(src instanceof FakeImage) && !(src instanceof HTMLCanvasElement)) bitmapDraw?.(src, x, y, w, h)
      if (src instanceof FakeImage) el.dataset.tag = src.tag
      // 最后「从主画布裁出内容区域」那一下（只拍内容，`contentBox`）不是叠放：主画布从不带 tag，不记
      else if (src instanceof HTMLCanvasElement && src.dataset.tag !== undefined) events.push(`draw:${src.dataset.tag}`)
    },
    fillText(t: string) {
      fillTextCalls.push(t)
      events.push(`text:${t}`)
    },
    // 全部当「画上了」（非透明）：`layerIsBlank` 不会把任何一路误判成白画
    getImageData(_x: number, _y: number, w: number, h: number) {
      const data = new Uint8ClampedArray(Math.max(1, w) * Math.max(1, h) * 4)
      for (let i = 3; i < data.length; i += 4) data[i] = 255
      return { data }
    },
  }
}

let origGetContext: typeof HTMLCanvasElement.prototype.getContext
let origToBlob: typeof HTMLCanvasElement.prototype.toBlob
let origImage: typeof Image
let origCreateObjectURL: typeof URL.createObjectURL
let origRevokeObjectURL: typeof URL.revokeObjectURL
let origBlob: typeof Blob

beforeEach(() => {
  fillTextCalls = []
  events = []
  blobText = new Map()
  blobCounter = 0
  origGetContext = HTMLCanvasElement.prototype.getContext
  origToBlob = HTMLCanvasElement.prototype.toBlob
  origImage = globalThis.Image
  origCreateObjectURL = URL.createObjectURL
  origRevokeObjectURL = URL.revokeObjectURL
  origBlob = globalThis.Blob
  globalThis.Blob = TextBlob as unknown as typeof Blob
  HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement) {
    return fakeCtx(this)
  } as typeof HTMLCanvasElement.prototype.getContext
  HTMLCanvasElement.prototype.toBlob = function (cb: BlobCallback) {
    cb(new Blob(['x'], { type: 'image/webp' }))
  }
  globalThis.Image = FakeImage as unknown as typeof Image
  URL.createObjectURL = vi.fn((b: Blob) => {
    const u = `blob:fake-${blobCounter++}`
    blobText.set(u, (b as TextBlob).text0 ?? '')
    return u
  })
  URL.revokeObjectURL = vi.fn()
})

afterEach(() => {
  HTMLCanvasElement.prototype.getContext = origGetContext
  HTMLCanvasElement.prototype.toBlob = origToBlob
  globalThis.Image = origImage
  URL.createObjectURL = origCreateObjectURL
  URL.revokeObjectURL = origRevokeObjectURL
  globalThis.Blob = origBlob
})

/** 拼一份最小文档 + 跑一次合成；断言只看 `fillTextCalls` */
async function compose(objects: CanvasObject[], sources: ThumbSources, bakedInto?: BakedAnnotations) {
  const doc = { ...emptyDocument(), objects }
  const out = await composeTimelineThumb(doc, sources, bakedInto)
  expect(out, '合成失败（fakeCtx / FakeImage 没顶上，看 getContext / toBlob 是否被跳过）').not.toBeNull()
  return fillTextCalls
}

describe('归档 PNG 的时间线缩略图', () => {
  const input = () => {
    const blob = new Blob(['<title>frozen</title>'], { type: 'image/png' })
    const sources: ThumbSources = new Map([['p', { png: Promise.resolve(blob), url: 'test://other/live' }]])
    return { blob, sources }
  }
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    bitmapDraw = undefined
  })

  it('只画这一版的像素，按位图原尺寸裁剪，画完恰好释放一次', async () => {
    const { blob, sources } = input()
    const bmp = { width: 400, height: 312, close: vi.fn(() => events.push('release')) }
    const decode = vi.fn().mockResolvedValue(bmp)
    vi.stubGlobal('createImageBitmap', decode)
    const draw = vi.fn(() => events.push('bitmap'))
    bitmapDraw = draw
    await compose([panel('p', 0)], sources)
    expect(decode).toHaveBeenCalledExactlyOnceWith(blob)
    expect(draw).toHaveBeenCalledWith(bmp, 0, 0, 400, 312)
    expect(bmp.close).toHaveBeenCalledOnce()
    expect(events).toEqual(['bitmap', 'release'])
    expect(URL.createObjectURL).not.toHaveBeenCalled()
  })

  it('画布拒绝绘制时仍然释放', async () => {
    const bmp = { width: 400, height: 312, close: vi.fn() }
    vi.stubGlobal('createImageBitmap', vi.fn().mockResolvedValue(bmp))
    bitmapDraw = () => { throw new Error('canvas unavailable') }
    const doc = { ...emptyDocument(), objects: [panel('p', 0)] }
    await composeTimelineThumb(doc, input().sources)
    expect(bmp.close).toHaveBeenCalledOnce()
    expect(events).not.toContain('draw:live')
  })

  it.each(['missing', 'rejected'] as const)('位图解码 %s 时只用冻结的原件重试并撤销网址', async (mode) => {
    const { blob, sources } = input()
    vi.stubGlobal('createImageBitmap', mode === 'missing' ? undefined : vi.fn().mockRejectedValue(new Error('decode')))
    await compose([panel('p', 0)], sources)
    expect(URL.createObjectURL).toHaveBeenCalledExactlyOnceWith(blob)
    expect(events).toEqual(['draw:frozen'])
    expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:fake-0')
  })

  it('备用图片 onload 后解码无响应也会超时，释放冻结图源', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('createImageBitmap', undefined)
    const decode = vi.spyOn(FakeImage.prototype, 'decode').mockImplementationOnce(() => new Promise(() => {}))
    try {
      const doc = { ...emptyDocument(), objects: [panel('p', 0)] }
      const result = composeTimelineThumb(doc, input().sources)
      await vi.advanceTimersByTimeAsync(2600)
      expect(decode).toHaveBeenCalledOnce()
      expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:fake-0')
      expect(await result).not.toBeNull()
      expect(events).toEqual([])
    } finally {
      decode.mockRestore()
    }
  })

  it('超时后交回的位图直接释放，不重新画入时间线', async () => {
    vi.useFakeTimers()
    const bmp = { width: 400, height: 312, close: vi.fn() }
    let deliver!: () => void
    const decode = vi.fn(() => new Promise((resolve) => { deliver = () => resolve(bmp) }))
    vi.stubGlobal('createImageBitmap', decode)
    bitmapDraw = vi.fn()
    const doc = { ...emptyDocument(), objects: [panel('p', 0)] }
    const result = composeTimelineThumb(doc, input().sources)
    await vi.advanceTimersByTimeAsync(2600)
    expect(decode).toHaveBeenCalledOnce()
    expect(await result).not.toBeNull()
    expect(bmp.close).not.toHaveBeenCalled()
    deliver()
    await vi.advanceTimersByTimeAsync(1)
    expect(bmp.close).toHaveBeenCalledOnce()
    expect(bitmapDraw).not.toHaveBeenCalled()
    expect(events).toEqual([])
  })
})

describe('composeTimelineThumb：写回烙进面板的标注按面板实际选中的图源判定（Codex #679 P1）', () => {
  it('a) 面板 SVG 成功：标注画一次（叠在 SVG 上）；普通标注不受影响', async () => {
    const objects = [panel('pA', 0), text('tA', 'A-note', 0), text('tPlain', 'plain', 40)]
    const sources: ThumbSources = new Map([['pA', { svg: VALID_SVG }]])
    const bakedInto: BakedAnnotations = new Map([['tA', 'pA']])
    const drawn = await compose(objects, sources, bakedInto)
    expect(drawn.filter((t) => t === 'A-note')).toHaveLength(1)
    expect(drawn).toContain('plain')
  })

  it('b) 面板有 SVG 但解析失败、退回 render：带 bakedInto 的标注不画；普通标注仍照画', async () => {
    const objects = [panel('pB', 0), text('tB', 'B-note', 0), text('tPlain', 'plain', 40)]
    const sources: ThumbSources = new Map([['pB', { svg: INVALID_SVG, url: 'test://render/pB' }]])
    const bakedInto: BakedAnnotations = new Map([['tB', 'pB']])
    const drawn = await compose(objects, sources, bakedInto)
    expect(drawn).not.toContain('B-note')
    expect(drawn).toContain('plain')
  })

  it('c) 面板只有 render（没有 SVG 字段）：带 bakedInto 的标注不画；普通标注仍照画', async () => {
    const objects = [panel('pC', 0), text('tC', 'C-note', 0), text('tPlain', 'plain', 40)]
    const sources: ThumbSources = new Map([['pC', { url: 'test://render/pC' }]])
    const bakedInto: BakedAnnotations = new Map([['tC', 'pC']])
    const drawn = await compose(objects, sources, bakedInto)
    expect(drawn).not.toContain('C-note')
    expect(drawn).toContain('plain')
  })

  it('d) 同一节点里混合 a 和 b：各面板的标注各自按各自的结局判定，不串', async () => {
    const objects = [
      panel('pA', 0),
      text('tA', 'A-note', 0),
      panel('pB', 100),
      text('tB', 'B-note', 100),
    ]
    const sources: ThumbSources = new Map([
      ['pA', { svg: VALID_SVG }],
      ['pB', { svg: INVALID_SVG, url: 'test://render/pB' }],
    ])
    const bakedInto: BakedAnnotations = new Map([
      ['tA', 'pA'],
      ['tB', 'pB'],
    ])
    const drawn = await compose(objects, sources, bakedInto)
    expect(drawn).toContain('A-note')
    expect(drawn).not.toContain('B-note')
  })

  it('对照：没有 bakedInto（普通节点）——所有标注一律照画，行为不变', async () => {
    const objects = [panel('pA', 0), text('tA', 'A-note', 0)]
    const sources: ThumbSources = new Map([['pA', { svg: VALID_SVG }]])
    const drawn = await compose(objects, sources)
    expect(drawn).toContain('A-note')
  })
})

/** 带面板 id 的 SVG：假 Image 靠 `<title>` 认出这一层画的是哪个面板 */
const svgOf = (id: string) =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><title>${id}</title><rect width="10" height="10"/></svg>`

describe('composeTimelineThumb：写回标注跟着所属面板叠放（Codex #679 P1 第三、四轮，r4145733192 / r4145837912）', () => {
  it('标注在 doc.objects 里排在重叠面板 B 之前、A 的冻结 SVG 成功：标注被 B 盖住（画在 B 之前）', async () => {
    const objects = [panel('pA', 0), text('tA', 'A-note', 0), panel('pB', 0)]
    const sources: ThumbSources = new Map([
      ['pA', { svg: svgOf('pA') }],
      ['pB', { svg: svgOf('pB') }],
    ])
    await compose(objects, sources, new Map([['tA', 'pA']]))
    expect(events).toEqual(['draw:pA', 'text:A-note', 'draw:pB'])
  })

  it('标注排在 B 之后（第四轮改判）：标注属于 A，跟着 A 的位置走，仍被 B 盖住', async () => {
    const objects = [panel('pA', 0), panel('pB', 0), text('tA', 'A-note', 0)]
    const sources: ThumbSources = new Map([
      ['pA', { svg: svgOf('pA') }],
      ['pB', { svg: svgOf('pB') }],
    ])
    await compose(objects, sources, new Map([['tA', 'pA']]))
    expect(events).toEqual(['draw:pA', 'text:A-note', 'draw:pB'])
  })

  it('标注排在自己面板 A 之前、A 冻结 SVG 成功（第四轮，r4145837912）：标注并入 A，画在 A 之上', async () => {
    const objects = [text('tA', 'A-note', 0), panel('pA', 0)]
    const sources: ThumbSources = new Map([['pA', { svg: svgOf('pA') }]])
    await compose(objects, sources, new Map([['tA', 'pA']]))
    expect(events).toEqual(['draw:pA', 'text:A-note'])
  })

  it('标注排在 A 之前、B 在 A 之后：A+标注整体仍被 B 盖住（后面的对象盖合成层）', async () => {
    const objects = [text('tA', 'A-note', 0), panel('pA', 0), panel('pB', 0)]
    const sources: ThumbSources = new Map([
      ['pA', { svg: svgOf('pA') }],
      ['pB', { svg: svgOf('pB') }],
    ])
    await compose(objects, sources, new Map([['tA', 'pA']]))
    expect(events).toEqual(['draw:pA', 'text:A-note', 'draw:pB'])
  })

  it('fallback 已烙标注：A 退到 render 时，无论标注在 B 之前还是之后都不重复画', async () => {
    for (const objects of [
      [panel('pA', 0), text('tA', 'A-note', 0), panel('pB', 0)],
      [panel('pA', 0), panel('pB', 0), text('tA', 'A-note', 0)],
      [text('tA', 'A-note', 0), panel('pA', 0), panel('pB', 0)],
    ]) {
      events = []
      const sources: ThumbSources = new Map([
        ['pA', { svg: INVALID_SVG, url: 'test://render/pA' }],
        ['pB', { svg: svgOf('pB') }],
      ])
      await compose(objects, sources, new Map([['tA', 'pA']]))
      expect(events).toEqual(['draw:pA', 'draw:pB'])
    }
  })
})

describe('composeTimelineThumb：只拍页面上有内容的那块（beta 0.19.3b4 反馈：单图编辑没有「页面」）', () => {
  it('面板只占页面一角：结果带上拍的是哪一块（mm），后端据此记下、显示据此摆放', async () => {
    const doc = { ...emptyDocument(), objects: [panel('pA', 0)] }
    const out = await composeTimelineThumb(doc, new Map([['pA', { svg: VALID_SVG }]]))
    expect(out?.box).toBeDefined()
    const b = out!.box!
    expect(b.x).toBeLessThanOrEqual(0)
    expect(b.x + b.w).toBeGreaterThanOrEqual(80)
    expect(b.w).toBeLessThan(doc.page.w)
  })

  it('面板铺满页面：整页，不带 box（与只拍整页时一样）', async () => {
    const base = emptyDocument()
    const doc = {
      ...base,
      objects: [panel('pA', 0, { w: base.page.w, h: base.page.h })],
    }
    const out = await composeTimelineThumb(doc, new Map([['pA', { svg: VALID_SVG }]]))
    expect(out).not.toBeNull()
    expect(out!.box).toBeUndefined()
  })
})
