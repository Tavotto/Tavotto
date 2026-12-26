/**
 * 「新功能」卡里的改图助手示意（ADR 0254 / 0245）：问一句 → 回答是逐项核对的清单 → 调字号，图随之重画，应用后清单那一行自动打勾
 * → 指到哪套配色，图就先换成哪一套，点了才算选定。先后与真行为一致（较早的清单在后面的修改之后仍会重新核对，`useLiveAnswer`）；
 * 真界面里「确定」之后还有一张修改方案卡，这里略去。图由 `scripts/gen_feature_card_assets.py` 用 matplotlib 真画，只差字号与配色。
 */
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Check, Minus, Plus, X } from '@/components/ui/icons'
import { Stage } from '@/vendor/stageshow/stage'
import type { Act } from '@/vendor/stageshow/act'
import './hintScenes.css'
import './styleBrushScene.css'
import './previewScene.css'
import at5 from './featureCards/answer-5.svg'
import at65 from './featureCards/answer-6.5.svg'
import at7 from './featureCards/answer-7.svg'
import a from './featureCards/answer-a.svg'
import b from './featureCards/answer-b.svg'
import c from './featureCards/answer-c.svg'

type Figure = 'at5' | 'at65' | 'at7' | 'a' | 'b' | 'c'
type S = { answered: boolean; block: 'none' | 'tune' | 'palettes'; pt: number; fixed: boolean; figure: Figure; chosen: boolean }
const START: S = { answered: false, block: 'none', pt: 6, fixed: false, figure: 'at5', chosen: false }
const DONE: S = { answered: true, block: 'palettes', pt: 7, fixed: true, figure: 'a', chosen: true }
const FIGURES: Record<Figure, string> = { at5, at65, at7, a, b, c }
/** 与图里那四组柱子的颜色一致（`ANSWER_COLORS`，文档内容、不是界面色） */
const PALETTES: [Figure, string[]][] = [
  ['a', ['#264653', '#2a9d8f', '#e9c46a', '#e76f51']],
  ['b', ['#3b4992', '#7a7fb8', '#b3a6cf', '#e2a6b5']],
  ['c', ['#4d4d4d', '#7f9c96', '#c2a878', '#a65f4e']],
]
const REST = { x: 452, y: 254 }
/** 演两遍后停在结果；指针移上来再演 */
const LOOPS = 2

export default function PreviewScene({ theme }: { theme: 'light' | 'dark' }) {
  const { t } = useTranslation(['dialogs', 'ai'])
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
      script={async (act: Act<S>) => {
        await act.set(START)
        await act.wait(700)
        await act.set({ answered: true })
        await act.wait(1100)
        await act.set({ block: 'tune' })
        await act.wait(500)
        await act.click('pv-plus')
        await act.set({ pt: 6.5, figure: 'at65' })
        await act.wait(350)
        await act.click('pv-plus')
        await act.set({ pt: 7, figure: 'at7' })
        await act.wait(500)
        await act.click('pv-apply')
        await act.set({ fixed: true })
        await act.wait(1100)
        await act.set({ block: 'palettes' })
        await act.wait(400)
        for (const figure of ['c', 'b', 'a'] as const) {
          await act.move(`pv-${figure}`)
          await act.set({ figure })
          await act.wait(600)
        }
        await act.click()
        await act.set({ chosen: true })
        await act.wait(500)
        await act.move(REST)
        await act.wait(2400)
        loops.current += 1
        if (loops.current >= LOOPS) setResting(true)
      }}
      cursor={{ at: REST, ripple: true, idle: 1500 }}
    >
      {(s) => (
        <div className="hint-work" data-pv-scene>
          <div className="sb-sheet" style={{ left: 20, top: 36, width: 240, height: 198 }}>
            {(Object.keys(FIGURES) as Figure[]).map((k) => (
              <img key={k} src={FIGURES[k]} alt="" draggable={false} className="pv-figure" data-show={k === s.figure || undefined} />
            ))}
          </div>
          <div className="pv-chat">
            <div className="pv-ask">{t('announcement.preview.sample')}</div>
            <div className="pv-checks" data-show={s.answered || undefined}>
              <div data-ok={s.fixed || undefined}>
                <i>{s.fixed ? <Check size={ICON_SIZE.sm} /> : <X size={ICON_SIZE.sm} />}</i>
                <span>{t('submissionCheck.name.font_size_min')}</span>
                <b>{s.fixed ? 7 : 5} pt</b>
              </div>
              <div data-ok>
                <i>
                  <Check size={ICON_SIZE.sm} />
                </i>
                <span>{t('submissionCheck.name.line_width_min')}</span>
                <b>0.8 pt</b>
              </div>
              <div data-ok>
                <i>
                  <Check size={ICON_SIZE.sm} />
                </i>
                <span>{t('submissionCheck.name.width_final')}</span>
                <b>61 mm</b>
              </div>
            </div>
            <div className="pv-block" data-show={s.block === 'tune' || undefined}>
              <div className="pv-tune">
                <i>
                  <Minus size={ICON_SIZE.sm} />
                </i>
                <b>{s.pt} pt</b>
                <i data-target="pv-plus">
                  <Plus size={ICON_SIZE.sm} />
                </i>
                <em data-target="pv-apply">{t('ai:changePlan.dialog.apply')}</em>
              </div>
            </div>
            <div className="pv-block" data-show={s.block === 'palettes' || undefined}>
              {PALETTES.map(([figure, colors]) => (
                <div key={figure} className="pv-row" data-target={`pv-${figure}`} data-on={s.figure === figure || undefined}>
                  {colors.map((color) => (
                    <i key={color} style={{ background: color }} />
                  ))}
                  <b data-show={(s.chosen && s.figure === figure) || undefined}>
                    <Check size={ICON_SIZE.sm} />
                  </b>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </Stage>
  )
}
