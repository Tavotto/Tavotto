import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { cn } from '@/lib/utils'
import { useChartGalleryStore } from '@/store/chartGalleryStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import beeswarmUrl from './chartGallery/beeswarm.webp'
import blandAltmanUrl from './chartGallery/bland_altman.webp'
import boxPointsUrl from './chartGallery/box_points.webp'
import bubbleUrl from './chartGallery/bubble.webp'
import curves3DUrl from './chartGallery/curves_3d.webp'
import densityUrl from './chartGallery/density.webp'
import ecdfUrl from './chartGallery/ecdf.webp'
import eventRasterUrl from './chartGallery/event_raster.webp'
import forestUrl from './chartGallery/forest.webp'
import heatmapUrl from './chartGallery/heatmap.webp'
import histUrl from './chartGallery/hist.webp'
import lineBandUrl from './chartGallery/line_band.webp'
import lineErrUrl from './chartGallery/line_err.webp'
import networkUrl from './chartGallery/network.webp'
import offsetLinesUrl from './chartGallery/offset_lines.webp'
import peakFitUrl from './chartGallery/peak_fit.webp'
import pieUrl from './chartGallery/pie.webp'
import pointsErrUrl from './chartGallery/points_err.webp'
import pointsMeanUrl from './chartGallery/points_mean.webp'
import radarUrl from './chartGallery/radar.webp'
import ridgelineUrl from './chartGallery/ridgeline.webp'
import ridges3DUrl from './chartGallery/ridges_3d.webp'
import sankeyUrl from './chartGallery/sankey.webp'
import scatterFitUrl from './chartGallery/scatter_fit.webp'
import shapDashboardUrl from './chartGallery/shap_dashboard.webp'
import signalStackUrl from './chartGallery/signal_stack.webp'
import taucUrl from './chartGallery/tauc.webp'
import volcanoUrl from './chartGallery/volcano.webp'
import gallery from './chartGallery/gallery.json'

type GalleryItem = (typeof gallery)[number]

/** 样张逐个 import（换算守卫不许 `import.meta.glob`）；漏登记由 chartGallery.test.tsx 拦 */
const IMAGES: Record<string, string> = {
  beeswarm: beeswarmUrl,
  bland_altman: blandAltmanUrl,
  box_points: boxPointsUrl,
  bubble: bubbleUrl,
  curves_3d: curves3DUrl,
  density: densityUrl,
  ecdf: ecdfUrl,
  event_raster: eventRasterUrl,
  forest: forestUrl,
  heatmap: heatmapUrl,
  hist: histUrl,
  line_band: lineBandUrl,
  line_err: lineErrUrl,
  network: networkUrl,
  offset_lines: offsetLinesUrl,
  peak_fit: peakFitUrl,
  pie: pieUrl,
  points_err: pointsErrUrl,
  points_mean: pointsMeanUrl,
  radar: radarUrl,
  ridgeline: ridgelineUrl,
  ridges_3d: ridges3DUrl,
  sankey: sankeyUrl,
  scatter_fit: scatterFitUrl,
  shap_dashboard: shapDashboardUrl,
  signal_stack: signalStackUrl,
  tauc: taucUrl,
  volcano: volcanoUrl,
}
const imageOf = (id: string) => IMAGES[id]
const PURPOSES = ['compare_groups', 'trend', 'relationship', 'distribution'] as const

/** 备选里同一种画法的几个码；Bland-Altman 图的码就是「散点」，别的表里命中的不是它，不记 */
const codesOf = (item: GalleryItem) => (item.id === 'peak_fit' ? ['peak_fit', 'peak_fit_raised'] : item.id === 'bland_altman' ? [] : [item.code])

/**
 * 图库：能画哪些图、各需要什么样的表。图与示例表由 `scripts/gen_chart_gallery.py` 用产品自己的出图链路生成，不摆画不出来的。
 * 一个对话框两层：缩略图网格（按目的分组）→ 点开一张，看大图与示例表。`onUse` = 关掉图库、去选自己的数据。
 */
export function ChartGallery({ onUse }: { onUse: () => void }) {
  const { t } = useTranslation('ai')
  const open = useChartGalleryStore((s) => s.open)
  const [picked, setPicked] = useState<GalleryItem | null>(null)
  const grid = useRef<HTMLDivElement>(null)
  const lastId = useRef<string | null>(null)
  useEffect(() => {
    if (open) setPicked(null)
  }, [open])
  // 从大图返回：焦点回到刚才点的那一张
  useEffect(() => {
    if (picked || !lastId.current) return
    grid.current?.querySelector<HTMLButtonElement>(`[data-gallery-item="${lastId.current}"]`)?.focus()
    lastId.current = null
  }, [picked])
  const titleOf = (item: GalleryItem) => (item.id === 'bland_altman' ? t('dataFigureV2.gallery.blandAltman.title') : t(`dataFigureV2.candidate.${item.code}.title`))
  const whyOf = (item: GalleryItem) => (item.id === 'bland_altman' ? t('dataFigureV2.gallery.blandAltman.why') : t(`dataFigureV2.candidate.${item.code}.why`))
  const { setOpen, want } = useChartGalleryStore.getState()
  return (
    <Dialog
      open={open}
      onOpenChange={setOpen}
      onEscape={() => (picked ? setPicked(null) : setOpen(false))}
      title={picked ? titleOf(picked) : t('dataFigureV2.gallery.title')}
      size="xl"
      height="min(660px, 86vh)"
      anchor="chart-gallery"
      footer={
        picked
          ? {
              start: (
                <Button variant="secondary" size="lg" data-gallery-back onClick={() => setPicked(null)}>
                  {t('dataFigureV2.gallery.back')}
                </Button>
              ),
              primary: (
                <Button
                  variant="primary"
                  size="lg"
                  data-gallery-use
                  onClick={() => {
                    want(codesOf(picked), titleOf(picked), useDataFigureStore.getState().session)
                    setOpen(false)
                    onUse()
                  }}
                >
                  {t('dataFigureV2.gallery.useMine')}
                </Button>
              ),
            }
          : undefined
      }
    >
      {picked ? (
        <GalleryDetail item={picked} why={whyOf(picked)} alt={titleOf(picked)} />
      ) : (
        <div ref={grid} className="flex flex-col gap-5 pb-2">
          {PURPOSES.map((purpose) => (
            <section key={purpose} aria-label={t(`dataFigureV2.purpose.${purpose}`)}>
              <h3 className="mb-2 text-sm font-medium text-ink-2">{t(`dataFigureV2.purpose.${purpose}`)}</h3>
              <div className="grid grid-cols-4 gap-3 max-[640px]:grid-cols-2">
                {gallery
                  .filter((item) => item.purpose === purpose)
                  .map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      data-gallery-item={item.id}
                      onClick={() => {
                        lastId.current = item.id
                        setPicked(item)
                      }}
                      className="group flex min-w-0 flex-col gap-1.5 rounded-lg text-left outline-none focus-visible:focus-ring"
                    >
                      <span className="block w-full overflow-hidden rounded-lg border border-line bg-paper p-1.5 transition-shadow group-hover:shadow-pop">
                        <img src={imageOf(item.id)} alt="" draggable={false} loading="lazy" className="block aspect-4/3 w-full object-contain" />
                      </span>
                      <span className="truncate px-0.5 text-sm">{titleOf(item)}</span>
                    </button>
                  ))}
              </div>
            </section>
          ))}
        </div>
      )}
    </Dialog>
  )
}

function GalleryDetail({ item, why, alt }: { item: GalleryItem; why: string; alt: string }) {
  const { t } = useTranslation('ai')
  const numeric = item.columns.map((_, j) => item.rows.every((r) => r[j] !== '' && Number.isFinite(Number(r[j]))))
  return (
    <div data-gallery-detail={item.id} className="flex flex-col gap-3">
      <p className="text-sm text-ink-2">{why}</p>
      <div className="flex justify-center rounded-lg bg-surface-hover p-3">
        <img src={imageOf(item.id)} alt={alt} draggable={false} className="block h-[280px] max-w-full rounded-md bg-paper object-contain p-2 shadow-pop" />
      </div>
      <div>
        <h3 className="mb-1 text-sm font-medium text-ink-2">{t('dataFigureV2.gallery.sample')}</h3>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm tabular-nums">
            <thead>
              <tr>
                {item.columns.map((c, j) => (
                  <th key={c} scope="col" className={cn('whitespace-nowrap py-1 pr-7 font-medium last:pr-0', numeric[j] ? 'text-right' : 'text-left')}>
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {item.rows.map((r, i) => (
                <tr key={i} className="border-t border-line">
                  {r.map((c, j) => (
                    <td key={j} className={cn('whitespace-nowrap py-1 pr-7 last:pr-0', numeric[j] ? 'text-right' : 'text-left')}>
                      {c}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
