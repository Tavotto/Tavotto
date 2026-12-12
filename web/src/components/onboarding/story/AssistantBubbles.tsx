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
 * 透视斜面墙（用户 12-03 在平面墙 / 斜面墙两版里选了斜面墙）：整面绕 X / Z 轴轻微倾斜，近大远小、四边渐隐，铺满右侧大半；
 * 12-03 晚减量：六行、行距与同行间距拉大，同屏可读的十来个，墙面留出大块空白；透视略收，流速再慢一点。质感靠气泡本身（白实的瓷面、细边、顶部高光、带方向的落影）与略深的暖纸底拉开，
 * 底上只有一团很淡的光。用户点名的四件做成大一号的强调气泡（暖金细描边），分散在墙面中部。
 * 进站时各行依次从流动方向滑入淡入（约 700ms），之后匀速流动。「减少动态效果」：不流动、不倾斜，每行居中放一两个完整的气泡。
 */
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { prefersReducedMotion } from '@/lib/motion'
import { StoryGlyph } from './StoryIcons'
import { assistantBubblesOf, type AssistantBubble } from './storyModel'

type Bubble = AssistantBubble & { icon?: ReactNode; emph?: boolean }

/** 引导自己的四枚图标（助手站原先「四件事」那一套）：只给用户点名的四条（强调气泡）；其余气泡不带图标 */
const G = (kind: 'task-data' | 'task-env' | 'task-review' | 'task-edit') => <StoryGlyph kind={kind} size="task" />

/**
 * 六行气泡（文案在 `onboarding.story.assistant.bubble.<id>`）。12-03 晚用户 / co-founder：「信息太多，看力竭了」——内容池从 30 条
 * 收到 16 条（开着「从数据到图」；关着 14 条）：留短的、一看就懂的，指令类只留五条最直观的。
 * 用户点名的四件（分析数据并出图、脚本报错时交给 AI 修复、按审阅意见修改、按一句话改图）各在中间四行打头、大一号；其余是背景氛围，
 * 小一号、对比更低、不带图标，不要求读。数据相关的两条分在两行里，「从数据到图」关着时每行仍至少两条。
 * 每一行的内容只出现在这一行里（行与行之间不重复）；行内一份内容至少和这一行一样宽（不足的用均匀留白补齐），所以同一句不会同屏出现两次。
 * 每条都核过：应用内可达、用连接的 AI 做、不在付费键后面、没有默认关闭的实验开关（依据写在右边）。
 */
export const BUBBLE_ROWS: readonly (readonly Bubble[])[] = [
  [
    { id: 'palette', kind: 'skill' }, // 助手快捷项 distinguishablePalette
    { id: 'askColormap', kind: 'ask' }, // manifest.py cmap
  ],
  [
    { id: 'data', kind: 'skill', requires: 'data_figure', emph: true, icon: G('task-data') }, // ai_data_roles.py、DataPanel.tsx
    { id: 'askLegend', kind: 'ask' }, // manifest.py 图例 loc；助手输入框占位示例
    { id: 'journal', kind: 'skill' }, // changeplan.py _STANDARD_RULES
  ],
  [
    { id: 'fix', kind: 'skill', emph: true, icon: G('task-env') }, // PreparationCard.tsx「使用你的 AI 来修复」、/api/ai/fix，ADR 0148 / 0221
    { id: 'unify', kind: 'skill' }, // 助手快捷项 unifyFont / unifyLineWidth
    { id: 'askAdvice', kind: 'ask' }, // ADR 0214
  ],
  [
    { id: 'review', kind: 'skill', emph: true, icon: G('task-review') }, // useReviewPill.ts「交给 Agent 修改」，ADR 0206 §二
    { id: 'legendOverlap', kind: 'skill' }, // 助手快捷项 fixLegendOverlap；changeplan.py _FACTS_RULES
    { id: 'askFont', kind: 'ask' }, // manifest.py fontsize；助手快捷项 unifyAxisFont
  ],
  [
    { id: 'edit', kind: 'skill', emph: true, icon: G('task-edit') }, // 改图助手（changeplan.py，ADR 0206）
    { id: 'understand', kind: 'skill', requires: 'data_figure' }, // ai_data_roles.py
    { id: 'annotate', kind: 'skill' }, // vectoredit.py add，ADR 0212
  ],
  [
    { id: 'ticksGrid', kind: 'skill' }, // manifest.py 刻度 direction / major_step、grid_visible
    { id: 'askYTitle', kind: 'ask' }, // manifest.py text；changeplan.py mathtext 约定
  ],
]

/** 静止排布（减少动态效果）的三层景深：0 = 中间、1 = 次外、2 = 最外 */
type Depth = 0 | 1 | 2
/** 斜面墙各行每秒走多少像素（12-03 晚再放慢）：三档轮换、互不成整数倍，再按行微调 */
const ROW_SPEED = [13.1, 10.7, 15.3]
const ROW_NUDGE = [1, 0.93, 1.07, 0.96, 1.04, 0.91]

/**
 * 左右两侧不再用遮罩把气泡切成半截（12-03 晚回调：减量后半截字、只剩一个淡圆的残影都更显眼）：每个气泡按它此刻在右侧这一块里的横向位置
 * 整体变透明——在 [FADE_L1, FADE_R1] 之间完全不透明，往外很快降到 0，要么读得清、要么几乎看不见。透明度的变化做成与这一行位移同周期、
 * 同起点的 Web Animations（只动 opacity，同样跑在合成层上），不逐帧读写。左侧收得窄一些，点名四件的重心落在右侧这一块的中线附近。
 */
const FADE_L0 = 0.1
const FADE_L1 = 0.2
const FADE_R1 = 0.8
const FADE_R0 = 0.9
/** 气泡中心落在右侧这一块的第 f（0–1）处时的整体透明度 */
export function edgeOpacity(f: number): number {
  if (f <= FADE_L0 || f >= FADE_R0) return 0
  if (f < FADE_L1) return (f - FADE_L0) / (FADE_L1 - FADE_L0)
  if (f > FADE_R1) return (FADE_R0 - f) / (FADE_R0 - FADE_R1)
  return 1
}

/** 静止排布：六行（窗高 ≥ 760）或五行（去掉最上面那一行，它的几条依次并到其余各行末尾） */
function flatRows(tall: boolean): Bubble[][] {
  if (tall) return BUBBLE_ROWS.map((r) => [...r])
  const out = BUBBLE_ROWS.slice(1).map((r) => [...r])
  BUBBLE_ROWS[0]!.forEach((b, i) => out[i % out.length]!.push(b))
  return out
}
/** 静止排布第 i 行（共 n 行）在第几层；五行时中间三行最实、上下两行略淡（点名的四件不落到最淡那层） */
function depthOf(i: number, n: number): Depth {
  if (n === 5) return i === 0 || i === 4 ? 1 : 0
  const d = Math.abs(i - (n - 1) / 2)
  return d < 1 ? 0 : d < 2 ? 1 : 2
}

/** 左栏「标题 + 连接区」的竖直中心（相对右侧这块的顶边）：静止排布的光学中心对齐它；量不到 = null（居中） */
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

export function AssistantBubbles({ dataFigure }: { dataFigure: boolean }) {
  const still = prefersReducedMotion()
  const tall = typeof window === 'undefined' || window.innerHeight >= 760
  const enabled = { data_figure: dataFigure }
  // 减少动态效果：不倾斜、不流动，每行居中放一两个完整的气泡
  const rows = (still ? flatRows(tall) : BUBBLE_ROWS.map((r) => [...r])).map((row) => assistantBubblesOf(row, enabled))
  const host = useRef<HTMLDivElement>(null)
  const anchor = useLeftAnchor(host)
  return (
    <div ref={host} data-story-bubbles="" data-still={still || undefined} className="story-bubbles absolute inset-0 overflow-hidden">
      {/* 这一站自己的底：暖纸色、一层极淡的静态纸纹、一团很淡的光（只盖在右侧这一站，舞台本身的底不动） */}
      <div aria-hidden className="story-bubbles-bg absolute inset-0">
        <span className="story-glow" />
      </div>
      {still ? (
        <div data-story-bubble-field="" className="story-bubble-field absolute inset-x-0 flex flex-col" style={{ top: anchor ?? '50%' }}>
          {rows.map((row, i) => (
            <BubbleRow key={i} row={row} index={i} depth={depthOf(i, rows.length)} speed={0} still />
          ))}
        </div>
      ) : (
        <div className="story-wall absolute inset-0">
          <div data-story-bubble-field="" className="story-wall-plane">
            {rows.map((row, i) => (
              <BubbleRow key={i} row={row} index={i} speed={ROW_SPEED[i % 3]! * ROW_NUDGE[i % ROW_NUDGE.length]!} still={false} />
            ))}
          </div>
        </div>
      )}
    </div>
  )
}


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
          const next = w + (n > 0 ? 40 : 0) + it.offsetWidth
          if (next > room) break
          w = next
          n++
        }
        setFit(Math.max(1, Math.min(2, n)))
        return
      }
      const c = copy.current
      if (!c) return
      // 自身坐标里的精确宽度（带小数、不受斜面墙的倾斜与透视影响）：getComputedStyle 给的是排版用的宽度
      // 一份内容至少和这一行一样宽（不足的在气泡之间均匀留白）：两份才盖得住整行，同一句也不会同屏出现两次
      c.style.minWidth = `${el.clientWidth}px`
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

  // 每个气泡的整体透明度随横向位置变（见 `edgeOpacity`）：与轨道的 CSS 动画同周期、同起点。进站那一段行本身有位移，落定后再量一次
  useEffect(() => {
    if (still || !geo || geo.loop <= 0) return
    const tr = track.current
    const panel = box.current?.closest('[data-story-bubbles]')
    if (!tr || !panel || typeof tr.getAnimations !== 'function') return
    let anims: Animation[] = []
    const build = () => {
      for (const a of anims) a.cancel()
      anims = []
      const base = tr.getAnimations().find((a) => (a as CSSAnimation).animationName === 'story-bubble-drift')
      const timing = base?.effect?.getTiming()
      if (!base || !timing || typeof timing.duration !== 'number' || timing.duration <= 0) return
      const pr = panel.getBoundingClientRect()
      const copyEl = copy.current
      if (!copyEl || pr.width === 0) return
      // 轨道此刻的位移（行自己的坐标）与这一行在屏幕上的缩放（透视下远近各行不同）
      const t0 = new DOMMatrixReadOnly(getComputedStyle(tr).transform).m41
      const k = copyEl.getBoundingClientRect().width / (copyEl.offsetWidth || 1)
      const reverse = timing.direction === 'reverse'
      for (const el of tr.querySelectorAll<HTMLElement>('[data-story-bubble]')) {
        // 样式表里的底透明度（点名的 1、其余 0.5）：边缘透明度乘在它上面，不把背景气泡提亮
        const baseOpacity = Number.parseFloat(getComputedStyle(el).opacity) || 1
        const r = el.getBoundingClientRect()
        const cx0 = (r.left + r.right) / 2
        // 动画进度 q（效果自己的进度，0→1 时位移 0 → −loop）下，这个气泡中心在右侧这一块里的位置
        const at = (q: number) => (cx0 + k * (-geo.loop * q - t0) - pr.left) / pr.width
        const N = 240
        const frames: Keyframe[] = []
        let prev = -1
        for (let i = 0; i <= N; i++) {
          const q = i / N
          const o = Math.round(edgeOpacity(at(q)) * baseOpacity * 100) / 100
          // 同值的连续一段只留首尾两帧
          if (o === prev && i < N && Math.round(edgeOpacity(at((i + 1) / N)) * baseOpacity * 100) / 100 === o) continue
          frames.push({ offset: q, opacity: o })
          prev = o
        }
        const a = el.animate(frames, { duration: timing.duration, delay: timing.delay, iterations: Infinity, direction: reverse ? 'reverse' : 'normal', easing: 'linear', fill: 'both' })
        a.startTime = base.startTime
        anims.push(a)
      }
    }
    build()
    // 进站时行有一段 720ms 的滑入（加上逐行错开）：落定后按真实位置重算一次
    const id = window.setTimeout(build, 720 + index * 55 + 80)
    return () => {
      window.clearTimeout(id)
      for (const a of anims) a.cancel()
    }
  }, [still, geo, index])

  const bubbles = (list: readonly Bubble[], copyIndex: number) =>
    list.map((b, k) => (
      <span
        key={`${b.id}-${copyIndex}-${k}`}
        data-story-bubble={b.id}
        data-kind={b.kind}
        data-emph={b.emph || undefined}
        // 非强调的气泡是背景氛围（12-03：小一号、对比更低、不要求读）：当装饰，对读屏隐藏（2026-12-12 维护者定）；
        // 无障碍用例的自算对比度只对带这个标记的跳过，四条强调气泡照常量
        data-story-bubble-ambient={b.emph ? undefined : ''}
        className="story-bubble"
        aria-hidden={copyIndex > 0 || !b.emph || undefined}
      >
        {b.icon && <span className="story-bubble-icon">{b.icon}</span>}
        <span className="whitespace-nowrap">
          {b.kind === 'ask' ? <Quoted text={t(`onboarding.story.assistant.bubble.${b.id}`)} /> : t(`onboarding.story.assistant.bubble.${b.id}`)}
        </span>
      </span>
    ))
  // 起始相位：打头那一条一进站就在可见处、避开两侧渐隐（往右走的行稍靠左，往左走的行稍靠右，停留得久）
  let motion: CSSProperties = {}
  if (geo && geo.loop > 0) {
    const duration = geo.loop / speed
    const start = geo.view * (reverse ? 0.36 + 0.02 * (index % 4) : 0.4 + 0.02 * (index % 4))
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
            {bubbles(row, 0)}
          </div>
          <div className="story-bubble-copy" aria-hidden>
            {bubbles(row, 1)}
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
