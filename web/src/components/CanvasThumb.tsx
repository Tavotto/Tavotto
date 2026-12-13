/**
 * 一张画布的缩略图 —— 页面比例里按对象落位画**真实内容**。
 *
 * 面板挂素材库同一张预览图（`/api/render`，runtime 面板用 materialized cache
 * 预览），文字画文字，标注画轮廓。不新起渲染、不冒充导出结果——它回答的是
 * 「这是哪一张版」（审计 T05）。
 *
 * 两个消费者共用这一份：
 *   - 画布列表（`left/CanvasList.tsx`）：喂的是内存里的 `CanvasObject`；
 *   - 版本列表（`VersionDialog.tsx`）：喂的是列表端点发来的**草图**
 *     （`LayoutVersionMeta.sketch`，见 `app.py` 的 `_version_sketch`）。
 *
 * 所以喂给它的是 `types/thumb.ts` 的 `ThumbObject` —— 这两种输入的**公共最小
 * 形状**，而不是文档模型的别名。`CanvasObject` 结构上满足它，两边不需要任何
 * 转换层。
 *
 * **缩略图画的是当前磁盘上的素材，不是那一版当时的图内修改**（overrides 出图
 * 是每张一次 matplotlib 往返，一行缩略图付不起）。所以它回答「哪一版」，不
 * 回答「那一版长什么样」——后者是版本详情里的 `LayoutSnapshot`，它会在出不来
 * 时明确标「近似预览」。
 */
import { useId } from 'react'
import { useRuntimePreview } from '@/hooks/useRuntimePreview'
import { useVariantPng } from '@/hooks/useVariantPng'
import { useFigureSnapshotPreview } from '@/hooks/useFigureSnapshotPreview'
import { hasFigureSnapshotPreview } from '@/lib/figureSnapshotPreview'
import { renderUrl, runtimePreviewUrl } from '@/lib/api'
import { adoptionGuardOf } from '@/lib/artifactValidation'
import { engineTransport } from '@/lib/engineTransport'
import { useRetryingSrc } from '@/lib/imgRetry'
import { cn } from '@/lib/utils'
import { useAssetStore } from '@/store/assetStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { bucketFor } from '@/lib/previewBuckets'
import { layerOf } from '@/lib/glyphPlan'
import { DEFAULT_INTERPRETATION, glanceText, interpretRuns, runLines } from '@/lib/richText'
import { ThumbMathLine, ThumbRun } from '@/components/ThumbMathLine'
import { canvasFontStack, effectiveCanvasFamily, WRITING_MODE_VERTICAL } from '@/lib/typography'
import { MM_PER_PT } from '@/lib/units'
import { ThumbShape } from '@/components/ThumbShape'
import type { ArrowObject, PanelObject, PathObject, ShapeObject, TextObject } from '@/types/document'
import { panelRotation, rotationSwaps } from '@/types/document'
import { panelContentTransform, panelTransformSvg } from '@/lib/panelTransform'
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
  className,
  transparent = false,
  flush = false,
  pxWidth,
  media = true,
  editedPanel,
  exportedText,
  exportedShape,
  panelHref,
}: {
  page: ThumbPage
  objects: readonly ThumbObject[]
  /** 尺寸由调用方给，默认与画布列表一致 */
  className?: string
  /**
   * 页面画成棋盘格（导出勾了透明背景时用）：只换页面底色，别的一概不动。
   * 默认 false 时 DOM 与不带这个 prop 之前逐字相同（画布列表 / 版本列表共用，`canvasThumb.test.tsx` 钉着）。
   */
  transparent?: boolean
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
   * `useVariantPng` 出图，出来之前 / 出不来时挂磁盘图）；返回 null 或不给 = 磁盘素材。
   * 画布列表 / 版本列表不给——它们回答「哪一版」，一行缩略图付不起每张一次引擎往返。
   */
  editedPanel?: (o: ThumbObject) => PanelObject | null
  /**
   * 导出预览用：这个文字对象要按「导出出来的样子」画时返回它的文档对象——字体族、字号（pt 按页面 mm 折算）、
   * 粗细、斜体、颜色、对齐、行距、底色与描边都取对象自己的，取法与画布 `TextView` 同一套
   * （`canvasFontStack(effectiveCanvasFamily())`、`MM_PER_PT`、`lib/richText` 的上下标）。
   * 不给 / 返回 null = 缩略图的示意画法（灰字、按框高估字号）：画布列表 / 版本列表回答「哪一版」，
   * 草图里也没有这些字段，DOM 与不带这个 prop 之前逐字相同。
   */
  exportedText?: (o: ThumbObject) => TextObject | null
  /**
   * 导出预览用：这个箭头 / 形状要按「导出出来的样子」画时返回它的文档对象——真实端点（含反向 / 斜向）、箭头帽、
   * 填色、描边色、线宽、虚线、旋转，取法与画布 `ArrowView` / `ShapeView` 同一套几何函数；层级就是对象顺序。
   * 不给 / 返回 null = 缩略图的示意画法（灰色外框线）：草图里没有这些字段，DOM 与不带这个 prop 之前逐字相同。
   */
  exportedShape?: (o: ThumbObject) => ArrowObject | ShapeObject | PathObject | null
  /**
   * 只在 `media={false}` 时有用（别的项目的草图，如主页最近项目卡）：给这个图面板一张现成的图 URL，按面板位置与大小摆
   * （与 `media` 的磁盘图同一种 `ThumbImage`、同一个页面裁切）；返回 null = 保留结构矩形。
   * `index` = 在被画出的对象里（先滤隐藏、再截 `THUMB_OBJECT_LIMIT`）第几个带 `fileId` 的面板——后端用同一判据数。
   */
  panelHref?: (o: ThumbObject, index: number) => string | null
}) {
  const { w, h } = page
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
        {transparent && (
          // 纸白底 + 纸墨 10% 的格：纸上的记号用纸上的墨，两套主题同值，不抢画面
          <pattern id={checker} width={2 * cell} height={2 * cell} patternUnits="userSpaceOnUse">
            <rect width={2 * cell} height={2 * cell} fill="var(--color-paper)" />
            <rect width={cell} height={cell} fill="var(--color-paper-ink)" fillOpacity={0.1} />
            <rect x={cell} y={cell} width={cell} height={cell} fill="var(--color-paper-ink)" fillOpacity={0.1} />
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
        fill={transparent ? `url(#${checker})` : 'var(--color-paper)'}
        data-thumb-transparent={transparent ? '' : undefined}
        stroke={flush ? 'none' : 'var(--color-border-strong)'}
        strokeWidth={1}
        vectorEffect="non-scaling-stroke"
      />
      <g clipPath={`url(#${clip})`}>
      {(() => {
        let panelIndex = -1
        return objects
        .filter((o) => !o.hidden)
        .slice(0, THUMB_OBJECT_LIMIT)
        .map((o, i) => {
          const key = o.id ?? `i${i}`
          let overlayHref: string | null = null
          if (o.type === 'panel' && o.fileId) panelIndex++
          if (o.type === 'panel' && o.fileId) {
            if (media) {
              // 取图档位按整图（未裁剪、未旋转）的显示宽度算——与画布 `PanelView` 同一口径
              const bucket = pxWidth && w > 0 ? bucketFor((thumbFullWidth(o) / w) * pxWidth) : 200
              const href =
                o.fileKind === 'runtime'
                  ? runtimePreviewUrl(o.fileId, nonce[o.fileId])
                  : renderUrl(o.fileId, bucket, byId[o.fileId]?.mtime)
              const edited = editedPanel?.(o)
              if (edited) {
                return (
                  <EditedThumbImage
                    key={key}
                    panel={edited}
                    bucket={bucket}
                    rev={o.fileKind === 'runtime' ? (nonce[o.fileId] ?? 0) : (byId[o.fileId]?.mtime ?? 0)}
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
            const exact = exportedText?.(o)
            if (exact) return <ExportedText key={key} obj={exact} />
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
          const exactShape = exportedShape?.(o)
          if (exactShape) return <ThumbShape key={key} obj={exactShape} />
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
        })
      })()}
      </g>
    </svg>
  )
}

/**
 * 导出预览里的一个文字对象，按它自己的排印画（与画布 `TextView` 同一套取值；单位是页面 mm）。
 *
 * 行的竖直位置照 CSS 行盒：第 i 行占 `[i, i+1) × 行距`，字形居中在行盒里——`dominant-baseline="central"`
 * 取的正是字体 ascent / descent 的中线，与 CSS 把半行距上下均分的结果相同。
 * 不折行：画布上超过框宽才折的长句，这里仍是一行（显式换行照画）。
 */
function ExportedText({ obj }: { obj: TextObject }) {
  const size = obj.sizePt * MM_PER_PT
  const lead = (obj.lineHeight ?? 1.25) * size
  const pad = obj.padding ?? 0
  const x = obj.align === 'center' ? obj.x + obj.w / 2 : obj.align === 'right' ? obj.x + obj.w - pad : obj.x + pad
  const anchor = obj.align === 'center' ? 'middle' : obj.align === 'right' ? 'end' : 'start'
  const family = effectiveCanvasFamily(obj)
  const border = obj.borderColor ? (obj.borderPt ?? 0.75) * MM_PER_PT : 0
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
  const mid = (i: number) => obj.y + pad + (i + 0.5) * lead
  if (obj.writingMode === WRITING_MODE_VERTICAL) {
    // 竖排（ADR 0163）：每一行是一列，第 i 列的中线在框右边往左 (i + 0.5) × 行距；`align` 左 / 中 / 右 = 列内 上 / 中 / 下。
    // 与横排同一条口径：不折行（显式换行才换列）；公式按源码画（缩略图不排公式）
    const colX = (i: number) => obj.x + obj.w - pad - (i + 0.5) * lead
    const top = obj.align === 'center' ? obj.y + obj.h / 2 : obj.align === 'right' ? obj.y + obj.h - pad : obj.y + pad
    return (
      <g data-thumb-text data-thumb-vertical>
        {(obj.bg || border > 0) && (
          <rect
            x={obj.x}
            y={obj.y}
            width={obj.w}
            height={obj.h}
            fill={obj.bg ?? 'none'}
            stroke={border > 0 ? (obj.borderColor ?? undefined) : undefined}
            strokeWidth={border > 0 ? border : undefined}
          />
        )}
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
    <g data-thumb-text>
      {(obj.bg || border > 0) && (
        <rect
          x={obj.x}
          y={obj.y}
          width={obj.w}
          height={obj.h}
          fill={obj.bg ?? 'none'}
          stroke={border > 0 ? (obj.borderColor ?? undefined) : undefined}
          strokeWidth={border > 0 ? border : undefined}
        />
      )}
      {plainLines.length > 0 && (
        <text {...textProps} x={x} textAnchor={anchor} dominantBaseline="central">
          {plainLines.map(([runs, i]) => (
            <tspan key={i} x={x} y={mid(i)}>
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
              mid={mid(i)}
              align={obj.align === 'center' ? 'center' : obj.align === 'right' ? 'right' : 'left'}
              textProps={textProps}
            />
          ),
      )}
    </g>
  )
}

/** 带图内修改的一张面板：按它自己的 overrides 出图（与版本预览同一条 `useVariantPng`），没出来之前挂磁盘图 */
function EditedThumbImage({
  panel,
  bucket,
  rev,
  fallbackHref,
  ...box
}: {
  panel: PanelObject
  bucket: number
  /** 缓存版本号：runtime 面板没有磁盘 mtime，取 previewNonce（重跑成功 bump），其余取素材 mtime——与 exportFigures 的 stamp 同一口径 */
  rev: number
  fallbackHref: string
  look?: ThumbObject
  x: number
  y: number
  width: number
  height: number
}) {
  const archived = hasFigureSnapshotPreview(panel)
  const historical = useFigureSnapshotPreview(panel, archived)
  const variant = useVariantPng(panel.fileId, panel.overrides, bucket,
    !archived && panel.figureOrigin === undefined, rev, adoptionGuardOf(panel), {
      chart: panel.chart, chart_source: panel.chartSource, render_profile: panel.chartFrame?.renderProfile,
    })
  // runtime 面板的退路是 cache 预览，而后端 GET 版给的是「最近一次渲染」、不是这组 overrides 的图
  // （撤销回一个前端已画过的变体时它停在撤销前，QA-WIN-21）：按此刻的 overrides 取，**不是这个状态的图就不挂**
  // ——缩略图没有「近似预览」的位置，空着比挂一张撤销前的旧图诚实
  const explicit = archived || panel.figureOrigin !== undefined || !!panel.chart || panel.chartSource !== undefined
  const byState = !explicit && panel.fileKind === 'runtime' && !engineTransport()
  const runtimePreview = useRuntimePreview(panel.fileId, panel.overrides, byState, rev)
  const fallback = explicit ? null : byState ? (runtimePreview.exact === true ? runtimePreview.url : null) : fallbackHref
  return <ThumbImage fileId={panel.fileId} href={historical.url ?? variant.url ?? fallback} {...box} />
}

/** 缩略图里的一张面板图：`/api/render` 的一次失败按 `lib/imgRetry` 有界重试（候选后端的背压） */
function ThumbImage({
  fileId,
  href,
  look,
  x,
  y,
  width,
  height,
}: {
  fileId: string
  href: string | null
  /** 面板的裁剪 / 旋转 / 翻转 / 透明度（见 `ThumbObject`）；都没有时与从前逐字节相同 */
  look?: ThumbObject
  x: number
  y: number
  width: number
  height: number
}) {
  const retry = useRetryingSrc(href ?? '')
  const clipId = `thumb-crop-${useId().replace(/[^A-Za-z0-9_-]/g, '')}`
  if (!href) return null
  const crop = look?.crop
  const rot = look ? panelRotation(look as PanelObject) : 0
  const flip = !!(look?.flipH || look?.flipV)
  const faded = look?.opacity != null && look.opacity < 1
  if (crop || rot || flip || faded) {
    // 与画布 `PanelView` 同一套几何：内容（未旋转）框居中于包围盒，整图按未裁剪尺寸摆放、只露裁剪那块，
    // 再绕中心先翻转后旋转
    const cw = rotationSwaps(rot) ? height : width
    const ch = rotationSwaps(rot) ? width : height
    const cx0 = x + width / 2 - cw / 2
    const cy0 = y + height / 2 - ch / 2
    const c = crop ?? { x: 0, y: 0, w: 1, h: 1 }
    return (
      <g
        transform={panelTransformSvg(panelContentTransform(look as PanelObject), x + width / 2, y + height / 2)}
        opacity={faded ? Math.max(0, look!.opacity!) : undefined}
      >
        {crop && (
          <clipPath id={clipId}>
            <rect x={cx0} y={cy0} width={cw} height={ch} />
          </clipPath>
        )}
        <image
          data-thumb-panel={fileId}
          data-thumb-crop={crop ? '' : undefined}
          href={retry.src}
          onError={retry.onError}
          clipPath={crop ? `url(#${clipId})` : undefined}
          x={cx0 - (c.x / c.w) * cw}
          y={cy0 - (c.y / c.h) * ch}
          width={cw / c.w}
          height={ch / c.h}
          preserveAspectRatio="none"
        />
      </g>
    )
  }
  return (
    <image
      data-thumb-panel={fileId}
      href={retry.src}
      onError={retry.onError}
      x={x}
      y={y}
      width={width}
      height={height}
      preserveAspectRatio="none"
    />
  )
}

/** 面板整图（未裁剪、未旋转）的显示宽度（mm）：取图档位用 */
function thumbFullWidth(o: ThumbObject): number {
  const swaps = rotationSwaps(panelRotation(o as PanelObject))
  return (swaps ? o.h : o.w) / (o.crop?.w || 1)
}
