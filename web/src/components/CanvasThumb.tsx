/**
 * 画布列表、版本列表与导出预览共用同一套页面几何。
 *
 * 列表只需要 ThumbObject 公共字段，按磁盘缩略图或 runtime 缓存辨认版面；
 * editedPanel 允许调用方为有图内修改的面板提供图片。
 * 导出传完整文档，按当前项目与面板变体取图，画全对象、裁剪链和文字轮廓。
 */
import { Fragment, useId, type ReactElement } from 'react'
import { clipChainOf, groupMasks, isActiveMask } from '@/lib/groupTree'
import { maskOutline } from '@/lib/clipMask'
import { PathTextPreviewFallback } from '@/canvas/PathTextView'
import { useExportTextOutlines } from '@/hooks/useExportTextOutlines'
import type { PreviewOwner } from '@/lib/previewOwner'
import { useDocumentPreviewOwner } from '@/hooks/useDocumentPreviewOwner'
import { useExportPanelPreview } from '@/hooks/useExportPanelPreview'
import { useExportPreviewImage } from '@/hooks/useExportPreviewStatus'
import { needsTransparentPreview } from '@/lib/scriptedBitmaps'
import { panelSrc, renderUrl, runtimePreviewUrl } from '@/lib/api'
import { useRetryingSrc } from '@/lib/imgRetry'
import { PAPER, PAPER_CHECKER } from '@/lib/paperBackground'
import { cn } from '@/lib/utils'
import { useAssetStore } from '@/store/assetStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { bucketFor } from '@/lib/previewBuckets'
import { layerOf } from '@/lib/glyphPlan'
import { DEFAULT_INTERPRETATION, glanceText, interpretRuns, parseRuns, runLines } from '@/lib/richText'
import { ThumbMathLine, ThumbMathStatus, ThumbRun } from '@/components/ThumbMathLine'
import { canvasFontStack, effectiveCanvasFamily, textFrameInsets, WRITING_MODE_VERTICAL } from '@/lib/typography'
import { MM_PER_PT } from '@/lib/units'
import { horizontalBaseline } from '@/lib/lineBox'
import { ThumbShape } from '@/components/ThumbShape'
import type { CanvasObject, PanelObject, TextObject } from '@/types/document'
import { objectRotation, panelFullSize, panelRotation } from '@/types/document'
import { canvasPanelCrop, panelContentLayout, panelContentTransform, panelTransformSvg } from '@/lib/panelTransform'
import { pathD, pathGeometry } from '@/lib/pathGeom'
import type { ThumbObject, ThumbPage } from '@/types/thumb'

/**
 * 一张 56×40 的缩略图里最多画几个对象 —— **这个数字只有这一处**。
 *
 * 版本列表把它随请求发给后端（`?sketch=`），后端据此裁草图：把它在 Python 里
 * 再写一遍就是同一条规则的第二份权威，而两份权威只会在有人改了其中一份的
 * 那天才被发现（那天的表现是「版本缩略图比画布缩略图少画几个对象」，没有
 * 任何东西会报错）。
 */
export const THUMB_OBJECT_LIMIT = 40
/** 缩略图里一段文字最多画几个字（同上，只有这一处）。 */
export const THUMB_TEXT_CHARS = 24

/** 默认盒子（`h-10 w-14`）：页面矩形的圆角按它折成用户单位 */
const BOX_W = 56
const BOX_H = 40
/** 页面矩形四周留的边（占长边的比例）：页面边线不贴着盒子边被裁掉一半 */
const PAD = 0.04

export function CanvasThumb({
  page,
  objects,
  exportPreview,
  className,
  transparent = false,
  onPaper = false,
  flush = false,
  pxWidth,
  media = true,
  editedPanel,
  panelHref,
}: (
  | { exportPreview: true; objects: readonly CanvasObject[] }
  | { exportPreview?: false; objects: readonly ThumbObject[] }
) & {
  page: ThumbPage
  /** 尺寸由调用方给，默认与画布列表一致 */
  className?: string
  /**
   * 页面画成棋盘格。仅导出大预览同时请求能去底色的图。
   * 默认 false 时 DOM 与不带这个 prop 之前逐字相同（画布列表 / 版本列表共用，`canvasThumb.test.tsx` 钉着）。
   */
  transparent?: boolean
  /** 稿件预览把去底色的图印在白纸上，不画棋盘格。 */
  onPaper?: boolean
  /**
   * 页面顶满盒子：不留四周的边、不画圆角与外框（导出预览的缩放舞台用，图在预览区里不留边距）。
   * 默认 false 时 DOM 与不带这个 prop 之前逐字相同。
   */
  flush?: boolean
  /**
   * 页面此刻的显示宽度（设备像素）：给了就按每张面板自己的显示宽度挑 `/api/render` 的档位
   * （放大预览时更清晰）；不给就是缩略图档 200。
   */
  pxWidth?: number
  /**
   * 面板是否请求磁盘 / 引擎图片。默认 true，DOM 与不带这个 prop 之前逐字相同。
   * 归属待确认的候选行关掉它：那里的 `fileId` 只在别的项目里验证过，按当前项目
   * `/api/render` 取同名素材等于拿另一张图冒充这一版；面板退回下面的结构矩形。
   */
  media?: boolean
  /**
   * 导出预览用：这张面板要画「带图内修改」的那一版时返回它的文档对象（按它的 overrides 走
   * `useVariantPng` 出图）；返回 null 或不给 = 磁盘素材。
   * 画布列表 / 版本列表不给——它们回答「哪一版」，一行缩略图付不起每张一次引擎往返。
   */
  editedPanel?: (o: ThumbObject) => PanelObject | null
  /**
   * 只在 `media={false}` 时有用（别的项目的草图，如主页最近项目卡）：给这个图面板一张现成的图 URL，按面板位置与大小摆
   * （与 `media` 的磁盘图同一种 `ThumbImage`、同一个页面裁切）；返回 null = 保留结构矩形。
   * `index` = 在被画出的对象里（先滤隐藏、再截 `THUMB_OBJECT_LIMIT`）第几个带 `fileId` 的面板——后端用同一判据数。
   */
  panelHref?: (o: ThumbObject, index: number) => string | null
}) {
  const { w, h } = page
  const owner = useDocumentPreviewOwner(objects)
  const byId = useAssetStore((s) => s.byId)
  const nonce = useRuntimeAssetStore((s) => s.previewNonce)
  // 裁切 id 只由页面尺寸与 flush 决定：同一份内容在画布列表与版本列表里画出的 DOM 逐字相同（同尺寸的两张共用一个也无妨，几何一样）。
  // flush 的裁切没有圆角，几何不同，id 必须不同：导出对话框里页签缩略图（带圆角）与大预览（flush）同时在页面上，同一个 id 时
  // 浏览器取文档里第一个——大预览被页签那份圆角裁掉四个角（150 mm 宽的页面上约 11.6 mm），角上的序号 (a) 只剩半个
  const clip = `thumb-page-${w}x${h}${flush ? '-flush' : ''}`
  const checker = `thumb-checker-${w}x${h}`
  // 棋盘格的格子：长边切成 ~16 份，两格一个周期；只有 transparent 才用
  const cell = Math.max(w, h) / 16
  // 盒子是透明的，**画出来的是页面本身**（2026-10-07 设计审计 §10.3）：此前白底与边框画在 svg 盒上，
  // 横版与竖版的缩略图一模一样（都是一个 56×40 的白框）。现在页面矩形按真实比例居中，方向一眼可辨；
  // 圆角 4px（缩略图半径族 4 / 6 的小档），按默认盒子的缩放折成用户单位
  const pad = flush ? 0 : Math.max(w, h) * PAD
  const vw = w + 2 * pad
  const vh = h + 2 * pad
  const unitsPerPx = 1 / Math.min(BOX_W / vw, BOX_H / vh)
  const radius = flush ? 0 : 4 * unitsPerPx
  const showChecker = transparent && !onPaper
  return (
    <svg
      viewBox={`${-pad} ${-pad} ${vw} ${vh}`}
      aria-hidden
      data-canvas-thumb
      /*
       * 版本列表可以有 120 行，每行一张缩略图 × 最多 40 个对象。滚出视口的
       * 那些不必参与排版与绘制。
       *
       * 挂在**这个 svg** 上而不是外面那一行上：跳过的是 svg 的子元素，而它
       * 自己的盒子尺寸来自 CSS（`h-10 w-14`），所以既不需要
       * `contain-intrinsic-size`、也不会有布局跳动；行里的时间与摘要照常参与
       * 排版、照常进可访问性树（把整行跳过就得赌浏览器怎么对待被跳过内容的
       * 可访问名）。这个 svg 本来就是 `aria-hidden` 的装饰。
       *
       * **尺寸必须来自 CSS**：调用方给的 className 不带宽高的话，盒子会塌。
       */
      style={{ contentVisibility: 'auto' }}
      // 画的是纸（两套主题同值）：纸上的记号用纸上的墨（paper-ink 一族），不用界面的 ink——暗色里 ink 变浅，落在白纸上看不见
      className={cn('shrink-0 text-paper-ink', className ?? 'h-10 w-14')}
      preserveAspectRatio="xMidYMid meet"
    >
      <defs>
        <clipPath id={clip}>
          <rect x={0} y={0} width={w} height={h} rx={radius} />
        </clipPath>
        {showChecker && (
          // 与画布和单图预览共用不透明的纸色，避免缩略图另叠一层半透明的墨。
          <pattern id={checker} width={2 * cell} height={2 * cell} patternUnits="userSpaceOnUse">
            <rect width={2 * cell} height={2 * cell} fill={PAPER} />
            <rect width={cell} height={cell} fill={PAPER_CHECKER} />
            <rect x={cell} y={cell} width={cell} height={cell} fill={PAPER_CHECKER} />
          </pattern>
        )}
      </defs>
      {/* 页面：纸白 + 一圈 hairline（1px，不随缩放变粗变细） */}
      <rect
        data-thumb-page
        x={0}
        y={0}
        width={w}
        height={h}
        rx={radius}
        fill={showChecker ? `url(#${checker})` : PAPER}
        data-thumb-transparent={showChecker ? '' : undefined}
        stroke={flush ? 'none' : 'var(--color-border-strong)'}
        strokeWidth={1}
        vectorEffect="non-scaling-stroke"
      />
      <g clipPath={`url(#${clip})`}>
      {(() => {
        let panelIndex = -1
        const draw = (o: ThumbObject, i: number): ReactElement => {
          const key = o.id ?? `i${i}`
          let overlayHref: string | null = null
          if (o.type === 'panel' && o.fileId) panelIndex++
          if (o.type === 'panel' && o.fileId) {
            if (media) {
              // 取图档位按整图（未裁剪、未旋转）的显示宽度算——与画布 `PanelView` 同一口径
              const bucket = pxWidth && w > 0 ? bucketFor((panelFullSize(o).w / w) * pxWidth) : 200
              const stamp = o.fileKind === 'runtime' ? nonce[o.fileId] : byId[o.fileId]?.mtime
              const href = exportPreview
                ? owner.still() ? panelSrc(o.fileId, o.fileKind ?? '', bucket, stamp, owner.pj) : null
                : o.fileKind === 'runtime' ? runtimePreviewUrl(o.fileId, stamp) : renderUrl(o.fileId, bucket, stamp, undefined, 'transparent')
              const clear = exportPreview && transparent && needsTransparentPreview(o as PanelObject, byId)
              const edited = clear ? o as PanelObject : editedPanel?.(o)
              if (edited) {
                return (
                  <EditedThumbImage
                    key={key}
                    owner={owner}
                    panel={edited}
                    transparent={!!clear}
                    bucket={bucket}
                    rev={stamp ?? 0}
                    fallbackHref={href}
                    look={o}
                    x={o.x}
                    y={o.y}
                    width={o.w}
                    height={o.h}
                  />
                )
              }
              return (
                <ThumbImage
                  key={key}
                  fileId={o.fileId}
                  href={href}
                  look={o}
                  x={o.x}
                  y={o.y}
                  width={o.w}
                  height={o.h}
                />
              )
            }
            // 给了图就盖在结构矩形上：图取不到时（404 / 加载失败）矩形仍在，面板落位照样看得见
            overlayHref = panelHref?.(o, panelIndex) ?? null
            // 不取图：落到下面统一的结构矩形（面板落位仍看得见）
          }
          if (o.type === 'text') {
            return (
              <text
                key={key}
                x={o.x}
                y={o.y + o.h * 0.8}
                fontSize={Math.max(o.h * 0.7, h / 20)}
                fill="currentColor"
                className="text-paper-ink-2"
                style={{ fontFamily: 'var(--font-glance)' }}
              >
                {/* 显示的字，不是存着的串：LaTeX 命令去掉，公式读成近似 Unicode（`\frac{F}{A}` → `F/A`）。公式不在这里
                    画成轮廓——一页 / 一列版本里几十个缩略图各发一次排版请求不值（它回答「哪一版」），导出预览才画真公式。
                    版本草图的字后端已按同一读法读好、不带写法，这里原样 */}
                {(o.textFormat === 'latex' ? glanceText(o.text ?? '', 'latex') : (o.text ?? '')).slice(0, THUMB_TEXT_CHARS)}
              </text>
            )
          }
          const common = {
            fill: 'none',
            stroke: 'currentColor',
            strokeWidth: Math.max(w, h) / 150,
            className: 'text-paper-ink-3',
          }
          if ((o.type === 'path' || o.type === 'pathText') && Array.isArray(o.subpaths)) {
            // 自由路径的示意：沿它自己的轮廓画一圈灰线（同一个 `pathGeometry`，不画端型、不填色）
            const d = pathD(pathGeometry({ subpaths: o.subpaths }, o.w, o.h, 0).fill)
            if (d) return <path key={key} {...common} d={d} transform={`translate(${o.x} ${o.y})`} />
          }
          if (o.type === 'shape' && o.shape === 'ellipse') {
            return <ellipse key={key} {...common} cx={o.x + o.w / 2} cy={o.y + o.h / 2} rx={o.w / 2} ry={o.h / 2} />
          }
          if (o.type === 'arrow' || (o.type === 'shape' && o.shape === 'line')) {
            return <line key={key} {...common} x1={o.x} y1={o.y} x2={o.x + o.w} y2={o.y + o.h} />
          }
          const frame = (
            <rect
              key={overlayHref ? undefined : key}
              {...common}
              x={o.x}
              y={o.y}
              width={Math.max(o.w, w / 60)}
              height={Math.max(o.h, h / 60)}
            />
          )
          if (!overlayHref || !o.fileId) return frame
          return (
            <g key={key}>
              {frame}
              <ThumbImage fileId={o.fileId} href={overlayHref} look={o} x={o.x} y={o.y} width={o.w} height={o.h} />
            </g>
          )
        }
        // 草图只画前 40 个。导出预览持有完整文档，隐藏的蒙版也参与剪切。
        return exportPreview
          ? <ExportLayer objects={objects} owner={owner} draw={draw} />
          : objects.filter((o) => !o.hidden).slice(0, THUMB_OBJECT_LIMIT).map(draw)
      })()}
      </g>
    </svg>
  )
}

/** 与画布 LayerObjects 使用同一组页面坐标的剪切路径。先裁对象自身，再从内到外套组蒙版。 */
function ExportLayer({ objects, owner, draw }: {
  owner: PreviewOwner
  objects: readonly CanvasObject[]
  draw: (o: CanvasObject, index: number) => ReactElement
}) {
  const prefix = `thumb-mask-${useId().replace(/[^A-Za-z0-9_-]/g, '')}`
  const outlines = useExportTextOutlines(objects, owner)
  const masks = groupMasks(objects)
  const ids = new Map<string, string>()
  const defs = [...masks.values()].map((mask, i) => {
    const id = `${prefix}-${i}`
    ids.set(mask.id, id)
    const outline = maskOutline(mask)
    return (
      <clipPath key={id} id={id}>
        {outline && <path d={pathD(outline.segs)} clipRule={outline.fillRule} />}
      </clipPath>
    )
  })
  return (
    <>
      {defs.length > 0 && <defs>{defs}</defs>}
      {objects.map((o, i) => {
        if (o.hidden || isActiveMask(o, masks)) return null
        const paths = outlines?.get(o)
        let node: ReactElement
        if (paths) {
          node = (
            <g key={o.id} data-thumb-outlined={o.type}>
              {paths.map((p, j) => <ThumbShape key={j} obj={p} />)}
            </g>
          )
        } else if (o.type === 'pathText') {
          node = <PathTextPreviewFallback key={o.id} obj={o} />
        } else if (o.type === 'text') {
          node = <ExportedText key={o.id} obj={o} />
        } else if (o.type === 'shape' || o.type === 'arrow' || o.type === 'path') {
          node = <ThumbShape key={o.id} obj={o} />
        } else {
          node = draw(o.type === 'panel' && o.crop ? { ...o, crop: canvasPanelCrop(o) } : o, i)
        }
        for (const mask of clipChainOf(o, masks).reverse()) {
          node = <g key={o.id} clipPath={`url(#${ids.get(mask.id)})`}>{node}</g>
        }
        if (o.type === 'text' && o.textFormat === 'latex') {
          const srcs = parseRuns(o.text, o.textFormat).filter(run => run.math).map(run => run.text)
          if (srcs.length) return (
            <Fragment key={o.id}>
              <ThumbMathStatus srcs={srcs} family={effectiveCanvasFamily(o)} />
              {node}
            </Fragment>
          )
        }
        return node
      })}
    </>
  )
}

/**
 * 导出预览里的一个文字对象，按它自己的排印画（与画布 `TextView` 同一套取值；单位是页面 mm）。
 *
 * 横排文字和公式用与画布、导出相同的字母基线（ADR 0073）。WebKit 会把嵌套 tspan 的 central 当作字母基线。
 * 先画显式换行，画布上自动折行的多行框在 ExportLayer 收到导出字形后按实际位置画。
 */
function ExportedText({ obj }: { obj: TextObject }) {
  const rotation = objectRotation(obj)
  const transform = rotation ? `rotate(${rotation} ${obj.x + obj.w / 2} ${obj.y + obj.h / 2})` : undefined
  const size = obj.sizePt * MM_PER_PT
  const lead = (obj.lineHeight ?? 1.25) * size
  const { borderMm, insetMm: pad } = textFrameInsets(obj)
  const x = obj.align === 'center' ? obj.x + obj.w / 2 : obj.align === 'right' ? obj.x + obj.w - pad : obj.x + pad
  const anchor = obj.align === 'center' ? 'middle' : obj.align === 'right' ? 'end' : 'start'
  const family = effectiveCanvasFamily(obj)
  const border = Math.min(borderMm, obj.w / 2, obj.h / 2)
  const frame = (obj.bg || border > 0) && (
    <rect
      x={obj.x + border / 2}
      y={obj.y + border / 2}
      width={obj.w - border}
      height={obj.h - border}
      fill={obj.bg ?? 'none'}
      stroke={border > 0 ? (obj.borderColor ?? undefined) : undefined}
      strokeWidth={border || undefined}
    />
  )
  const textProps = {
    fontSize: size,
    fontWeight: obj.bold ? 700 : 400,
    fontStyle: obj.italic ? ('italic' as const) : ('normal' as const),
    textDecoration: obj.underline ? 'underline' : undefined,
    fill: obj.color,
    // 字体栈的衬线档是 `var(--font-doc)`：var() 只在 style 里解析，表现属性里不认
    style: { fontFamily: canvasFontStack(family) },
  }
  const lines = runLines(obj.text, obj.textFormat).map((line) =>
    interpretRuns(line, {
      isPrimary: (cp) => layerOf(cp) === 'primary',
      isDrawable: (cp) => layerOf(cp) !== 'missing',
      mode: obj.interpretation ?? DEFAULT_INTERPRETATION,
    }),
  )
  const baseline = (i: number) => horizontalBaseline(obj.y + pad + (i + 0.5) * lead, size)
  if (obj.writingMode === WRITING_MODE_VERTICAL) {
    // 竖排（ADR 0163）：每一行是一列，第 i 列的中线在框右边往左 (i + 0.5) × 行距；`align` 左 / 中 / 右 = 列内 上 / 中 / 下。
    // 与横排同一条口径：不折行（显式换行才换列）；公式按源码画（缩略图不排公式）
    const colX = (i: number) => obj.x + obj.w - pad - (i + 0.5) * lead
    const top = obj.align === 'center' ? obj.y + obj.h / 2 : obj.align === 'right' ? obj.y + obj.h - pad : obj.y + pad
    return (
      <g data-thumb-text data-thumb-vertical transform={transform}>
        {frame}
        <text
          {...textProps}
          // SVG2 竖排：直立 / 侧躺的判据与 CSS 的 `text-orientation: mixed` 同一条
          style={{ ...textProps.style, writingMode: 'vertical-rl', textOrientation: 'mixed' }}
          textAnchor={anchor}
          dominantBaseline="central"
        >
          {lines.map((runs, i) => (
            <tspan key={i} x={colX(i)} y={top}>
              {runs.map((r, j) => (
                <ThumbRun key={j} r={r.math ? { ...r, math: false, text: `$${r.text}$` } : r} size={size} />
              ))}
            </tspan>
          ))}
        </text>
      </g>
    )
  }
  const plainLines = lines.map((l, i) => [l, i] as const).filter(([l]) => !l.some((r) => r.math))
  return (
    <g data-thumb-text transform={transform}>
      {frame}
      {plainLines.length > 0 && (
        <text {...textProps} x={x} textAnchor={anchor} dominantBaseline="alphabetic">
          {plainLines.map(([runs, i]) => (
            <tspan key={i} x={x} y={baseline(i)}>
              {runs.map((r, j) => (
                <ThumbRun key={j} r={r} size={size} />
              ))}
            </tspan>
          ))}
        </text>
      )}
      {/* 含公式的行：文字与轮廓分段排（见 ThumbMathLine） */}
      {lines.map(
        (runs, i) =>
          runs.some((r) => r.math) && (
            <ThumbMathLine
              key={i}
              runs={runs}
              family={family}
              size={size}
              x={x}
              baseline={baseline(i)}
              align={obj.align === 'center' ? 'center' : obj.align === 'right' ? 'right' : 'left'}
              textProps={textProps}
            />
          ),
      )}
    </g>
  )
}

/** 带图内修改的一张面板：按它自己的 overrides 出图（与版本预览同一条 `useVariantPng`） */
function EditedThumbImage({
  owner,
  panel,
  transparent,
  bucket,
  rev,
  fallbackHref,
  ...box
}: {
  owner: PreviewOwner
  panel: PanelObject
  transparent: boolean
  bucket: number
  /** 缓存版本号：runtime 面板没有磁盘 mtime，取 previewNonce（重跑成功 bump），其余取素材 mtime——与 exportFigures 的 stamp 同一口径 */
  rev: number
  fallbackHref: string | null
  look?: ThumbObject
  x: number
  y: number
  width: number
  height: number
}) {
  const preview = useExportPanelPreview(panel, owner, bucket, rev, { enabled: true, runtimeCached: true, transparent })
  const href = preview.url ?? (owner.still() && preview.allowDisk ? fallbackHref : null)
  return <ThumbImage fileId={panel.fileId} href={href} pending={preview.pending} {...box} />
}

/** 缩略图里的一张面板图：`/api/render` 的一次失败按 `lib/imgRetry` 有界重试（候选后端的背压） */
function ThumbImage({
  fileId,
  href,
  pending,
  look,
  x,
  y,
  width,
  height,
}: {
  fileId: string
  href: string | null
  pending?: boolean
  /** 面板的裁剪 / 旋转 / 翻转 / 透明度（见 `ThumbObject`）；都没有时与从前逐字节相同 */
  look?: ThumbObject
  x: number
  y: number
  width: number
  height: number
}) {
  const { onLoad, onGiveUp } = useExportPreviewImage(href, pending ? 'loading' : 'incomplete')
  const retry = useRetryingSrc(href ?? '', onGiveUp)
  const clipId = `thumb-crop-${useId().replace(/[^A-Za-z0-9_-]/g, '')}`
  if (!href) return null
  const crop = look?.crop
  const rot = look ? panelRotation(look) : 0
  const flip = !!(look?.flipH || look?.flipV)
  const faded = look?.opacity != null && look.opacity < 1
  if (crop || rot || flip || faded) {
    const { content, image } = panelContentLayout({ w: width, h: height, rotation: rot, crop })
    const cx0 = x + content.left
    const cy0 = y + content.top
    return (
      <g
        transform={panelTransformSvg(panelContentTransform(look ?? {}), x + width / 2, y + height / 2)}
        opacity={faded ? Math.max(0, look!.opacity!) : undefined}
      >
        {crop && (
          <clipPath id={clipId}>
            <rect x={cx0} y={cy0} width={content.width} height={content.height} />
          </clipPath>
        )}
        <image
          key={onLoad ? href : undefined}
          data-thumb-panel={fileId}
          data-thumb-crop={crop ? '' : undefined}
          href={retry.src}
          onLoad={onLoad}
          onError={retry.onError}
          clipPath={crop ? `url(#${clipId})` : undefined}
          x={cx0 + image.left}
          y={cy0 + image.top}
          width={image.width}
          height={image.height}
          preserveAspectRatio="none"
        />
      </g>
    )
  }
  return (
    <image
      key={onLoad ? href : undefined}
      data-thumb-panel={fileId}
      href={retry.src}
      onLoad={onLoad}
      onError={retry.onError}
      x={x}
      y={y}
      width={width}
      height={height}
      preserveAspectRatio="none"
    />
  )
}
