/**
 * 助手站右侧（ADR 0229）：连接自己的 AI 之后能做的事，排成一面气泡墙，各行沿水平方向匀速流动、无缝循环。这一站不需要交互，
 * 只做展示（用户 12-03：「这一页不需要做什么交互，主要就是要把视觉展示做精致」）。
 *
 * 动效只用 CSS：每行一条轨道、内容放两份，`translate3d` 的 linear infinite 关键帧，只在合成层上跑；位移量 = 一份内容的
 * 精确宽度（含间距），挂上时量一次（之后只在窗口尺寸、语言、字体变化时重量），不逐帧读写布局。
 * 以前那版「一抽一抽」：位移由 requestAnimationFrame 在主线程逐帧写 transform，每帧还读一次 scrollWidth（强制同步布局）；
 * 同一个主线程上还跑着淡出了的舞台 iframe（同源、照常渲染与轮询），主线程一忙，那一帧位移就迟到、下一帧补一大步。
 * 合成层上的 CSS 动画不受主线程忙闲影响。
 *
 * 两种方案（`wall`）：`tilt` = 透视斜面墙（整面绕 X / Z 轴轻微倾斜，近大远小、四边渐隐，铺满右侧大半）；`flat` = 平面墙
 * （六行、三层景深）。两者共用同一套材质、柔光与强调气泡。用户点名的四件做成大一号的强调气泡，分散在墙面中部。
 * 进站时各行依次从流动方向滑入淡入（约 700ms），之后匀速流动。「减少动态效果」：不流动、不倾斜，每行居中放两三个完整的气泡。
 */
import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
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

export type BubbleWall = 'flat' | 'tilt'
type Bubble = AssistantBubble & { icon?: ReactNode; emph?: boolean }

const I = (C: typeof Eye) => <C size={ICON_SIZE.sm} aria-hidden />
/** 引导自己的四枚图标（助手站原先「四件事」那一套），用在用户点名的四条（强调气泡）上 */
const G = (kind: 'task-data' | 'task-env' | 'task-review' | 'task-edit') => <StoryGlyph kind={kind} size="task" />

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
    { id: 'data', kind: 'skill', requires: 'data_figure', emph: true, icon: G('task-data') }, // ai_data_roles.py、DataPanel.tsx
    { id: 'askLegend', kind: 'ask' }, // manifest.py 图例 loc；助手输入框占位示例
    { id: 'plan', kind: 'skill', icon: I(Eye) }, // ChangePlanCard.tsx，ADR 0206
    { id: 'palette', kind: 'skill', icon: I(Paintbrush) }, // 助手快捷项 distinguishablePalette
    { id: 'askTicks', kind: 'ask' }, // manifest.py 刻度 direction
  ],
  [
    { id: 'fix', kind: 'skill', emph: true, icon: G('task-env') }, // PreparationCard.tsx「使用你的 AI 来修复」、/api/ai/fix，ADR 0148 / 0221
    { id: 'askLegendCols', kind: 'ask' }, // manifest_fields.py ncol、manifest.py frameon
    { id: 'understand', kind: 'skill', requires: 'data_figure', icon: I(LayoutList) }, // ai_data_roles.py
    { id: 'packages', kind: 'skill', icon: I(Download) }, // ADR 0221 §三，先征得同意
    { id: 'askAdvice', kind: 'ask' }, // ADR 0214
  ],
  [
    { id: 'review', kind: 'skill', emph: true, icon: G('task-review') }, // useReviewPill.ts「交给 Agent 修改」，ADR 0206 §二
    { id: 'journal', kind: 'skill', icon: I(BookOpen) }, // changeplan.py _STANDARD_RULES
    { id: 'askFont', kind: 'ask' }, // manifest.py fontsize；助手快捷项 unifyAxisFont
    { id: 'unify', kind: 'skill', icon: I(CaseSensitive) }, // 助手快捷项 unifyFont / unifyLineWidth
    { id: 'legendOverlap', kind: 'skill', icon: I(Layers) }, // 助手快捷项 fixLegendOverlap；changeplan.py _FACTS_RULES
  ],
  [
    { id: 'edit', kind: 'skill', emph: true, icon: G('task-edit') }, // 改图助手（changeplan.py，ADR 0206）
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


/** 三层景深（平面墙）：0 = 中间、1 = 次外、2 = 最外 */
type Depth = 0 | 1 | 2
/** 各层每秒走多少像素：中间略快、外层更慢；取互不成整数倍的数 */
const SPEED: Record<Depth, number> = { 0: 23.3, 1: 17.9, 2: 13.1 }
const ROW_NUDGE = [1, 0.93, 1.07, 0.96, 1.04, 0.91, 1.02, 0.95, 1.09, 0.89, 1.05]

/** 平面墙：六行（窗高 ≥ 760）或五行（去掉最上面那一行，它的几条依次并到其余各行末尾） */
function flatRows(tall: boolean): Bubble[][] {
  if (tall) return BUBBLE_ROWS.map((r) => [...r])
  const out = BUBBLE_ROWS.slice(1).map((r) => [...r])
  BUBBLE_ROWS[0]!.forEach((b, i) => out[i % out.length]!.push(b))
  return out
}
/** 平面墙第 i 行（共 n 行）在第几层；五行时中间三行最实、上下两行略淡（点名的四件不落到最淡那层） */
function depthOf(i: number, n: number): Depth {
  if (n === 5) return i === 0 || i === 4 ? 1 : 0
  const d = Math.abs(i - (n - 1) / 2)
  return d < 1 ? 0 : d < 2 ? 1 : 2
}

/** 斜面墙的行数与每行条数：墙面比右侧大一圈（倾斜后四边都要出画），每行八条不同的 */
const TILT_ROWS = 11
const TILT_PER_ROW = 8
/**
 * 斜面墙：全部气泡按顺序轮换铺进每一行（第 r 行从第 7r 条起取八条，同一行里不重复，相邻行错开）；
 * 点名的四件各放在中部四行的打头，其余行里不再出现，免得强调气泡在墙上到处都是
 */
function tiltRows(): Bubble[][] {
  const all = BUBBLE_ROWS.flat()
  const emph = all.filter((b) => b.emph)
  const rest = all.filter((b) => !b.emph)
  const mid = Math.floor(TILT_ROWS / 2)
  const leadRows = [mid - 2, mid - 1, mid + 1, mid + 2]
  return Array.from({ length: TILT_ROWS }, (_, r) => {
    const row = Array.from({ length: TILT_PER_ROW }, (_, k) => rest[(r * 7 + k * 3) % rest.length]!)
    const lead = leadRows.indexOf(r)
    return lead >= 0 ? [emph[lead]!, ...row.slice(0, TILT_PER_ROW - 1)] : row
  })
}

/** 左栏「标题 + 连接区」的竖直中心（相对右侧这块的顶边）：平面墙的光学中心对齐它；量不到 = null（居中） */
function useLeftAnchor(host: React.RefObject<HTMLDivElement | null>): number | null {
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
    // 左栏进场有一小段位移动画：落定后再量一次；窗口尺寸变了再量
    const id = window.setTimeout(measure, 400)
    window.addEventListener('resize', measure)
    return () => {
      window.clearTimeout(id)
      window.removeEventListener('resize', measure)
    }
  }, [host])
  return y
}

export function AssistantBubbles({ dataFigure, wall = 'tilt' }: { dataFigure: boolean; wall?: BubbleWall }) {
  const still = prefersReducedMotion()
  // 减少动态效果：不倾斜、不流动，按平面墙静止排布
  const mode: BubbleWall = still ? 'flat' : wall
  const tall = typeof window === 'undefined' || window.innerHeight >= 760
  const enabled = { data_figure: dataFigure }
  const rows = (mode === 'tilt' ? tiltRows() : flatRows(tall)).map((row) => assistantBubblesOf(row, enabled))
  const host = useRef<HTMLDivElement>(null)
  const anchor = useLeftAnchor(host)
  return (
    <div ref={host} data-story-bubbles="" data-wall={mode} data-still={still || undefined} className="story-bubbles absolute inset-0 overflow-hidden">
      {/* 这一站自己的底与几团缓慢漂移的柔光（只盖在右侧这一站，舞台本身的底不动） */}
      <div aria-hidden className="story-bubbles-bg absolute inset-0">
        <span className="story-glow story-glow-a" />
        <span className="story-glow story-glow-b" />
        <span className="story-glow story-glow-c" />
      </div>
      {mode === 'tilt' ? (
        <div className="story-wall absolute inset-0">
          <div data-story-bubble-field="" className="story-wall-plane">
            {rows.map((row, i) => (
              <BubbleRow key={i} row={row} index={i} speed={(i % 3 === 0 ? 21.7 : i % 3 === 1 ? 17.3 : 25.1) * ROW_NUDGE[i % ROW_NUDGE.length]!} still={false} />
            ))}
          </div>
        </div>
      ) : (
        <div data-story-bubble-field="" className="story-bubble-field absolute inset-x-0 flex flex-col" style={{ top: anchor ?? '50%' }}>
          {rows.map((row, i) => {
            const depth = depthOf(i, rows.length)
            return <BubbleRow key={i} row={row} index={i} depth={depth} speed={SPEED[depth] * ROW_NUDGE[i % ROW_NUDGE.length]!} still={still} />
          })}
        </div>
      )}
    </div>
  )
}

/** 一份内容里这一行的气泡放几遍：一份要比可见宽度长，接缝才不会露出空白 */
const REPEAT = 2

function BubbleRow({ row, index, depth, speed, still }: { row: readonly Bubble[]; index: number; depth?: Depth; speed: number; still: boolean }) {
  const { t, i18n } = useTranslation('dialogs')
  const box = useRef<HTMLDivElement>(null)
  const track = useRef<HTMLDivElement>(null)
  const copy = useRef<HTMLDivElement>(null)
  // 一份内容的精确宽度与这一行的可见宽度：挂上时量一次（语言 / 字体 / 窗口尺寸变了再量），不逐帧读
  const [geo, setGeo] = useState<{ loop: number; view: number } | null>(null)
  // 静止时这一行能完整放下几条（居中、不切字）
  const [fit, setFit] = useState(row.length)
  const reverse = index % 2 === 1

  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const measure = () => {
      if (still) {
        const tr = track.current
        if (!tr) return
        const edge = Math.min(160, Math.max(72, el.clientWidth * 0.18))
        const room = el.clientWidth - 2 * edge
        let w = 0
        let n = 0
        for (const it of tr.querySelectorAll<HTMLElement>('[data-story-bubble]')) {
          const next = w + (n > 0 ? 18 : 0) + it.offsetWidth
          if (next > room) break
          w = next
          n++
        }
        setFit(Math.max(1, Math.min(3, n)))
        return
      }
      const c = copy.current
      if (!c) return
      // 自身坐标里的精确宽度（带小数、不受斜面墙的倾斜与透视影响）：getComputedStyle 给的是排版用的宽度
      setGeo({ loop: Number.parseFloat(getComputedStyle(c).width) || c.offsetWidth, view: el.clientWidth })
    }
    measure()
    const fonts = typeof document !== 'undefined' ? document.fonts : undefined
    fonts?.addEventListener?.('loadingdone', measure)
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    ro?.observe(el)
    return () => {
      fonts?.removeEventListener?.('loadingdone', measure)
      ro?.disconnect()
    }
  }, [still, row, i18n.language])

  const bubbles = (list: readonly Bubble[], copyIndex: number) =>
    list.map((b, k) => (
      <span
        key={`${b.id}-${copyIndex}-${k}`}
        data-story-bubble={b.id}
        data-kind={b.kind}
        data-emph={b.emph || undefined}
        className="story-bubble"
        aria-hidden={copyIndex > 0 || undefined}
      >
        {b.icon && <span className="story-bubble-icon">{b.icon}</span>}
        <span className="whitespace-nowrap">
          {b.kind === 'ask' ? <Quoted text={t(`onboarding.story.assistant.bubble.${b.id}`)} /> : t(`onboarding.story.assistant.bubble.${b.id}`)}
        </span>
      </span>
    ))
  const once = Array.from({ length: REPEAT }, () => row).flat()
  // 起始相位：打头那一条一进站就在可见处（往左走的行放得靠右些，停留得久；往右走的行靠左）
  let motion: CSSProperties = {}
  if (geo && geo.loop > 0) {
    const duration = geo.loop / speed
    const start = geo.view * (reverse ? 0.18 + 0.02 * (index % 4) : 0.34 + 0.02 * (index % 4))
    const phase = reverse ? start / geo.loop : (geo.loop - start) / geo.loop
    motion = {
      '--bubble-loop': `${geo.loop.toFixed(3)}px`,
      '--bubble-duration': `${duration.toFixed(3)}s`,
      '--bubble-delay': `${(-phase * duration).toFixed(3)}s`,
    } as CSSProperties
  }
  return (
    <div
      ref={box}
      data-story-bubble-row={index}
      data-depth={depth}
      data-reverse={reverse || undefined}
      className="story-bubble-row"
      style={{ '--row-index': index, '--bubble-stagger': `${index % 2 === 0 ? -28 : 28}px` } as CSSProperties}
    >
      {still ? (
        <div ref={track} className="story-bubble-track is-still">
          {bubbles(row.slice(0, fit), 0)}
        </div>
      ) : (
        <div ref={track} data-ready={geo ? '' : undefined} className="story-bubble-track" style={motion}>
          {/* 两份同样的内容：位移走满一份的宽度时正好接上第二份的起点（无缝）；只有第一份给读屏 */}
          <div ref={copy} className="story-bubble-copy">
            {bubbles(once, 0)}
          </div>
          <div className="story-bubble-copy" aria-hidden>
            {bubbles(once, 1)}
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
