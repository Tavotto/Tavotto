/**
 * 「一键排版」预览浮层里的 stage view 小动画（ADR 0199 修订「示意预览」，体验报告 v3.1 Pro A；舞台约定同 ADR 0177 动画卡）：
 * 先摆一组示例示意图，随意乱放（大小不一、位置歪斜、绘图框错开、字号不一），光标点一下「一键排版」，
 * 过渡到排好的状态——同行绘图框下边对齐、同列左边对齐、字号统一、序号 (a)(b)… 落位，并亮出对齐参考线。
 * 减少动态效果时舞台直接显示排好的终态（`poster`）。**只许从 `components/hints/` 引用 `vendor/stageshow`**，所以场景放在这里，
 * 浮层按需加载（没点开预览的会话一个字节都不下）。几何只由纯函数 `lib/layoutSketchScene` 给；不写文档、不请求 `/api/pro/*`。
 */
import { useMemo, type CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import { ICON_SIZE } from '@/components/ui/Icon'
import { LayoutGrid } from '@/components/ui/icons'
import { buildScene, SCENE_H, SCENE_PAPER, SCENE_W, type Pose, type SceneTemplate } from '@/lib/layoutSketchScene'
import { Stage } from '@/vendor/stageshow/stage'
import type { Act } from '@/vendor/stageshow/act'
import './hintScenes.css'
import './quickLayoutScene.css'

type S = { tidy: boolean; pressed: boolean }
const MESSY: S = { tidy: false, pressed: false }
const TIDY: S = { tidy: true, pressed: false }
const REST = { x: 292, y: 186 }

const script = async (a: Act<S>) => {
  await a.wait(900)
  await a.move('ql-btn')
  await a.set({ pressed: true })
  await a.wait(140)
  await a.set({ tidy: true, pressed: false })
  await a.wait(1100)
  await a.move(REST)
}

const CURVES = ['M0 82 C30 80 45 28 100 20', 'M0 22 C25 24 50 70 100 78']
const TICKS = [0.14, 0.5, 0.86]

const px = (n: number) => `${n.toFixed(2)}px`

function axesStyle(p: Pose): CSSProperties {
  return { left: px(p.axes.x), top: px(p.axes.y), width: px(p.axes.w), height: px(p.axes.h), transform: `rotate(${p.rot.toFixed(2)}deg)` }
}

export default function QuickLayoutScene({ template, theme }: { template: SceneTemplate; theme: 'light' | 'dark' }) {
  const { t } = useTranslation('workspace')
  const scene = useMemo(() => buildScene(template), [template])
  return (
    <Stage<S>
      specimen
      unframed
      width={SCENE_W}
      height={SCENE_H}
      theme={theme}
      play="once"
      className="hint-stage"
      initial={MESSY}
      poster={TIDY}
      script={script}
      cursor={{ at: REST, idle: 1500 }}
    >
      {(s) => (
        <div className="hint-work" data-ql-scene={template} data-state={s.tidy ? 'tidy' : 'messy'}>
          <div className="hint-page" style={{ left: SCENE_PAPER.x, top: SCENE_PAPER.y, width: SCENE_PAPER.w, height: SCENE_PAPER.h }} />
          {scene.guides.rows.map((y) => (
            <i key={`r${y}`} className="ql-guide" data-dir="row" data-show={s.tidy || undefined} style={{ top: px(y), left: SCENE_PAPER.x, width: SCENE_PAPER.w }} />
          ))}
          {scene.guides.cols.map((x) => (
            <i key={`c${x}`} className="ql-guide" data-dir="col" data-show={s.tidy || undefined} style={{ left: px(x), top: SCENE_PAPER.y, height: SCENE_PAPER.h }} />
          ))}
          {scene.items.map((it) => {
            const p = s.tidy ? it.tidy : it.messy
            return (
              <div key={it.id} data-ql-item={it.text}>
                <div className="ql-axes" data-ql-axes style={axesStyle(p)}>
                  {TICKS.map((f) => (
                    <b key={`y${f}`} className="ql-tick" style={{ right: 'calc(100% + 3px)', top: `${f * 100}%`, width: px(p.yTickW), height: px(p.tickH), marginTop: px(-p.tickH / 2) }} />
                  ))}
                  {TICKS.map((f) => (
                    <b key={`x${f}`} className="ql-tick" style={{ top: 'calc(100% + 3px)', left: `${f * 100}%`, width: '7px', height: px(p.tickH), marginLeft: '-3.5px' }} />
                  ))}
                  <svg className="ql-curve" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
                    <path d={CURVES[it.tone]} className="hint-plot__curve" data-tone={it.tone} vectorEffect="non-scaling-stroke" />
                  </svg>
                </div>
                <span className="ql-label" data-ql-label style={{ left: px(p.label.x), top: px(p.label.y), fontSize: px(p.label.size) }}>
                  {it.text}
                </span>
              </div>
            )
          })}
          <div className="ql-btn" data-target="ql-btn" data-pressed={s.pressed || undefined}>
            <LayoutGrid size={ICON_SIZE.sm} />
            {t('quickLayout.previewTitle')}
          </div>
        </div>
      )}
    </Stage>
  )
}
