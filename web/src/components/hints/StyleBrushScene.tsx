/**
 * 「新功能」卡里的样式刷示意（ADR 0254 / 0250）：左边是喜欢的那张图，右边是 matplotlib 默认外观的另一张；
 * 拿起样式刷、点一下右边的图，它就换成左边的颜色、线宽与字体，数据不变——与真行为一致（`BrushArm`：拿起后点哪张刷哪张）。
 * 图由 `scripts/gen_feature_card_assets.py` 用 matplotlib 真画。放在这里是因为 vendor/stageshow 只许从 components/hints 引用。
 */
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Paintbrush } from '@/components/ui/icons'
import { Stage } from '@/vendor/stageshow/stage'
import type { Act } from '@/vendor/stageshow/act'
import './hintScenes.css'
import './styleBrushScene.css'
import source from './featureCards/brush-source.svg'
import before from './featureCards/brush-before.svg'
import after from './featureCards/brush-after.svg'

type S = { armed: boolean; over: boolean; applied: boolean }
const START: S = { armed: false, over: false, applied: false }
const REST = { x: 440, y: 244 }
/** 演两遍后停在套用好的样子；指针移上来再演 */
const LOOPS = 2

const script = async (a: Act<S>) => {
  await a.wait(900)
  await a.click('sb-brush')
  await a.set({ armed: true })
  await a.wait(250)
  await a.move('sb-target')
  await a.set({ over: true })
  await a.wait(200)
  await a.click()
  await a.set({ applied: true, armed: false, over: false })
  await a.wait(500)
  await a.move(REST)
  await a.wait(2400)
}

export default function StyleBrushScene({ theme }: { theme: 'light' | 'dark' }) {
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
      initial={resting ? { ...START, applied: true } : START}
      poster={{ ...START, applied: true }}
      script={async (a) => {
        await a.set(START)
        await script(a)
        loops.current += 1
        if (loops.current >= LOOPS) setResting(true)
      }}
      cursor={{ at: REST, ripple: true, idle: 1500 }}
    >
      {(s) => (
        <div className="hint-work" data-sb-scene>
          <div className="sb-sheet" style={{ left: 24, top: 60, width: 168, height: 126 }}>
            <img src={source} alt="" draggable={false} />
          </div>
          <div className="sb-sheet" style={{ left: 202, top: 32, width: 224, height: 168 }} data-target="sb-target" data-over={s.over || undefined}>
            <img src={before} alt="" draggable={false} />
            <img src={after} alt="" draggable={false} className="sb-after" data-show={s.applied || undefined} />
          </div>
          <div className="sb-brush" data-armed={s.armed || undefined}>
            <b data-target="sb-brush">
              <Paintbrush size={ICON_SIZE.md} />
            </b>
            <span>{t('announcement.styleBrush.sample')}</span>
            <i data-tone="1" />
            <i data-tone="2" />
            <i data-tone="3" />
          </div>
        </div>
      )}
    </Stage>
  )
}
