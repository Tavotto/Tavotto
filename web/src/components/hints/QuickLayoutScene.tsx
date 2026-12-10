/**
 * 「一键排版」预览浮层里的 stage view 小动画（ADR 0199 修订「示意预览」，体验报告 v3.1 Pro A；舞台约定同 ADR 0177 动画卡）：
 * 一个场景——四张示例科研图（matplotlib 预渲染的静态 SVG，`scripts/gen_quick_layout_preview_assets.py`）乱放在纸上：
 * 图幅不一、字号不一、绘图框错开、微微歪斜；光标点一下「一键排版」，每张图在乱放版与排好版（统一图幅 / 字号 / axes.position）之间
 * 做位置、尺寸、旋转过渡并交叉淡入，落成一键排版求解器真排出的 2 × 2 网格，序号 (a)(b)(c)(d) 随后落位。
 * 减少动态效果时舞台直接显示排好的终态（`poster`）。**只许从 `components/hints/` 引用 `vendor/stageshow`**，所以场景放在这里，
 * 浮层按需加载（没点开预览的会话一个字节都不下）。几何只由纯函数 `lib/quickLayoutDemo` 给；不写文档、不请求 `/api/pro/*`。
 */
import { useMemo, type CSSProperties } from 'react'
import { useTranslation } from 'react-i18next'
import { ICON_SIZE } from '@/components/ui/Icon'
import { LayoutGrid } from '@/components/ui/icons'
import { buildScene, SCENE_H, SCENE_PAPER, SCENE_W, type Pose } from '@/lib/quickLayoutDemo'
import { Stage } from '@/vendor/stageshow/stage'
import type { Act } from '@/vendor/stageshow/act'
import './hintScenes.css'
import './quickLayoutScene.css'
import amessy from './quickLayoutPreview/a-messy.svg'
import atidy from './quickLayoutPreview/a-tidy.svg'
import bmessy from './quickLayoutPreview/b-messy.svg'
import btidy from './quickLayoutPreview/b-tidy.svg'
import cmessy from './quickLayoutPreview/c-messy.svg'
import ctidy from './quickLayoutPreview/c-tidy.svg'
import dmessy from './quickLayoutPreview/d-messy.svg'
import dtidy from './quickLayoutPreview/d-tidy.svg'

const URLS: Record<string, string> = {
  'a-messy.svg': amessy,
  'a-tidy.svg': atidy,
  'b-messy.svg': bmessy,
  'b-tidy.svg': btidy,
  'c-messy.svg': cmessy,
  'c-tidy.svg': ctidy,
  'd-messy.svg': dmessy,
  'd-tidy.svg': dtidy,
}
const url = (file: string) => URLS[file]

type S = { tidy: boolean; pressed: boolean }
const MESSY: S = { tidy: false, pressed: false }
const TIDY: S = { tidy: true, pressed: false }
const REST = { x: 296, y: 232 }
const LETTERS = ['a', 'b', 'c', 'd']

const script = async (a: Act<S>) => {
  await a.wait(650)
  await a.move('ql-btn')
  await a.set({ pressed: true })
  await a.wait(140)
  await a.set({ tidy: true, pressed: false })
  await a.wait(1500)
  await a.move(REST)
}

const px = (n: number) => `${n.toFixed(2)}px`

function boxStyle(p: Pose, i: number): CSSProperties {
  return {
    left: px(p.x),
    top: px(p.y),
    width: px(p.w),
    height: px(p.h),
    transitionDelay: `${i * 55}ms`,
  }
}

export default function QuickLayoutScene({ theme }: { theme: 'light' | 'dark' }) {
  const { t } = useTranslation('workspace')
  const { figures: scene, letterPx } = useMemo(() => buildScene(), [])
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
        <div className="hint-work" data-ql-scene data-state={s.tidy ? 'tidy' : 'messy'}>
          <div className="hint-page" style={{ left: SCENE_PAPER.x, top: SCENE_PAPER.y, width: SCENE_PAPER.w, height: SCENE_PAPER.h }} />
          {scene.map((f, i) => (
            <div key={f.id} className="ql-fig" data-ql-item={f.id} style={boxStyle(s.tidy ? f.tidy : f.messy, i)}>
              <img className="ql-img" src={url(f.messyFile)} alt="" draggable={false} style={{ opacity: s.tidy ? 0 : 1, transitionDelay: `${60 + i * 55}ms` }} />
              <img className="ql-img" src={url(f.tidyFile)} alt="" draggable={false} style={{ opacity: s.tidy ? 1 : 0, transitionDelay: `${220 + i * 55}ms` }} data-ql-tidy data-late />
            </div>
          ))}
          {scene.map((f, i) => (
            <span key={f.id} className="ql-letter" data-show={s.tidy || undefined} style={{ left: px(f.letter.x), top: px(f.letter.y), fontSize: px(letterPx), transitionDelay: s.tidy ? `${470 + i * 60}ms` : '0ms' }}>
              ({LETTERS[i]})
            </span>
          ))}
          <div className="ql-btn" data-target="ql-btn" data-pressed={s.pressed || undefined}>
            <LayoutGrid size={ICON_SIZE.sm} />
            {t('quickLayout.previewTitle')}
          </div>
        </div>
      )}
    </Stage>
  )
}
