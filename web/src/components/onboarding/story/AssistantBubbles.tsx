/**
 * 助手站右侧（ADR 0229）：连接自己的 AI 之后能做的事，排成几行气泡，各行沿水平方向缓慢匀速移动、无缝循环，相邻两行方向相反、速度略不同。
 * 每个气泡一枚小图标 + 一句短话：能力名（`skill`）或一句用户会说的指令（`ask`）。只讲产品里真有、连上自己的 AI 就能用的能力
 * （清单与依据见 `BUBBLES` 的注释）；数据相关的几条只在「从数据到图」开着时出。
 *
 * 动效：每行的轨道放两份同样的气泡，`transform: translateX` 从 0 匀速走到 -50%，正好接上（无缝）；时长按这一行的实际宽度算，
 * 各行速度一致量级、略有差别。鼠标停在某一行上这一行停住；「减少动态效果」下不动，各行错开一点排成矩阵。
 * 两侧用遮罩渐隐收口（跟着底下的渐变底色走，不另画一层底色）。
 */
import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { BookOpen, ChartLine, Eye, FileCodeCorner, Layers, Lightbulb, MessageSquare, Pipette, RotateCcw, Sparkles, Spline, Type, Wrench } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { prefersReducedMotion } from '@/lib/motion'
import { StoryGlyph } from './StoryIcons'
import { assistantBubblesOf, type AssistantBubble } from './storyModel'

type Bubble = AssistantBubble & { icon: ReactNode }

const I = (C: typeof Sparkles) => <C size={ICON_SIZE.sm} aria-hidden />
/** 引导自己的四枚图标（助手站原先「四件事」那一套），小一号用在用户点名的四条上 */
const G = (kind: 'task-data' | 'task-env' | 'task-review' | 'task-edit') => <StoryGlyph kind={kind} size="task-compact" />
const ASK = I(MessageSquare)

/**
 * 气泡排布（负责人 12-03 定稿的清单，文案在 `onboarding.story.assistant.bubble.<id>`）：四行，能力与指令交错；
 * 用户点名的四件（分析数据并出图、脚本报错时自动修复、按审阅意见修改、按一句话改图）各在一行的最前面。
 * 数据相关的三条分在不同行，「从数据到图」关着时各行只少一条。
 * 依据（下级代理调研、逐条核过：应用内可达、用连接的 AI、不在付费键后面、没有默认关闭的实验开关）写在每条右边。
 * 不列：参考图复刻 / 发送审阅（只在外部 Agent 插件里）、投稿核对 / 批注再改 / 一键排版 / 托管 AI（高级版）、让 AI 整理数据（默认关）。
 */
export const BUBBLE_ROWS: readonly (readonly Bubble[])[] = [
  [
    { id: 'data', kind: 'skill', requires: 'data_figure', icon: G('task-data') }, // ai_data_roles.py、DataPanel.tsx
    { id: 'askLegend', kind: 'ask', icon: ASK }, // manifest.py 图例 loc；助手输入框占位示例
    { id: 'plan', kind: 'skill', icon: I(Eye) }, // ChangePlanCard.tsx，ADR 0206（先出方案再应用）
    { id: 'askTicks', kind: 'ask', icon: ASK }, // manifest.py 刻度 direction
    { id: 'palette', kind: 'skill', icon: I(Pipette) }, // 助手快捷项 distinguishablePalette（AiPanel.tsx）
    { id: 'rollback', kind: 'skill', icon: I(RotateCcw) }, // ai.json panel.revert「回滚此次修改」、卡片撤销
  ],
  [
    { id: 'fix', kind: 'skill', icon: G('task-env') }, // PreparationCard.tsx「使用你的 AI 来修复」、/api/ai/fix，ADR 0148 / 0221
    { id: 'askLegendCols', kind: 'ask', icon: ASK }, // manifest_fields.py ncol、manifest.py frameon
    { id: 'understand', kind: 'skill', requires: 'data_figure', icon: I(Sparkles) }, // ai_data_roles.py
    { id: 'packages', kind: 'skill', icon: I(Wrench) }, // ADR 0221 §三，先征得同意
    { id: 'askAdvice', kind: 'ask', icon: ASK }, // ADR 0214
    { id: 'rEnv', kind: 'skill', icon: I(Wrench) }, // /api/ai/fix/r，ADR 0221 / 0224
  ],
  [
    { id: 'review', kind: 'skill', icon: G('task-review') }, // useReviewPill.ts「交给 Agent 修改」，ADR 0206 §二
    { id: 'askFont', kind: 'ask', icon: ASK }, // manifest.py fontsize；助手快捷项 unifyAxisFont
    { id: 'journal', kind: 'skill', icon: I(BookOpen) }, // changeplan.py _STANDARD_RULES
    { id: 'legendOverlap', kind: 'skill', icon: I(Layers) }, // 助手快捷项 fixLegendOverlap；changeplan.py _FACTS_RULES
    { id: 'askArrow', kind: 'ask', icon: ASK }, // ChangePlanCard.tsx「改在画布上加」、vectoredit.py
    { id: 'roles', kind: 'skill', requires: 'data_figure', icon: I(ChartLine) }, // DataPanel.tsx suggest.apply
  ],
  [
    { id: 'edit', kind: 'skill', icon: G('task-edit') }, // 改图助手（changeplan.py，ADR 0206）
    { id: 'askColormap', kind: 'ask', icon: ASK }, // manifest.py cmap
    { id: 'suggest', kind: 'skill', icon: I(Lightbulb) }, // ADR 0214，SuggestionCard.tsx
    { id: 'unify', kind: 'skill', icon: I(Type) }, // 助手快捷项 unifyFont / unifyLineWidth
    { id: 'annotate', kind: 'skill', icon: I(Spline) }, // vectoredit.py add，ADR 0212
    { id: 'convert', kind: 'skill', icon: I(FileCodeCorner) }, // ai_convert.py，ADR 0143 修订
  ],
]

/** 匀速：每秒走多少像素（一圈几十秒） */
const SPEED = 22
/** 相邻几行的速度略有差别 */
const ROW_PACE = [1, 0.82, 1.12, 0.9, 1.05, 0.86, 1.08]

export function AssistantBubbles({ dataFigure }: { dataFigure: boolean }) {
  const rows = BUBBLE_ROWS.map((row) => assistantBubblesOf(row, { data_figure: dataFigure }))
  const still = prefersReducedMotion()
  return (
    <div
      data-story-bubbles=""
      data-still={still || undefined}
      className="story-bubbles absolute inset-0 flex flex-col justify-center gap-[18px] overflow-hidden py-10 [@media(max-height:720px)]:gap-3"
    >
      {rows.map((row, i) => (
        <BubbleRow key={i} row={row} index={i} still={still} />
      ))}
    </div>
  )
}

function BubbleRow({ row, index, still }: { row: readonly Bubble[]; index: number; still: boolean }) {
  const { t } = useTranslation('dialogs')
  const track = useRef<HTMLDivElement>(null)
  // 一份气泡的宽度（轨道上放了两份）：时长 = 宽度 / 速度，语言一换、字体一载入宽度就变，重量
  const [half, setHalf] = useState(0)
  // 这一行露出来的宽度：起始相位按它定，让每行打头的那一条（用户点名的四件在各行最前）一进站就在可见处
  const [view, setView] = useState(0)
  const { i18n } = useTranslation()
  useLayoutEffect(() => {
    const el = track.current
    if (!el) return
    const measure = () => {
      setHalf(el.scrollWidth / 2)
      setView(el.parentElement?.clientWidth ?? 0)
    }
    measure()
    const fonts = typeof document !== 'undefined' ? document.fonts : undefined
    fonts?.addEventListener?.('loadingdone', measure)
    return () => fonts?.removeEventListener?.('loadingdone', measure)
  }, [i18n.language, row])
  const reverse = index % 2 === 1
  const pace = ROW_PACE[index % ROW_PACE.length]!
  const duration = half > 0 ? Math.round(half / (SPEED * pace)) : 60
  // 打头那一条（第二份的第一个）一开始落在离左缘多远：往左走的行放得靠右一些（走得出去之前停留得久），往右走的行靠左；
  // 静止时同样按这个位置错开，排成错落的矩阵
  const start = view > 0 ? Math.round(view * (reverse ? 0.1 + 0.04 * index : 0.32 + 0.04 * index)) : 0
  // 位移 = start - half 时打头那一条在 start 处：往左走（0 → -half）是走了 (half - start) 那一刻，往右走（-half → 0）是走了 start 那一刻
  const phase = half > 0 ? (reverse ? start / half : (half - start) / half) : 0
  const style = {
    '--bubble-duration': `${duration}s`,
    '--bubble-delay': `${-(phase * duration).toFixed(2)}s`,
    '--bubble-offset': `${start - half}px`,
  } as CSSProperties
  // 一份里这一行的气泡放两遍：一份的宽度要大于右侧可见宽度，接缝才不会露出空白
  const one = [...row, ...row].map((b, k) => (
    <span key={`${b.id}-${k}`} data-story-bubble={b.id} data-kind={b.kind} className="story-bubble" aria-hidden={k >= row.length || undefined}>
      <span className="story-bubble-icon">{b.icon}</span>
      <span className="whitespace-nowrap">{t(`onboarding.story.assistant.bubble.${b.id}`)}</span>
    </span>
  ))
  return (
    <div data-story-bubble-row={index} className="story-bubble-row">
      <div ref={track} data-reverse={reverse || undefined} className={still ? 'story-bubble-track is-still' : 'story-bubble-track'} style={style}>
        <div className="story-bubble-half">{one}</div>
        {/* 第二份只为接缝：读屏不念两遍 */}
        <div className="story-bubble-half" aria-hidden>
          {one}
        </div>
      </div>
    </div>
  )
}
