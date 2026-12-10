import { useMemo, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { LayoutGrid } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Button } from '@/components/ui/Button'
import { Segmented } from '@/components/ui/Segmented'
import { PRO_NAME } from '@/lib/brand'
import { sketchLayout, templatesFor, type SketchTemplate } from '@/lib/layoutSketch'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import type { CanvasObject, PanelObject } from '@/types/document'
import { TitaniumStar } from './ProRailMark'

/** 纸面四周留的边（示意坐标 mm）：序号与图不贴着纸边 */
const PAD = 2.5
/** 预览纸面最高多少 px */
const PREVIEW_MAX_H = 400

const isPanel = (o: CanvasObject): o is PanelObject => o.type === 'panel' && !o.hidden

/**
 * 没解锁「一键排版」的用户点按钮时，原位弹出的预览浮层（ADR 0199 修订「示意预览」）。
 *
 * - 示意用**他自己画布上的图**，按期刊组图的做法画：纸面 = 目标栏宽（读画布页面宽度），各图填满栏宽、同行等高、间距统一，
 *   模板按图数给（2 张 2 种、3 张 2 种、4 张 3 种；多于 4 张取前 4 张），几何见 `lib/layoutSketch` 纯函数。这只是示意：不写文档、不求解、
 *   **不请求 `/api/pro/*`**（授权判断只在后端，ADR 0199 §九）；浮层里明确写着「示意图」。
 * - 少于两张图：示意区换成一句提示。
 * - 按钮一主一次：本期只有「了解 Pro」（打开左轨「Pro」那一页），所以它是主按钮；
 *   以后接「免费试用一次」（服务端发放，见 ADR 0199 修订）从 `tryOnce` 插槽进来，那时「了解 Pro」自动退成次按钮。
 */
export function QuickLayoutPreview({ tryOnce }: { tryOnce?: ReactNode }) {
  const { t } = useTranslation('workspace')
  const objects = useDocumentStore((s) => s.doc.objects)
  const page = useDocumentStore((s) => s.doc.page)
  const [picked, setPicked] = useState<SketchTemplate | null>(null)

  const panels = useMemo(() => objects.filter(isPanel), [objects])
  const templates = templatesFor(panels.length)
  const template = picked && templates.includes(picked) ? picked : templates[0]
  const sketch = useMemo(
    () =>
      sketchLayout(
        template ?? 'side',
        panels.map((p) => ({
          id: p.id,
          aspect: p.nativeW > 0 && p.nativeH > 0 ? p.nativeW / p.nativeH : p.h > 0 ? p.w / p.h : 1,
        })),
        page.w,
      ),
    [panels, page.w, template],
  )
  const learn = () => {
    const ui = useUiStore.getState()
    ui.setSettingsOpen(false)
    ui.setProOpen(true)
  }
  const strip = sketch.labelStrip

  return (
    <div className="flex flex-col gap-3 p-1" data-quick-layout-preview>
      <div className="flex flex-col gap-1">
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 type-title text-ink">
            <LayoutGrid size={ICON_SIZE.sm} className="text-ink-3" />
            {t('quickLayout.previewTitle')}
          </span>
          <span className="inline-flex items-center gap-1 type-caption text-ink-2" data-quick-layout-pro-mark>
            <TitaniumStar size={ICON_SIZE.sm} />
            {PRO_NAME}
          </span>
        </div>
        <p className="type-caption text-ink-2">{t('quickLayout.previewBody', { pro: PRO_NAME })}</p>
      </div>
      {sketch.items.length === 0 || !template ? (
        <p
          className="flex h-32 items-center justify-center rounded-md bg-canvas px-4 text-center type-caption"
          data-quick-layout-need-two
        >
          {t('quickLayout.needTwo')}
        </p>
      ) : (
        <>
          <Segmented
            className="w-full"
            ariaLabel={t('quickLayout.previewTitle')}
            value={template}
            onChange={setPicked}
            items={templates.map((tpl) => ({ value: tpl, label: t(`quickLayout.template.${tpl}`) }))}
          />
          <div className="flex flex-col gap-1.5">
            {/* 预览框：灰衬底只留一圈薄边；纸面 = 栏宽，高度由内容决定，放不下时整体等比缩小 */}
            <div className="flex items-center justify-center overflow-hidden rounded-md bg-canvas p-2">
              <svg
                viewBox={`${-PAD} ${-PAD} ${sketch.page.w + 2 * PAD} ${sketch.page.h + 2 * PAD}`}
                className="bg-paper shadow-page ring-1 ring-border"
                // 宽 = 框宽；太高时按最大高度反推宽度，整体等比缩小居中（不让纸面被裁）
                style={{ aspectRatio: `${sketch.page.w + 2 * PAD} / ${sketch.page.h + 2 * PAD}`, width: `min(100%, ${Math.round((PREVIEW_MAX_H * (sketch.page.w + 2 * PAD)) / (sketch.page.h + 2 * PAD))}px)` }}
                role="img"
                aria-label={t('quickLayout.previewNote')}
                data-quick-layout-sketch={sketch.template ?? undefined}
              >
                {/* 对齐参考线：各行绘图框下边、各列绘图框左边（至少两张图共用的才画） */}
                {sketch.guides.rows.map((y) => (
                  <line key={`r${y}`} x1={0} x2={sketch.page.w} y1={y} y2={y} className="stroke-accent" strokeWidth={0.2} strokeDasharray="0.9 0.7" opacity={0.75} data-sketch-guide="row" />
                ))}
                {sketch.guides.cols.map((x) => (
                  <line key={`c${x}`} x1={x} x2={x} y1={0} y2={sketch.page.h} className="stroke-accent" strokeWidth={0.2} strokeDasharray="0.9 0.7" opacity={0.75} data-sketch-guide="col" />
                ))}
                {sketch.items.map((it, idx) => {
                  const ax = it.axes
                  const tick = sketch.labelStrip * 0.28 // 刻度标签占位的字高
                  // 每张图刻度数字宽度不同（示意「错位由留白吸收」，绘图框照样对齐）
                  const room = Math.max(ax.x - it.image.x - tick * 0.9, tick)
                  const yw = Math.min(tick * (1.4 + (idx % 3) * 1.3), room)
                  const marks = [0.12, 0.5, 0.88]
                  return (
                    <g key={it.id} data-sketch-item={it.id}>
                      {marks.map((f) => (
                        <rect
                          key={`y${f}`}
                          x={ax.x - tick * 0.6 - yw}
                          y={ax.y + ax.h * (1 - f) - tick / 2}
                          width={yw}
                          height={tick}
                          rx={tick * 0.2}
                          className="fill-paper-ink/25"
                        />
                      ))}
                      {marks.map((f) => (
                        <rect
                          key={`x${f}`}
                          x={ax.x + ax.w * f - tick * 1.2}
                          y={ax.y + ax.h + tick * 0.6}
                          width={tick * 2.4}
                          height={tick}
                          rx={tick * 0.2}
                          className="fill-paper-ink/25"
                        />
                      ))}
                      <rect x={ax.x} y={ax.y} width={ax.w} height={ax.h} className="fill-none stroke-paper-ink" strokeWidth={0.25} data-sketch-axes />
                      {marks.map((f) => (
                        <path
                          key={`t${f}`}
                          d={`M${ax.x},${ax.y + ax.h * (1 - f)}h${-tick * 0.35}M${ax.x + ax.w * f},${ax.y + ax.h}v${tick * 0.35}`}
                          className="fill-none stroke-paper-ink"
                          strokeWidth={0.2}
                        />
                      ))}
                      <path
                        d={`M${ax.x},${ax.y + ax.h * (0.8 - 0.04 * (idx % 3))} C${ax.x + ax.w * 0.3},${ax.y + ax.h * 0.78} ${ax.x + ax.w * 0.45},${ax.y + ax.h * 0.28} ${ax.x + ax.w},${ax.y + ax.h * (0.22 + 0.06 * (idx % 2))}`}
                        className="fill-none stroke-paper-ink-3"
                        strokeWidth={0.3}
                        strokeLinecap="round"
                      />
                      {/* 子图序号：粗体无衬线、各图同一字号，在图左上角外侧的标签带里（与画布「序号」同一约定） */}
                      <text
                        x={it.labelAt.x}
                        y={it.labelAt.y + strip * 0.8}
                        fontSize={strip * 0.78}
                        fontWeight={700}
                        className="fill-paper-ink"
                        fontFamily="Arial, Helvetica, sans-serif"
                      >
                        {it.label}
                      </text>
                    </g>
                  )
                })}
              </svg>
            </div>
          </div>
        </>
      )}
      <div className="flex items-center justify-between gap-3">
        <p className="type-caption min-w-0">{sketch.items.length > 0 ? t('quickLayout.previewNote') : null}</p>
        <div className="flex shrink-0 items-center gap-2">
          {tryOnce}
          <Button variant={tryOnce ? 'secondary' : 'primary'} size="md" onClick={learn} data-quick-layout-learn>
            {t('quickLayout.learnPro', { pro: PRO_NAME })}
          </Button>
        </div>
      </div>
    </div>
  )
}
