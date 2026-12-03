/**
 * 助手站右侧（ADR 0229）：连接自己的 AI 之后能做的事，排成几行气泡，各行沿水平方向缓慢匀速移动、无缝循环，相邻两行方向相反、速度略不同。
 * 每个气泡一枚小图标 + 一句短话：能力名（`skill`）或一句用户会说的指令（`ask`）。只讲产品里真有、连上自己的 AI 就能用的能力
 * （清单与依据见 `BUBBLES` 的注释）；数据相关的几条只在「从数据到图」开着时出。
 *
 * 动效：每行的轨道放两份同样的气泡，`transform: translateX` 从 0 匀速走到 -50%，正好接上（无缝）；时长按这一行的实际宽度算，
 * 各行速度一致量级、略有差别。鼠标停在某一行上这一行停住；「减少动态效果」下不动，各行错开一点排成矩阵。
 * 两侧用遮罩渐隐收口（跟着底下的渐变底色走，不另画一层底色）。
 */
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { BookOpen, ChartLine, Layers, Lightbulb, ListChecks, MessageSquare, Shapes, Sparkles, Spline, Type, Wrench } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { prefersReducedMotion } from '@/lib/motion'
import { assistantBubblesOf, bubbleRows, type AssistantBubble } from './storyModel'

type Bubble = AssistantBubble & { icon: ReactNode }

const I = (C: typeof Sparkles) => <C size={ICON_SIZE.sm} aria-hidden />

/**
 * 气泡清单（顺序即轮流分行的顺序：能力与指令交错）。文案在 `onboarding.story.assistant.bubble.<id>`。
 * 每一条都核过：应用内可达、用连接的 AI 做、不在付费键后面、没有默认关闭的实验开关（依据逐条写在右边）。
 * 不列：参考图复刻 / 发送审阅 / 机理图工具（只在外部 Agent 插件里）、批注重改与一键排版（高级版）、
 * 问题面板的一键修复与备选图（不调模型）。
 */
export const BUBBLES: readonly Bubble[] = [
  { id: 'data', kind: 'skill', requires: 'data_figure', icon: I(ChartLine) }, // 数据出图：AI 读表 + 配方出图（ai_data_roles.py、DataPanel.tsx）
  { id: 'askLegend', kind: 'ask', icon: I(MessageSquare) }, // manifest.py 图例 loc；助手输入框占位示例（ai.json panel.placeholder）
  { id: 'env', kind: 'skill', icon: I(Wrench) }, // 脚本报错交给 AI 修（PreparationCard.tsx、/api/ai/fix，ADR 0148 / 0221）
  { id: 'askWeight', kind: 'ask', icon: I(MessageSquare) }, // 坐标轴标题 weight（onboardingstage.EXAMPLES 同一处）
  { id: 'review', kind: 'skill', icon: I(ListChecks) }, // 审阅意见「交给 Agent 修改」（useReviewPill.ts、ADR 0206 §二，免费）
  { id: 'askTicks', kind: 'ask', icon: I(MessageSquare) }, // manifest.py 刻度 direction、grid_visible
  { id: 'understand', kind: 'skill', requires: 'data_figure', icon: I(Sparkles) }, // 读懂数据表各列（ai_data_roles.py）
  { id: 'askFont', kind: 'ask', icon: I(MessageSquare) }, // manifest.py fontsize；助手 chip unifyAxisFont
  { id: 'suggest', kind: 'skill', icon: I(Lightbulb) }, // 问建议得待办卡（ADR 0214，SuggestionCard.tsx）
  { id: 'askPalette', kind: 'ask', icon: I(MessageSquare) }, // 助手 chip distinguishablePalette；color
  { id: 'packages', kind: 'skill', icon: I(Wrench) }, // 缺依赖查询并安装（ADR 0221 §三，先征得同意）
  { id: 'askColormap', kind: 'ask', icon: I(MessageSquare) }, // manifest.py cmap / vmin / vmax
  { id: 'rEnv', kind: 'skill', icon: I(Wrench) }, // 修 R 运行环境（/api/ai/fix/r，ADR 0221 / 0224）
  { id: 'askLegendCols', kind: 'ask', icon: I(MessageSquare) }, // manifest_fields.py ncol、manifest.py frameon
  { id: 'edit', kind: 'skill', icon: I(Type) }, // 改图助手一句话改图（changeplan.py、ADR 0206）
  { id: 'askAdvice', kind: 'ask', icon: I(MessageSquare) }, // 问建议（ADR 0214）
  { id: 'journal', kind: 'skill', icon: I(BookOpen) }, // 对照期刊规范修改（changeplan.py _STANDARD_RULES）
  { id: 'askArrow', kind: 'ask', icon: I(MessageSquare) }, // 改在画布上加（ChangePlanCard.tsx canvasAnnotate、vectoredit.py）
  { id: 'annotate', kind: 'skill', icon: I(Spline) }, // 在图上加箭头与标注（vectoredit.py add，ADR 0212）
  { id: 'askLineWidth', kind: 'ask', icon: I(MessageSquare) }, // 选中画布对象改线宽（ai.json panel.vectorEmptyHint）
  { id: 'roles', kind: 'skill', requires: 'data_figure', icon: I(Layers) }, // 自动选横纵轴与分组（DataPanel.tsx suggest.apply）
  { id: 'convert', kind: 'skill', icon: I(Shapes) }, // R、MATLAB 脚本转 Matplotlib（ADR 0143 修订，ai_convert.py）
]

/**
 * 几行：按窗口高度定（矮窗少一行），但每行至少五条不同的气泡——一行要比右侧可见宽度长，同一句话才不会在同一屏里出现两次
 */
function rowsFor(height: number, count: number): number {
  return Math.max(3, Math.min(Math.round((height - 300) / 80), Math.floor(count / 5)))
}
function useWindowHeight(): number {
  const [h, setH] = useState(() => (typeof window === 'undefined' ? 860 : window.innerHeight))
  useEffect(() => {
    const on = () => setH(window.innerHeight)
    window.addEventListener('resize', on)
    return () => window.removeEventListener('resize', on)
  }, [])
  return h
}

/** 匀速：每秒走多少像素（一圈几十秒） */
const SPEED = 22
/** 相邻几行的速度略有差别 */
const ROW_PACE = [1, 0.82, 1.12, 0.9, 1.05, 0.86, 1.08]

export function AssistantBubbles({ dataFigure }: { dataFigure: boolean }) {
  const items = assistantBubblesOf(BUBBLES, { data_figure: dataFigure })
  const rows = bubbleRows(items, rowsFor(useWindowHeight(), items.length))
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
  const { i18n } = useTranslation()
  useLayoutEffect(() => {
    const el = track.current
    if (!el) return
    const measure = () => setHalf(el.scrollWidth / 2)
    measure()
    const fonts = typeof document !== 'undefined' ? document.fonts : undefined
    fonts?.addEventListener?.('loadingdone', measure)
    return () => fonts?.removeEventListener?.('loadingdone', measure)
  }, [i18n.language, row])
  const reverse = index % 2 === 1
  const pace = ROW_PACE[index % ROW_PACE.length]!
  const style = {
    '--bubble-duration': `${half > 0 ? Math.round(half / (SPEED * pace)) : 60}s`,
    // 静止时各行错开一点，排成错落的矩阵
    '--bubble-offset': `${-((index * 37) % 120)}px`,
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
