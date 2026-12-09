import { useMemo, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { LayoutGrid } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Button } from '@/components/ui/Button'
import { Segmented } from '@/components/ui/Segmented'
import { panelSrc } from '@/lib/api'
import { PRO_NAME } from '@/lib/brand'
import { sketchLayout, templatesFor, type SketchTemplate } from '@/lib/layoutSketch'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import type { CanvasObject, PanelObject } from '@/types/document'
import { TitaniumStar } from './ProRailMark'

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
  const byId = useMemo(() => new Map(panels.map((p) => [p.id, p])), [panels])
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
                viewBox={`0 0 ${sketch.page.w} ${sketch.page.h}`}
                className="bg-paper shadow-page ring-1 ring-border"
                // 宽 = 框宽；太高时按最大高度反推宽度，整体等比缩小居中（不让纸面被裁）
                style={{ aspectRatio: `${sketch.page.w} / ${sketch.page.h}`, width: `min(100%, ${Math.round((PREVIEW_MAX_H * sketch.page.w) / sketch.page.h)}px)` }}
                role="img"
                aria-label={t('quickLayout.previewNote')}
                data-quick-layout-sketch={sketch.template ?? undefined}
              >
                {sketch.items.map((it) => {
                  const p = byId.get(it.id)
                  const src = p ? panelSrc(p.fileId, p.fileKind, 640) : null
                  return (
                    <g key={it.id} data-sketch-item={it.id}>
                      {src ? (
                        <image
                          href={src}
                          x={it.image.x}
                          y={it.image.y}
                          width={it.image.w}
                          height={it.image.h}
                          preserveAspectRatio="xMidYMid meet"
                        />
                      ) : (
                        <rect
                          x={it.image.x}
                          y={it.image.y}
                          width={it.image.w}
                          height={it.image.h}
                          className="fill-paper-tint stroke-border"
                          strokeWidth={0.2}
                        />
                      )}
                      {/* 子图序号：粗体无衬线、各图同一字号，在图左上角外侧的标签带里（与画布「序号」同一约定） */}
                      <text
                        x={it.labelAt.x}
                        y={it.labelAt.y + strip * 0.8}
                        fontSize={strip * 0.86}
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
