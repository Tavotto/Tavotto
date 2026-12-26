/**
 * 「新功能」卡里的先看效果示意（ADR 0254 / 0245）：改图助手推荐几套配色，指到哪一行、图就先换成哪一套；点了才算选定。
 * 图由 `scripts/gen_feature_card_assets.py` 用 matplotlib 真画，四张只差配色。
 */
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Check } from '@/components/ui/icons'
import { Stage } from '@/vendor/stageshow/stage'
import type { Act } from '@/vendor/stageshow/act'
import './hintScenes.css'
import './styleBrushScene.css'
import './previewScene.css'
import p0 from './featureCards/preview-0.svg'
import p1 from './featureCards/preview-1.svg'
import p2 from './featureCards/preview-2.svg'
import p3 from './featureCards/preview-3.svg'

type S = { asked: boolean; look: number; chosen: boolean }
const START: S = { asked: false, look: 0, chosen: false }
const DONE: S = { asked: true, look: 1, chosen: true }
const FIGURES = [p0, p1, p2, p3]
/** 与图里那四组柱子的颜色一致（`PREVIEW_COLORS`，文档内容、不是界面色） */
const PALETTES = [
  ['#264653', '#2a9d8f', '#e9c46a', '#e76f51'],
  ['#3b4992', '#7a7fb8', '#b3a6cf', '#e2a6b5'],
  ['#4d4d4d', '#7f9c96', '#c2a878', '#a65f4e'],
]
const REST = { x: 440, y: 244 }
/** 演两遍后停在结果；指针移上来再演 */
const LOOPS = 2

export default function PreviewScene({ theme }: { theme: 'light' | 'dark' }) {
  const { t } = useTranslation('dialogs')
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
        await a.wait(800)
        await a.set({ asked: true })
        await a.wait(700)
        for (const look of [3, 2, 1]) {
          await a.move(`pv-${look}`)
          await a.set({ look })
          await a.wait(650)
        }
        await a.click()
        await a.set({ chosen: true })
        await a.wait(500)
        await a.move(REST)
        await a.wait(2400)
        loops.current += 1
        if (loops.current >= LOOPS) setResting(true)
      }}
      cursor={{ at: REST, ripple: true, idle: 1500 }}
    >
      {(s) => (
        <div className="hint-work" data-pv-scene>
          <div className="sb-sheet" style={{ left: 24, top: 36, width: 264, height: 198 }}>
            {FIGURES.map((src, i) => (
              <img key={src} src={src} alt="" draggable={false} className="pv-figure" data-show={i === 0 || i === s.look || undefined} />
            ))}
          </div>
          <div className="pv-ask">{t('announcement.preview.sample')}</div>
          <div className="pv-list" data-show={s.asked || undefined}>
            {PALETTES.map((colors, i) => (
              <div key={colors[0]} className="pv-row" data-target={`pv-${i + 1}`} data-on={s.look === i + 1 || undefined}>
                {colors.map((c) => (
                  <i key={c} style={{ background: c }} />
                ))}
                <b data-show={(s.chosen && s.look === i + 1) || undefined}>
                  <Check size={ICON_SIZE.sm} />
                </b>
              </div>
            ))}
          </div>
        </div>
      )}
    </Stage>
  )
}
