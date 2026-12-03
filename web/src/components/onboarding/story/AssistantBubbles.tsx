/**
 * 助手站右侧（ADR 0229）：连接自己的 AI 之后能做的事，排成六行（矮窗五行）气泡，各行沿水平方向缓慢匀速移动、无缝循环。
 *
 * 景深：中间两行最大最实、外两行略小略淡、最外两行最小最淡（只用尺寸、不透明度与投影衰减，不加模糊）；速度随层走，中间略快、
 * 外层更慢，相邻两行方向相反，各行周期互不成整数倍。两类气泡：能力（`skill`）是更轻更透的卡、带图标；指令（`ask`）是暖白实卡、
 * 只靠引号区分。整块的光学中心对齐左栏「标题 + 连接区」的中心。
 *
 * 动效用 requestAnimationFrame 逐帧推位移（不用 CSS 动画）：悬停某一行时这一行约 280ms 内缓缓停住、移开再缓缓起步，
 * CSS 动画只能急停。每行的轨道放两份同样的气泡，位移按一份的宽度取模，接缝无缝。
 * 「减少动态效果」：不流动，每行居中放两三个完整的气泡、相邻行错开，不出现被切开的字。
 */
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowUpRight,
  ArrowUpToLine,
  BookOpen,
  CaseSensitive,
  ChartScatter,
  Download,
  Eye,
  FileCodeCorner,
  Layers,
  LayoutList,
  Lightbulb,
  MousePointerClick,
  Paintbrush,
  Paperclip,
  RefreshCw,
  Ruler,
  Settings,
} from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { prefersReducedMotion } from '@/lib/motion'
import { StoryGlyph } from './StoryIcons'
import { assistantBubblesOf, type AssistantBubble } from './storyModel'

type Bubble = AssistantBubble & { icon?: ReactNode }

const I = (C: typeof Eye) => <C size={ICON_SIZE.sm} aria-hidden />
/** 引导自己的四枚图标（助手站原先「四件事」那一套），用在用户点名的四条上 */
const G = (kind: 'task-data' | 'task-env' | 'task-review' | 'task-edit') => <StoryGlyph kind={kind} size="task-compact" />

/**
 * 六行气泡（文案在 `onboarding.story.assistant.bubble.<id>`；负责人 12-03 定稿的清单再补到 30 条）。同一行里能力与指令交错；
 * 用户点名的四件（分析数据并出图、脚本报错时交给 AI 修复、按审阅意见修改、按一句话改图）各在中间四行打头。
 * 数据相关的四条分在四行里，「从数据到图」关着时各行最多少一条。能力的图标一屏内不重复；指令不带图标。
 * 每条都核过：应用内可达、用连接的 AI 做、不在付费键后面、没有默认关闭的实验开关（依据写在右边）。
 * 不列：参考图复刻 / 发送审阅（只在外部 Agent 插件里）、投稿核对 / 批注再改 / 一键排版 / 托管 AI（高级版）、
 * 让 AI 整理数据（默认关）、一键回滚（不是 AI 做的事）。
 */
export const BUBBLE_ROWS: readonly (readonly Bubble[])[] = [
  [
    { id: 'ticksGrid', kind: 'skill', icon: I(Ruler) }, // manifest.py 刻度 direction / major_step、grid_visible
    { id: 'askLineWidth', kind: 'ask' }, // manifest_fields.py linewidth
    { id: 'header', kind: 'skill', requires: 'data_figure', icon: I(ArrowUpToLine) }, // ai_data_roles.py header_rows
    { id: 'selectThen', kind: 'skill', icon: I(MousePointerClick) }, // AiPanel.tsx 作用范围 element / axes / figure
    { id: 'askYTitle', kind: 'ask' }, // manifest.py text；changeplan.py mathtext 约定
  ],
  [
    { id: 'data', kind: 'skill', requires: 'data_figure', icon: G('task-data') }, // ai_data_roles.py、DataPanel.tsx
    { id: 'askLegend', kind: 'ask' }, // manifest.py 图例 loc；助手输入框占位示例
    { id: 'plan', kind: 'skill', icon: I(Eye) }, // ChangePlanCard.tsx，ADR 0206
    { id: 'palette', kind: 'skill', icon: I(Paintbrush) }, // 助手快捷项 distinguishablePalette
    { id: 'askTicks', kind: 'ask' }, // manifest.py 刻度 direction
  ],
  [
    { id: 'fix', kind: 'skill', icon: G('task-env') }, // PreparationCard.tsx「使用你的 AI 来修复」、/api/ai/fix，ADR 0148 / 0221
    { id: 'askLegendCols', kind: 'ask' }, // manifest_fields.py ncol、manifest.py frameon
    { id: 'understand', kind: 'skill', requires: 'data_figure', icon: I(LayoutList) }, // ai_data_roles.py
    { id: 'packages', kind: 'skill', icon: I(Download) }, // ADR 0221 §三，先征得同意
    { id: 'askAdvice', kind: 'ask' }, // ADR 0214
  ],
  [
    { id: 'review', kind: 'skill', icon: G('task-review') }, // useReviewPill.ts「交给 Agent 修改」，ADR 0206 §二
    { id: 'journal', kind: 'skill', icon: I(BookOpen) }, // changeplan.py _STANDARD_RULES
    { id: 'askFont', kind: 'ask' }, // manifest.py fontsize；助手快捷项 unifyAxisFont
    { id: 'unify', kind: 'skill', icon: I(CaseSensitive) }, // 助手快捷项 unifyFont / unifyLineWidth
    { id: 'legendOverlap', kind: 'skill', icon: I(Layers) }, // 助手快捷项 fixLegendOverlap；changeplan.py _FACTS_RULES
  ],
  [
    { id: 'edit', kind: 'skill', icon: G('task-edit') }, // 改图助手（changeplan.py，ADR 0206）
    { id: 'suggest', kind: 'skill', icon: I(Lightbulb) }, // ADR 0214，SuggestionCard.tsx
    { id: 'askArrow', kind: 'ask' }, // ChangePlanCard.tsx「改在画布上加」、vectoredit.py
    { id: 'annotate', kind: 'skill', icon: I(ArrowUpRight) }, // vectoredit.py add，ADR 0212
    { id: 'roles', kind: 'skill', requires: 'data_figure', icon: I(ChartScatter) }, // DataPanel.tsx suggest.apply
  ],
  [
    { id: 'rEnv', kind: 'skill', icon: I(Settings) }, // /api/ai/fix/r，ADR 0221 / 0224
    { id: 'python', kind: 'skill', icon: I(RefreshCw) }, // ADR 0148 remedy change_python；aiFix.adoptCandidate
    { id: 'askColormap', kind: 'ask' }, // manifest.py cmap
    { id: 'convert', kind: 'skill', icon: I(FileCodeCorner) }, // ai_convert.py，ADR 0143 修订
    { id: 'attach', kind: 'skill', icon: I(Paperclip) }, // ADR 0175，助手输入框附件（图片要求模型能看图）
  ],
]

/** 三层景深：0 = 中间、1 = 次外、2 = 最外 */
type Depth = 0 | 1 | 2
/** 各层每秒走多少像素：中间略快、外层更慢；取互不成整数倍的数，几行不会同时回到起点 */
const SPEED: Record<Depth, number> = { 0: 23.3, 1: 17.9, 2: 13.1 }
/** 同一层的两行再错开一点（两行宽度本就不同，周期更不会对齐） */
const ROW_NUDGE = [1, 0.93, 1.07, 0.96, 1.04, 0.91]
/** 悬停停住 / 移开起步的时间常数（约 280ms 内到位） */
const EASE_MS = 90
/** 同一行两个气泡之间的间距（与 story.css 的 .story-bubble-half 一致） */
const GAP = 15

/**
 * 六行（窗高 ≥ 760）或五行：五行时去掉最上面那一行（没有用户点名的那一条），它的几条依次并到其余各行的末尾
 * （各行打头的那一条不变）
 */
function rowsFor(tall: boolean, rows: readonly (readonly Bubble[])[]): Bubble[][] {
  if (tall) return rows.map((r) => [...r])
  const out = rows.slice(1).map((r) => [...r])
  rows[0]!.forEach((b, i) => out[i % out.length]!.push(b))
  return out
}
/**
 * 第 i 行（共 n 行）在第几层。六行：中间两行最实、外两行略淡、最外两行最淡。五行（矮窗）：中间三行最实、上下两行略淡——
 * 用户点名的四件在其中四行打头，不让哪一条落到最淡的那一层
 */
function depthOf(i: number, n: number): Depth {
  if (n === 5) return i === 0 || i === 4 ? 1 : 0
  const d = Math.abs(i - (n - 1) / 2)
  return d < 1 ? 0 : d < 2 ? 1 : 2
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

/** 左栏「标题 + 连接区」的竖直中心（相对右侧这块的顶边）：整块矩阵的光学中心对齐它；量不到 = null（居中） */
function useLeftAnchor(host: React.RefObject<HTMLDivElement | null>, height: number): number | null {
  const [y, setY] = useState<number | null>(null)
  useLayoutEffect(() => {
    const measure = () => {
      const box = host.current?.getBoundingClientRect()
      const top = document.querySelector('[data-story-step] h1')?.getBoundingClientRect()
      const bottom = document.querySelector('[data-story-connect]')?.getBoundingClientRect()
      if (!box || !top || !bottom || box.height === 0) return setY(null)
      setY((top.top + bottom.bottom) / 2 - box.top)
    }
    measure()
    // 左栏进场有一小段位移动画：落定后再量一次
    const id = window.setTimeout(measure, 400)
    return () => window.clearTimeout(id)
  }, [host, height])
  return y
}

export function AssistantBubbles({ dataFigure }: { dataFigure: boolean }) {
  const height = useWindowHeight()
  const rows = rowsFor(height >= 760, BUBBLE_ROWS).map((row) => assistantBubblesOf(row, { data_figure: dataFigure }))
  const still = prefersReducedMotion()
  const host = useRef<HTMLDivElement>(null)
  const anchor = useLeftAnchor(host, height)
  return (
    <div ref={host} data-story-bubbles="" data-still={still || undefined} className="story-bubbles absolute inset-0 overflow-hidden">
      {/* 这一站自己的底：浅色保持暖纸色、深色沉下去（只盖在右侧这一站，舞台本身的底不动） */}
      <div aria-hidden className="story-bubbles-bg absolute inset-0 animate-fade-in" />
      <div
        data-story-bubble-field=""
        className="story-bubble-field absolute inset-x-0 flex flex-col"
        // 光学中心对齐左栏：整块按自身一半高度上移（story.css 里 translateY(-50%)），锚点量不到时按右侧居中
        style={{ top: anchor ?? '50%' }}
      >
        {rows.map((row, i) => (
          <BubbleRow key={i} row={row} index={i} depth={depthOf(i, rows.length)} still={still} />
        ))}
      </div>
    </div>
  )
}

function BubbleRow({ row, index, depth, still }: { row: readonly Bubble[]; index: number; depth: Depth; still: boolean }) {
  const { t, i18n } = useTranslation('dialogs')
  const box = useRef<HTMLDivElement>(null)
  const track = useRef<HTMLDivElement>(null)
  const hovered = useRef(false)
  // 静止时这一行能完整放下几条（居中、不切字）；先按全部挂上，量过再收
  const [fit, setFit] = useState(row.length)
  const reverse = index % 2 === 1

  useLayoutEffect(() => {
    if (!still) return
    const el = box.current
    const tr = track.current
    if (!el || !tr) return
    // 可用宽度：两侧渐隐各占的那一段不放字
    const edge = Math.min(160, Math.max(72, el.clientWidth * 0.18))
    const room = el.clientWidth - 2 * edge
    let w = 0
    let n = 0
    for (const it of tr.querySelectorAll<HTMLElement>('[data-story-bubble]')) {
      const next = w + (n > 0 ? GAP : 0) + it.offsetWidth
      if (next > room) break
      w = next
      n++
    }
    setFit(Math.max(1, Math.min(3, n)))
  }, [still, row, i18n.language])

  // 逐帧推位移：速度朝目标（悬停 = 0）指数趋近，约 280ms 内到位；按一份的宽度取模，接缝无缝
  useEffect(() => {
    if (still) return
    const tr = track.current
    const el = box.current
    if (!tr || !el) return
    const base = SPEED[depth] * ROW_NUDGE[index % ROW_NUDGE.length]!
    let half = tr.scrollWidth / 2
    // 起始相位：打头那一条一进站就在可见处（往左走的行放得靠右些，停留得久；往右走的行靠左）
    const view = el.clientWidth
    const start = view * (reverse ? 0.16 + 0.03 * index : 0.3 + 0.03 * index)
    let x = start - half
    let v = base
    let last = performance.now()
    let raf = 0
    const tick = (now: number) => {
      const dt = Math.min(64, now - last)
      last = now
      half = tr.scrollWidth / 2 || half
      const target = hovered.current ? 0 : base
      v += (target - v) * (1 - Math.exp(-dt / EASE_MS))
      x += ((reverse ? 1 : -1) * v * dt) / 1000
      if (half > 0) {
        while (x <= -half) x += half
        while (x > 0) x -= half
      }
      tr.style.transform = `translate3d(${x.toFixed(2)}px, 0, 0)`
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [still, depth, index, reverse, row, i18n.language])

  const bubbles = (list: readonly Bubble[], copy: number) =>
    list.map((b, k) => (
      <span key={`${b.id}-${copy}-${k}`} data-story-bubble={b.id} data-kind={b.kind} className="story-bubble" aria-hidden={copy > 0 || undefined}>
        {b.icon && <span className="story-bubble-icon">{b.icon}</span>}
        <span className="whitespace-nowrap">{b.kind === 'ask' ? <Quoted text={t(`onboarding.story.assistant.bubble.${b.id}`)} /> : t(`onboarding.story.assistant.bubble.${b.id}`)}</span>
      </span>
    ))
  // 静止时相邻两行左右错开一点
  const style = { '--bubble-stagger': `${index % 2 === 0 ? -28 : 28}px` } as CSSProperties
  return (
    <div
      ref={box}
      data-story-bubble-row={index}
      data-depth={depth}
      className="story-bubble-row"
      style={style}
      onPointerEnter={() => (hovered.current = true)}
      onPointerLeave={() => (hovered.current = false)}
    >
      {still ? (
        <div ref={track} className="story-bubble-track is-still">
          {bubbles(row.slice(0, fit), 0)}
        </div>
      ) : (
        <div ref={track} className="story-bubble-track">
          {/* 一份里这一行的气泡放两遍（一份要比可见宽度长），再整份放两份接缝；只有第一遍给读屏 */}
          <div className="story-bubble-half">
            {bubbles(row, 0)}
            {bubbles(row, 1)}
          </div>
          <div className="story-bubble-half" aria-hidden>
            {bubbles(row, 2)}
            {bubbles(row, 3)}
          </div>
        </div>
      )}
    </div>
  )
}

/** 指令气泡的引号（文案首尾各一个字符：「」或 “”）淡一档的暖色，句子本身照常 */
function Quoted({ text }: { text: string }) {
  if (text.length < 3) return <>{text}</>
  return (
    <>
      <span className="story-bubble-quote">{text[0]}</span>
      {text.slice(1, -1)}
      <span className="story-bubble-quote">{text.at(-1)}</span>
    </>
  )
}
