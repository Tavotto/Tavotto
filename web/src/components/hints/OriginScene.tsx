/**
 * 「新功能」卡里的打开 Origin 图示意（ADR 0254）：把 `.opju` 工程打开成画布上的图，点中一条曲线改颜色与线宽。
 * 图由 `scripts/gen_feature_card_assets.py` 用 matplotlib 按 Origin 常见外观画，两张只差那条曲线。
 */
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ICON_SIZE } from '@/components/ui/Icon'
import { File } from '@/components/ui/icons'
import { Stage } from '@/vendor/stageshow/stage'
import type { Act } from '@/vendor/stageshow/act'
import './hintScenes.css'
import './styleBrushScene.css'
import './originScene.css'
import before from './featureCards/origin-before.svg'
import after from './featureCards/origin-after.svg'

type S = { opened: boolean; selected: boolean; edited: boolean }
const START: S = { opened: false, selected: false, edited: false }
const DONE: S = { opened: true, selected: true, edited: true }
/** 被点中那条曲线上的几个点（占图幅的百分比），画成选中的样子 */
const HANDLES = [[27.6, 62.1], [42.3, 45.6], [57.0, 37.1], [71.7, 32.8], [86.4, 30.6]]
const REST = { x: 440, y: 244 }
/** 示意用的工程文件名：文件名不翻译 */
const FILE_NAME = 'Figure 3.opju'
/** 演两遍后停在结果；指针移上来再演 */
const LOOPS = 2

export default function OriginScene({ theme }: { theme: 'light' | 'dark' }) {
  useTranslation('dialogs')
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
        await a.wait(900)
        await a.click('or-file')
        await a.set({ opened: true })
        await a.wait(1200)
        await a.click('or-curve')
        await a.set({ selected: true })
        await a.wait(450)
        await a.set({ edited: true })
        await a.wait(500)
        await a.move(REST)
        await a.wait(2400)
        loops.current += 1
        if (loops.current >= LOOPS) setResting(true)
      }}
      cursor={{ at: REST, ripple: true, idle: 1500 }}
    >
      {(s) => (
        <div className="hint-work" data-or-scene>
          <div className="sb-sheet" style={{ left: 108, top: 24, width: 264, height: 176 }}>
            <img src={before} alt="" draggable={false} className="sb-after" data-show={s.opened || undefined} />
            <img src={after} alt="" draggable={false} className="or-edited" data-show={s.edited || undefined} />
            {s.selected && HANDLES.map(([x, y]) => <i key={x} className="or-handle" style={{ left: `${x}%`, top: `${y}%` }} />)}
            <i className="or-curve" data-target="or-curve" />
          </div>
          <div className="sb-brush" data-target="or-file">
            <File size={ICON_SIZE.sm} />
            <span>{FILE_NAME}</span>
          </div>
        </div>
      )}
    </Stage>
  )
}
