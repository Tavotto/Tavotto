import { TIMELINE_THUMB_PX, captureMomentThumb, type PanelSource, type ThumbSources } from '@/lib/momentCapture'
export type { PanelSource, ThumbSources } from '@/lib/momentCapture'
import { currentProjectId } from '@/lib/session'
import { contentBox, type ThumbBox } from '@/lib/versionThumbBox'
import { applyPanelTransform, panelContentTransform } from '@/lib/panelTransform'
import { strokeOpacityOf } from '@/lib/shapeGeometry'
import type { CanvasObject, FigureDocument, PanelObject } from '@/types/document'
import { readPath, shapeStrokeOn } from '@/types/document'
import { pathD, pathGeometry } from '@/lib/pathGeom'

/**
 * 时间线节点的缩略图（ADR 0101）：拍节点**那一刻**画布的样子，合成成一张小位图。
 *
 * 为什么不是列表草图（`CanvasThumb`）：草图画的是**当前磁盘上的素材**，两个图内
 * 布局完全不同的节点长得一模一样；而这里取的是 renderStore 里当时各面板**带着
 * overrides** 的那份 SVG——用户在编辑器里看到的就是它。为什么不是后端出图：那是
 * 每个节点一轮 matplotlib，2 分钟一次的自动节点付不起。
 *
 * 这是**近似**，不是导出预览：文字按页面字号画在同一个位置、形状画轮廓，面板的
 * 裁剪 / 旋转 / 透明度照做，别的细节（箭头头部、虚线）不画。一个面板既没有 SVG
 * 也拿不到素材图时留白，不报错。
 *
 * 任何一步失败（解码不了、canvas 被 taint、编码不出）都返回 `null`——没有缩略图
 * 的节点在列表里退回草图，拍节点这件事本身绝不因为缩略图失败。
 */

/**
 * 缩略图的长边（px）。只拍页面上有内容的那块（`contentBox`）——单图编辑没有「页面」，
 * 整页拍的话图常常只占一角；竖线条浮卡按 2× 屏约 400 px 显示，所以比列表行要的大。
 * 定义在 `lib/momentCapture.ts`（时间线快照与缩略图合成共用同一个数）。
 */
/** 为了裁出内容区域先按整页画的那张画布，长边不超过它（内容极小、页面极大时降分辨率） */
const TIMELINE_THUMB_PAGE_MAX_PX = 4096
/** 后端单张上限（`VERSION_THUMB_MAX_BYTES` 256 KiB）留点余量：超了就缩一档再编 */
const TIMELINE_THUMB_MAX_BYTES = 240 * 1024
/** 一张图最多等多久（素材图要走网络）；超时就用已经画上去的部分。 */
const IMAGE_TIMEOUT_MS = 2500
const MM_PER_PT = 25.4 / 72

export interface TimelineThumb {
  blob: Blob
  type: 'image/webp' | 'image/png'
  /** 拍的是页面的哪一块（mm）；整页时缺席 */
  box?: ThumbBox
}

/**
 * 把一份 SVG 串变成能当图片画的那份：根元素的 width / height 给成像素（去掉宽高的那份没有
 * 固有尺寸）、`preserveAspectRatio="none"`，拿掉按容器铺满的 style。
 *
 * **解析后在根元素上 setAttribute，不拼字符串**（Codex #679）：renderStore 里的 SVG 经
 * `prepareSvg` 已经带着 `preserveAspectRatio`，再往 `<svg` 后面拼一份，根元素上就有两个同名
 * 属性——XML 里这是错误，浏览器整份拒收，面板于是一律退回素材图，带 overrides 的样子全丢了。
 * 解析不了（不是合法 XML）就返回 `null`，由调用方换素材图那一路。
 */
export function sizedSvgMarkup(svg: string, w: number, h: number): string | null {
  const doc = new DOMParser().parseFromString(svg, 'image/svg+xml')
  const root = doc.documentElement
  if (!root || root.nodeName !== 'svg' || doc.getElementsByTagName('parsererror').length) return null
  root.setAttribute('width', String(Math.max(1, Math.round(w))))
  root.setAttribute('height', String(Math.max(1, Math.round(h))))
  root.setAttribute('preserveAspectRatio', 'none')
  root.removeAttribute('style')
  return new XMLSerializer().serializeToString(doc)
}

function svgImageSource(svg: string, w: number, h: number): string | null {
  const sized = sizedSvgMarkup(svg, w, h)
  return sized == null ? null : URL.createObjectURL(new Blob([sized], { type: 'image/svg+xml' }))
}

/**
 * 载入并**解码完**再交出去：`onload` 只说字节到了，不保证解码好了——内存缓存里的图
 * `onload` 立刻就来，WebKit 上紧接着 `drawImage` 可能什么都画不上（Windows 的 WebKit
 * 在 CI 上量到过：同一个素材图，前一个节点画上了、下一个节点只剩文字）。`decode()` 等到
 * 真的能画；不支持或解码失败就照旧交出去，由画完之后的「白画了」判据兜底。
 */
function loadImage(src: string, timeout = IMAGE_TIMEOUT_MS): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const img = new Image()
    const finish = (result: HTMLImageElement | null) => {
      window.clearTimeout(timer)
      img.onload = img.onerror = null
      resolve(result)
    }
    // onload 以后 decode 也可能悬挂，整个过程共用同一个上限。
    const timer = window.setTimeout(() => finish(null), timeout)
    img.onload = () => {
      void (img.decode ? img.decode() : Promise.resolve()).catch(() => undefined).then(() => finish(img))
    }
    img.onerror = () => finish(null)
    img.src = src
  })
}

type LayerImage = { img: HTMLImageElement | ImageBitmap; release?: () => void }

async function loadObjectImage(url: string, timeout = IMAGE_TIMEOUT_MS): Promise<LayerImage | null> {
  let img: HTMLImageElement | null = null
  const release = () => URL.revokeObjectURL(url)
  try {
    img = await loadImage(url, timeout)
    return img ? { img, release } : null
  } finally {
    if (!img) release()
  }
}

// 时间线每次切换都可能有新的一版。直接解码冻结的 PNG，画完即可释放，
// 不把每一版都变成浏览器需要缓存的 data URL。解码失败仍只取同一份字节。
async function loadSnapshot(blob: Blob, retry: boolean): Promise<LayerImage | null> {
  const deadline = performance.now() + IMAGE_TIMEOUT_MS
  if (!retry && blob.type === 'image/png' && typeof createImageBitmap === 'function') {
    let expired = false
    const bitmap = await new Promise<ImageBitmap | null>((resolve) => {
      const timer = window.setTimeout(() => {
        expired = true
        resolve(null)
      }, IMAGE_TIMEOUT_MS)
      void Promise.resolve().then(() => createImageBitmap(blob)).then((image) => {
        window.clearTimeout(timer)
        if (expired) image.close()
        else resolve(image)
      }, () => {
        window.clearTimeout(timer)
        resolve(null)
      })
    })
    if (bitmap) return { img: bitmap, release: () => bitmap.close() }
    if (expired) return null
  }
  const remaining = deadline - performance.now()
  return remaining > 0 ? loadObjectImage(URL.createObjectURL(blob), remaining) : null
}

/**
 * 一份图源：`svg` 是矢量正文，`url` 是可寻址的位图地址；`png` 是算好才回来的位图
 * （历史 Figure / 归档快照那条路要发一次请求，不能在拍的当下同步取到）。
 * 形状的出处是 `lib/momentCapture.ts`（`renderStore` 从那里拿同一份类型，环因此不成环）。
 * 各面板图源在发起那一刻由 `captureMomentThumb`（renderStore 注入的那份）同步冻结——
 * 关项目 / 切项目那一刻打的节点，晚一步取就会画进另一个项目的同名素材。
 */

/**
 * e2e 的诊断（只在 e2e 注入了 `__TAVOTTO_THUMB_TRACE__` 数组时记）：每个面板走了哪条路、
 * 结果如何。缩略图画不出面板时，用例把它带进失败信息——量不到的维度先让它说出口。
 */
function trace(entry: Record<string, unknown>): void {
  const sink = (window as unknown as { __TAVOTTO_THUMB_TRACE__?: unknown[] }).__TAVOTTO_THUMB_TRACE__
  if (Array.isArray(sink)) sink.push(entry)
}

async function loadFrom(
  kind: 'svg' | 'url',
  source: NonNullable<PanelSource>,
  wPx: number,
  hPx: number,
  retry = false,
): Promise<LayerImage | null> {
  if (kind === 'svg') {
    if (!source.svg) return null
    const url = svgImageSource(source.svg, wPx, hPx)
    if (!url) return null
    return loadObjectImage(url)
  }
  // 算好才回来的位图（历史 Figure / 归档快照）优先：它就是那一版该有的样子。
  // 重试参数只对可寻址的 url 有意义——`png` 是一次性 Promise，重发不出去
  const url = source.png ? await source.png : source.url
  if (!url) return null
  if (typeof url !== 'string') return loadSnapshot(url, retry)
  const img = await loadImage(retry && !source.png ? `${url}${url.includes('?') ? '&' : '?'}thumbRetry=1` : url)
  return img ? { img } : null
}

/**
 * 这一路是不是**白画了**：在一张单独的透明图层上画，量这一层有没有任何一个像素不透明。
 * 不能拿「画完之后主画布变没变」来判：两张不透明、内容相同的面板完全重叠时，上层画上去
 * 主画布一个像素都不变，会被误判成白画、退回素材图（Codex #679）。量不了（图层被 taint）
 * 就当画上了。
 */
function layerIsBlank(layer: HTMLCanvasElement): boolean {
  try {
    const px = layer.getContext('2d')!.getImageData(0, 0, layer.width, layer.height).data
    for (let i = 3; i < px.length; i += 4) if (px[i] !== 0) return false
    return true
  } catch {
    return false
  }
}

/**
 * 一个面板缩略图最终**实际画出来**用的是哪一路图源：
 * - `'svg'`——写回前就已经冻结在手里的那份（renderStore 里的，不含标注写回烙进去的内容）；
 * - `'live'`——合成这一刻才现取的兜底（素材图 / render URL），`'svg'` 没能用上时才会退到这里；
 * - `'none'`——两路都没画上（无来源、载入失败、白画）。
 *
 * 「有没有 SVG 字段」判断不出这个结局——手里有 SVG 字段但解析 / 解码失败，一样会退到
 * `'live'`（Codex #679 P1 追加，见 `composeTimelineThumb` 的 `bakedInto`）。
 */
export type PanelDrawOutcome = 'svg' | 'live' | 'none'

/**
 * 把一个面板预渲染到一张与缩略图同尺寸的透明图层上（不透明度留到合成时再乘），并报告
 * 实际用了哪一路图源。这一步**不碰主画布**：合成器先把全部面板预渲染完（结局全齐），
 * 再按 `doc.objects` 的原顺序把图层 / 标注 / 形状叠上去（Codex #679 P1 第三轮）。
 */
async function renderPanelLayer(
  o: PanelObject,
  canvas: HTMLCanvasElement,
  scale: number,
  source: PanelSource,
): Promise<{ layer: HTMLCanvasElement | null; outcome: PanelDrawOutcome }> {
  const x = o.x * scale
  const y = o.y * scale
  const w = o.w * scale
  const h = o.h * scale
  // 旋转 / 翻转与画布同一份（`lib/panelTransform`）：先在内容空间翻转，再旋转落位
  const transform = panelContentTransform(o)
  const rot = transform.rotate
  // 旋转 90/270 时内容的显示尺寸与落位包围盒互换
  const [cw, ch] = rot === 90 || rot === 270 ? [h, w] : [w, h]
  const crop = o.crop
  const fullW = cw / (crop?.w ?? 1)
  const fullH = ch / (crop?.h ?? 1)
  if (!source) {
    trace({ panel: o.id, result: 'no-source' })
    return { layer: null, outcome: 'none' }
  }
  const steps: string[] = []
  let outcome: PanelDrawOutcome = 'none'
  let result: HTMLCanvasElement | null = null
  // SVG → 素材图 → 素材图再取一次（绕开内存缓存里那张画不上的，新发一个请求）
  const attempts = [['svg', false], ['url', false], ['url', true]] as const
  for (const [kind, retry] of attempts) {
    // 再取一次只在素材图那一路没画上（白画了 / 载入失败）时
    if (retry && !steps.some((st) => st === 'url:blank' || st === 'url:load-failed')) break
    const got = await loadFrom(kind, source, fullW * 2, fullH * 2, retry)
    if (!got) {
      // 冻结位图已尝试了所有可用解码器，不能再拿素材网址或重开一轮超时。
      if (kind === 'url' && source.png) {
        steps.push('url:load-failed')
        break
      }
      if (source[kind]) steps.push(`${kind}${retry ? '-retry' : ''}:load-failed`)
      continue
    }
    const { img } = got
    const layer = document.createElement('canvas')
    try {
      const nw = ('naturalWidth' in img ? img.naturalWidth : img.width) || fullW
      const nh = ('naturalHeight' in img ? img.naturalHeight : img.height) || fullH
      layer.width = canvas.width
      layer.height = canvas.height
      const lctx = layer.getContext('2d')
      if (!lctx) break
      lctx.translate(x + w / 2, y + h / 2)
      applyPanelTransform(lctx, transform)
      lctx.drawImage(
        img,
        (crop?.x ?? 0) * nw,
        (crop?.y ?? 0) * nh,
        (crop?.w ?? 1) * nw,
        (crop?.h ?? 1) * nh,
        -cw / 2,
        -ch / 2,
        cw,
        ch,
      )
    } finally {
      got.release?.()
    }
    // 这一层一个不透明像素都没有 = 这一路白画了（解码出了一张空图）：换下一路
    if (layerIsBlank(layer)) {
      steps.push(`${kind}${retry ? '-retry' : ''}:blank`)
      continue
    }
    steps.push(`${kind}${retry ? '-retry' : ''}:ok`)
    // 只有冻结在手里的 SVG 算 `'svg'`；素材图 / render 兜底一律 `'live'`——哪怕
    // `source.svg` 本来就有，这一路是从「svg 解析 / 解码失败之后落到这里」的
    outcome = kind === 'svg' ? 'svg' : 'live'
    result = layer
    break
  }
  trace({ panel: o.id, steps })
  return { layer: result, outcome }
}

/** 画一个非面板对象（文字 / 形状 / 箭头）到主画布；面板走 `renderPanelLayer` */
function drawObject(ctx: CanvasRenderingContext2D, o: Exclude<CanvasObject, PanelObject>, scale: number): void {
  const x = o.x * scale
  const y = o.y * scale
  const w = o.w * scale
  const h = o.h * scale
  if (o.type === 'text') {
    const px = Math.max(1, o.sizePt * MM_PER_PT * scale)
    ctx.save()
    ctx.fillStyle = o.color || '#000'
    ctx.font = `${o.bold ? 'bold ' : ''}${px}px ${o.fontFamily ?? 'serif'}`
    ctx.textBaseline = 'top'
    const align = o.align === 'center' ? 'center' : o.align === 'right' ? 'right' : 'left'
    ctx.textAlign = align
    const ax = align === 'center' ? x + w / 2 : align === 'right' ? x + w : x
    o.text.split('\n').forEach((line, i) => ctx.fillText(line, ax, y + i * px * 1.2, w || undefined))
    ctx.restore()
    return
  }
  if (o.type === 'pathText') {
    // 路径文字：缩略图只画那条路径的细线（字形要后端排，缩略图不等它）
    const d = pathD(pathGeometry(o, w, h, 0).fill)
    if (d && typeof Path2D !== 'undefined') {
      ctx.save()
      ctx.translate(x, y)
      ctx.strokeStyle = o.color || '#000'
      ctx.lineWidth = 0.5
      ctx.stroke(new Path2D(d))
      ctx.restore()
    }
    return
  }
  ctx.save()
  ctx.strokeStyle = o.color || '#000'
  ctx.lineWidth = Math.max(0.5, o.strokePt * MM_PER_PT * scale)
  // 描边不透明度与无边框：缩略图也守（无边框的封闭形状只填不描）
  ctx.globalAlpha = strokeOpacityOf(o.strokeOpacity) ?? 1
  if (o.type === 'path') {
    // 自由路径（ADR 0185）：同一个 `pathGeometry` 的轮廓；端型不画（缩略图从来不画箭头帽）
    const r = readPath(o)
    const d = pathD(pathGeometry(o, w, h, 0).fill)
    if (d && typeof Path2D !== 'undefined') {
      ctx.translate(x, y)
      const p = new Path2D(d)
      if (o.fill) {
        ctx.save()
        ctx.globalAlpha = 1
        ctx.fillStyle = o.fill
        ctx.fill(p, r.fillRule)
        ctx.restore()
      }
      if (r.strokeOn) ctx.stroke(p)
    }
    ctx.restore()
    return
  }
  const strokeOn = o.type === 'arrow' || shapeStrokeOn(o)
  const ends = o.type === 'arrow' || o.shape === 'line' ? { start: o.start, end: o.end } : null
  if (ends?.start && ends.end) {
    ctx.beginPath()
    ctx.moveTo(x + ends.start.rx * w, y + ends.start.ry * h)
    ctx.lineTo(x + ends.end.rx * w, y + ends.end.ry * h)
    ctx.stroke()
  } else if (o.type === 'arrow') {
    // 没有端点的旧箭头：不猜方向
  } else if (o.shape === 'ellipse') {
    ctx.beginPath()
    ctx.ellipse(x + w / 2, y + h / 2, w / 2, h / 2, 0, 0, Math.PI * 2)
    if (o.fill) {
      ctx.save()
      ctx.globalAlpha = 1
      ctx.fillStyle = o.fill
      ctx.fill()
      ctx.restore()
    }
    if (strokeOn) ctx.stroke()
  } else {
    if (o.fill) {
      ctx.save()
      ctx.globalAlpha = 1
      ctx.fillStyle = o.fill
      ctx.fillRect(x, y, w, h)
      ctx.restore()
    }
    if (strokeOn) ctx.strokeRect(x, y, w, h)
  }
  ctx.restore()
}

function encode(canvas: HTMLCanvasElement): Promise<TimelineThumb | null> {
  return new Promise((resolve) => {
    try {
      canvas.toBlob(
        (blob) => {
          if (!blob) return resolve(null)
          // WKWebView 编不出 webp，会静默交回 png：**按实际类型**报，不按请求的
          resolve({ blob, type: blob.type === 'image/webp' ? 'image/webp' : 'image/png' })
        },
        'image/webp',
        0.82,
      )
    } catch {
      // canvas 被 taint（某张 SVG 带了跨源引用）：没有缩略图，节点照拍
      resolve(null)
    }
  })
}

/**
 * 标注对象 id → 被写回烙进的面板 id：这条标注的内容这次写回已经烙进了那张图（Codex #679 P1
 * 追加）。只登记「这次写回带着标注」的那些标注，普通画布标注不在里面。
 *
 * 画不画由合成器**这一刻实际选中的图源**判定，不能在拍节点那一刻靠「此刻有没有 SVG」猜——
 * SVG 可能到合成器手里才发现解析 / 解码失败，退到合成时才现取的 render，那张图已经烙好了。
 */
export type BakedAnnotations = ReadonlyMap<string, string>

/**
 * 合成一张画布缩略图；任何失败都是 `null`。
 *
 * 图源：给了 `sources` 就用它（发起那一刻取好的）；没给就在**同一个同步段里**现取
 * （`captureMomentThumb`，renderStore 注入的那份）——这个函数在第一个 await 之前就把各面板的图源取完了。
 *
 * `bakedInto` 给的话，登记在里面的标注对象按各自面板的结局决定画不画（只有冻结 SVG 才画），
 * 画的位置跟着**所属面板**在文档里的叠放位置走（先预渲染全部面板、再按原顺序叠，见函数体）。
 */
export async function composeTimelineThumb(
  doc: FigureDocument,
  given?: ThumbSources,
  bakedInto?: BakedAnnotations,
): Promise<TimelineThumb | null> {
  const sources = given === undefined ? captureMomentThumb(doc, currentProjectId()) : given
  if (!sources) return null
  await Promise.resolve()
  try {
    const { w: pw, h: ph } = doc.page
    if (!(pw > 0 && ph > 0) || typeof document === 'undefined') return null
    // 只拍内容区域：先按「内容区域长边 = TIMELINE_THUMB_PX」的比例画整页，最后裁出那一块
    const box = contentBox(doc.page, doc.objects)
    const scale = Math.min(
      TIMELINE_THUMB_PX / Math.max(box?.w ?? pw, box?.h ?? ph),
      TIMELINE_THUMB_PAGE_MAX_PX / Math.max(pw, ph),
    )
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(pw * scale))
    canvas.height = Math.max(1, Math.round(ph * scale))
    const ctx = canvas.getContext('2d')
    if (!ctx) return null
    if (!doc.page.transparent) {
      ctx.fillStyle = doc.page.bg || '#FFFFFF'
      ctx.fillRect(0, 0, canvas.width, canvas.height)
    }
    // 两遍：先把**全部面板**预渲染成图层（面板图的加载一个一个等；结局全齐），再**按文档里的
    // 顺序**（= 叠放次序）把图层 / 标注 / 形状叠到主画布上。
    //
    // `bakedInto` 里的标注画不画，要等**它所属面板这一刻实际选中的图源**才能判定（面板手里的
    // SVG 可能解析 / 解码失败、退到合成时才现取的 render——那张图已经烙进标注了），而结局只有
    // 预渲染完才知道。预渲染与叠放分开之后：只决定画不画，且画的位置跟着所属面板走（见下），
    // 不整体挪到最上面——那会盖住写回后画布里本来盖住它的重叠面板（Codex #679 P1 第三轮）。
    const layers = new Map<string, HTMLCanvasElement | null>()
    const panelOutcome = new Map<string, PanelDrawOutcome>()
    for (const o of doc.objects) {
      if (o.hidden || o.type !== 'panel') continue
      const { layer, outcome } = await renderPanelLayer(o, canvas, scale, sources.get(o.id) ?? null)
      layers.set(o.id, layer)
      panelOutcome.set(o.id, outcome)
    }
    // 写回标注属于所属面板（Codex #679 P1 第四轮）：所属面板走冻结 SVG 时，标注并入该面板——
    // 紧贴在面板层之上、整体按**面板**在 `doc.objects` 里的位置参与叠放（后面的对象仍能盖住
    // 这个合成层）；标注自己的位置不参与排序。别的结局（'live' / 'none'）标注已烙在图里，不画；
    // 查不到结局（面板隐藏 / 不在文档里）照旧按自己的位置画，不悄悄丢。
    const ownedBy = new Map<string, Exclude<CanvasObject, PanelObject>[]>()
    const ownedIds = new Set<string>()
    for (const o of doc.objects) {
      if (o.hidden || o.type === 'panel' || !bakedInto?.has(o.id)) continue
      const owner = bakedInto.get(o.id) ?? ''
      const outcome = panelOutcome.get(owner)
      if (!outcome) continue
      ownedIds.add(o.id)
      if (outcome === 'svg') ownedBy.set(owner, [...(ownedBy.get(owner) ?? []), o])
    }
    for (const o of doc.objects) {
      if (o.hidden || ownedIds.has(o.id)) continue
      if (o.type === 'panel') {
        const layer = layers.get(o.id)
        if (!layer) continue
        ctx.save()
        ctx.globalAlpha = o.opacity ?? 1
        ctx.drawImage(layer, 0, 0)
        ctx.restore()
        for (const note of ownedBy.get(o.id) ?? []) drawObject(ctx, note, scale)
        continue
      }
      drawObject(ctx, o, scale)
    }
    // 裁出内容区域（没有可裁的就是整页）；编出来超过后端上限就缩一档再编——WKWebView 只编得出 png
    const src = box ?? { x: 0, y: 0, w: pw, h: ph }
    for (let k = 1; k >= 0.5; k -= 0.25) {
      if (!box && k === 1) {
        // 整页、原尺寸：直接编主画布（与只拍整页时逐字相同）
        const whole = await encode(canvas)
        if (!whole) return null
        if (whole.blob.size <= TIMELINE_THUMB_MAX_BYTES) return whole
        continue
      }
      const out = document.createElement('canvas')
      out.width = Math.max(1, Math.round(src.w * scale * k))
      out.height = Math.max(1, Math.round(src.h * scale * k))
      const octx = out.getContext('2d')
      if (!octx) return null
      octx.drawImage(canvas, src.x * scale, src.y * scale, src.w * scale, src.h * scale, 0, 0, out.width, out.height)
      const thumb = await encode(out)
      if (!thumb) return null
      if (thumb.blob.size <= TIMELINE_THUMB_MAX_BYTES) return box ? { ...thumb, box } : thumb
    }
    return null
  } catch {
    return null
  }
}
