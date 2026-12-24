/**
 * 「新功能」卡里的机理图示意（ADR 0254 / 0223）：写下主题 → 画出整张图 → 点中一个箭头改颜色（画好的是矢量对象，能继续改）。
 * 图是「绘制机理图」真画出来的一张（Claude 订阅，2026-12-23），没有修饰；真实绘制要几分钟，这里只演先后。
 */
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ICON_SIZE } from '@/components/ui/Icon'
import { ArrowUp } from '@/components/ui/icons'
import { Stage } from '@/vendor/stageshow/stage'
import type { Act } from '@/vendor/stageshow/act'
import './hintScenes.css'
import './styleBrushScene.css'
import './diagramScene.css'
import figure from './featureCards/diagram-heatpipe.webp'

type S = { text: string; drawn: boolean; selected: boolean; tinted: boolean }
const START: S = { text: '', drawn: false, selected: false, tinted: false }
const REST = { x: 440, y: 244 }
/** 演两遍后停在画好的样子；指针移上来再演 */
const LOOPS = 2

export default function DiagramScene({ theme }: { theme: 'light' | 'dark' }) {
  const { t } = useTranslation('dialogs')
  const loops = useRef(0)
  const [resting, setResting] = useState(false)
  const sample = t('announcement.diagram.sample')
  const done: S = { text: sample, drawn: true, selected: true, tinted: true }
  return (
    <Stage<S>
      key={resting ? 'rest' : 'run'}
      specimen
      unframed
      width={480}
      height={270}
      theme={theme}
      play={resting ? 'hover' : 'loop'}
      className="hint-stage"
      initial={resting ? done : START}
      poster={done}
      script={async (a: Act<S>) => {
        await a.set(START)
        await a.wait(700)
        await a.type('text', sample)
        await a.wait(250)
        await a.click('dg-send')
        await a.set({ drawn: true })
        await a.wait(1300)
        await a.click('dg-arrow')
        await a.set({ selected: true })
        await a.wait(500)
        await a.set({ tinted: true })
        await a.wait(500)
        await a.move(REST)
        await a.wait(2400)
        loops.current += 1
        if (loops.current >= LOOPS) setResting(true)
      }}
      cursor={{ at: REST, ripple: true, idle: 1500 }}
    >
      {(s) => (
        <div className="hint-work" data-dg-scene>
          <div className="sb-sheet" style={{ left: 96, top: 12, width: 288, height: 192 }}>
            <img src={figure} alt="" draggable={false} className="sb-after" data-show={s.drawn || undefined} />
            {/* 图里那支「Vapor」箭头：坐标取自原图 1500 × 1000 */}
            <svg viewBox="0 0 1500 1000" className="dg-over">
              <path d="M549 363H892V337L951 392L892 446V420H549Z" className="dg-tint" data-show={s.tinted || undefined} />
              {s.selected && (
                <g className="dg-frame">
                  <rect x="536" y="324" width="428" height="135" />
                  {[536, 964].flatMap((x) => [324, 459].map((y) => <rect key={`${x}-${y}`} x={x - 13} y={y - 13} width="26" height="26" data-handle />))}
                </g>
              )}
            </svg>
            <i className="dg-arrow" data-target="dg-arrow" />
          </div>
          <div className="sb-brush dg-prompt">
            <span>{s.text}</span>
            <b data-target="dg-send" data-ready={s.text === sample || undefined}>
              <ArrowUp size={ICON_SIZE.sm} />
            </b>
          </div>
        </div>
      )}
    </Stage>
  )
}
