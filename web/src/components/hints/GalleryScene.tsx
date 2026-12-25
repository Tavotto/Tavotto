/**
 * 「新功能」卡里的图库示意（ADR 0254）：缩略图 → 点开一张 → 换成自己的数据，图型不变。
 * 样张就是图库里的那些；换数据后的那张（`gallery-mine.webp`）也由产品自己的出图链路画（`gen_feature_card_assets.py --mine`）。
 */
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ICON_SIZE } from '@/components/ui/Icon'
import { FileUp } from '@/components/ui/icons'
import { Stage } from '@/vendor/stageshow/stage'
import type { Act } from '@/vendor/stageshow/act'
import './hintScenes.css'
import './styleBrushScene.css'
import './galleryScene.css'
import boxPoints from '../datastudio/chartGallery/box_points.webp'
import heatmap from '../datastudio/chartGallery/heatmap.webp'
import ridgeline from '../datastudio/chartGallery/ridgeline.webp'
import sankey from '../datastudio/chartGallery/sankey.webp'
import lineBand from '../datastudio/chartGallery/line_band.webp'
import radar from '../datastudio/chartGallery/radar.webp'
import peakFit from '../datastudio/chartGallery/peak_fit.webp'
import forest from '../datastudio/chartGallery/forest.webp'
import mine from './featureCards/gallery-mine.webp'

type S = { zoomed: boolean; mine: boolean }
const START: S = { zoomed: false, mine: false }
const DONE: S = { zoomed: true, mine: true }
const GRID = [boxPoints, heatmap, ridgeline, sankey, peakFit, lineBand, radar, forest]
const PICK = GRID.indexOf(lineBand)
const REST = { x: 440, y: 244 }
/** 演两遍后停在结果；指针移上来再演 */
const LOOPS = 2

export default function GalleryScene({ theme }: { theme: 'light' | 'dark' }) {
  const { t } = useTranslation('ai')
  const loops = useRef(0)
  const [resting, setResting] = useState(false)
  return (
    <Stage<S>
      key={resting ? 'rest' : 'run'}
      specimen
      unframed
      width={480}
      height={270}
      theme={theme}
      play={resting ? 'hover' : 'loop'}
      className={resting ? 'hint-stage sb-rest' : 'hint-stage'}
      initial={resting ? DONE : START}
      poster={DONE}
      script={async (a: Act<S>) => {
        await a.set(START)
        await a.wait(1300)
        await a.click('gl-pick')
        await a.set({ zoomed: true })
        await a.wait(1100)
        await a.click('gl-use')
        await a.set({ mine: true })
        await a.wait(600)
        await a.move(REST)
        await a.wait(2400)
        loops.current += 1
        if (loops.current >= LOOPS) setResting(true)
      }}
      cursor={{ at: REST, ripple: true, idle: 1500 }}
    >
      {(s) => (
        <div className="hint-work" data-gl-scene>
          <div className="gl-grid" data-away={s.zoomed || undefined}>
            {GRID.map((src, i) => (
              <div key={src} className="sb-sheet gl-cell" data-target={i === PICK ? 'gl-pick' : undefined}>
                <img src={src} alt="" draggable={false} />
              </div>
            ))}
          </div>
          <div className="sb-sheet gl-big" data-show={s.zoomed || undefined}>
            <img src={lineBand} alt="" draggable={false} />
            <img src={mine} alt="" draggable={false} className="sb-after" data-show={s.mine || undefined} />
          </div>
          <div className="sb-brush gl-use" data-show={s.zoomed || undefined} data-target="gl-use">
            <FileUp size={ICON_SIZE.sm} />
            <span>{t('dataFigureV2.gallery.useMine')}</span>
          </div>
        </div>
      )}
    </Stage>
  )
}
