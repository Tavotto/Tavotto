/**
 * 结构块第二期「示意图」（ADR 0245）：概念题解释下面的预画示意。模型只挑 id，图由这里画——不让模型生成图形。
 * 颜色全走主题变量（浅 / 深色一致）；文字只有术语（SD、SEM）与两个轴名（走 i18n）。
 */
import type { ChangePlanAnswerLook } from '@/lib/api'
import { cp } from './changePlanModel'

const INK = 'var(--color-ink-2)'
const FAINT = 'var(--color-ink-faint)'
const ACCENT = 'var(--color-accent)'

// 固定的「随机」散点：每次画得一样（快照与截图稳定）
const DOTS = [0.62, 0.35, 0.8, 0.48, 0.55, 0.7, 0.28, 0.66, 0.42, 0.58, 0.51, 0.74]

function SdSem() {
  // 均值、SD、SEM 都由上面这组固定点算出，画出来的误差线与散点自洽
  const ys = DOTS.map((d) => 20 + d * 80)
  const mean = ys.reduce((a, b) => a + b, 0) / ys.length
  const sd = Math.sqrt(ys.reduce((a, y) => a + (y - mean) ** 2, 0) / (ys.length - 1))
  const sem = sd / Math.sqrt(ys.length)
  return (
    <svg viewBox="0 0 300 120" className="h-auto w-full" role="img" aria-label="SD / SEM" data-answer-sketch="sd-sem">
      {ys.map((y, i) => (
        <circle key={i} cx={60 + (i % 4) * 9 - 13} cy={y} r={3} fill={FAINT} />
      ))}
      <line x1={36} x2={84} y1={mean} y2={mean} stroke={INK} strokeWidth={2} />
      <text x={60} y={114} textAnchor="middle" className="type-caption" fill={INK}>{cp('answer.sketch.data')}</text>
      {/* SD：宽的一条，描述个体 */}
      <line x1={140} x2={140} y1={mean - sd} y2={mean + sd} stroke={ACCENT} strokeWidth={2} />
      <line x1={134} x2={146} y1={mean - sd} y2={mean - sd} stroke={ACCENT} strokeWidth={2} />
      <line x1={134} x2={146} y1={mean + sd} y2={mean + sd} stroke={ACCENT} strokeWidth={2} />
      <circle cx={140} cy={mean} r={4} fill={INK} />
      <text x={140} y={114} textAnchor="middle" className="type-caption" fill={INK}>SD</text>
      {/* SEM = SD/√n：窄的一条，描述均值 */}
      <line x1={220} x2={220} y1={mean - sem} y2={mean + sem} stroke={ACCENT} strokeWidth={2} />
      <line x1={214} x2={226} y1={mean - sem} y2={mean - sem} stroke={ACCENT} strokeWidth={2} />
      <line x1={214} x2={226} y1={mean + sem} y2={mean + sem} stroke={ACCENT} strokeWidth={2} />
      <circle cx={220} cy={mean} r={4} fill={INK} />
      <text x={220} y={114} textAnchor="middle" className="type-caption" fill={INK}>SEM</text>
    </svg>
  )
}

function LinearLog() {
  // 曲线不从原点起（对数轴上没有 0，agy 审后）；纵轴加不标数字的短刻度：线性轴等距，对数轴每一倍等距、倍内下疏上密
  const xs = Array.from({ length: 21 }, (_, i) => i / 20)
  const lin = xs.map((x) => `${16 + x * 114},${92 - ((Math.exp(4 * x) - 1) / (Math.exp(4) - 1)) * 72}`).join(' ')
  const log = xs.map((x) => `${176 + x * 114},${92 - x * 72}`).join(' ')
  const axes = (x0: number) => <path d={`M${x0} 16 V100 H${x0 + 120}`} fill="none" stroke={FAINT} strokeWidth={1} />
  const tick = (x0: number, y: number, major: boolean, k: string) => <line key={k} x1={x0 - (major ? 5 : 3)} x2={x0} y1={y} y2={y} stroke={FAINT} strokeWidth={1} />
  const linTicks = [0, 1, 2, 3].map((i) => tick(10, 100 - i * 26, true, `l${i}`))
  const logTicks = [0, 1, 2].flatMap((d) => [
    tick(170, 100 - d * 36, true, `m${d}`),
    ...(d < 2 ? [2, 3, 4, 5, 6, 7, 8, 9].map((m) => tick(170, 100 - d * 36 - Math.log10(m) * 36, false, `n${d}${m}`)) : []),
  ])
  const linear = cp('answer.sketch.linear')
  const logName = cp('answer.sketch.log')
  return (
    <svg viewBox="0 0 300 120" className="h-auto w-full" role="img" aria-label={`${linear} / ${logName}`} data-answer-sketch="linear-log">
      {axes(10)}
      {axes(170)}
      {linTicks}
      {logTicks}
      <polyline points={lin} fill="none" stroke={ACCENT} strokeWidth={2} />
      <polyline points={log} fill="none" stroke={ACCENT} strokeWidth={2} />
      <text x={70} y={116} textAnchor="middle" className="type-caption" fill={INK}>{linear}</text>
      <text x={230} y={116} textAnchor="middle" className="type-caption" fill={INK}>{logName}</text>
    </svg>
  )
}

export function AnswerSketch({ id }: { id: 'sd-sem' | 'linear-log' }) {
  return <div className="py-1">{id === 'sd-sem' ? <SdSem /> : <LinearLog />}</div>
}

// ---------------------------------------------------------------------------------------------
// 第三期「带示意的方案」（ADR 0245 第七节）：方案行左侧 64×48 的小示意。要强调的那一笔用强调色，其余用墨色两档。
const BODY = 'var(--color-ink-3)'
// 小示意的坐标轴比概念示意图的再实一档：深色主题下 ink-faint 太隐（agy 审后）
const AXIS = 'var(--color-ink-3)'
const STRONG = 'var(--color-ink)'

function Bars({ mark }: { mark?: React.ReactNode }) {
  return (
    <>
      <line x1={4} x2={56} y1={44} y2={44} stroke={AXIS} />
      <rect x={12} y={24} width={13} height={20} fill={BODY} />
      <rect x={35} y={16} width={13} height={28} fill={STRONG} />
      {mark}
    </>
  )
}

function Plot({ x0, x1, y0 = 6, y1 = 44 }: { x0: number; x1: number; y0?: number; y1?: number }) {
  const w = x1 - x0
  const h = y1 - y0
  return (
    <>
      <path d={`M${x0} ${y0} V${y1} H${x1}`} fill="none" stroke={AXIS} />
      <polyline points={`${x0 + 3},${y1 - h * 0.2} ${x0 + w * 0.35},${y1 - h * 0.45} ${x0 + w * 0.65},${y1 - h * 0.55} ${x1 - 2},${y1 - h * 0.85}`} fill="none" stroke={BODY} strokeWidth={1.5} />
      <polyline points={`${x0 + 3},${y1 - h * 0.1} ${x0 + w * 0.35},${y1 - h * 0.2} ${x0 + w * 0.65},${y1 - h * 0.35} ${x1 - 2},${y1 - h * 0.4}`} fill="none" stroke={STRONG} strokeWidth={1.5} />
    </>
  )
}

// 图例：强调色细框 = 「图例在这里」，框里两条样线
function Legend({ x, y, horizontal }: { x: number; y: number; horizontal?: boolean }) {
  const w = horizontal ? 32 : 16
  const h = horizontal ? 7 : 12
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx={1} fill="none" stroke={ACCENT} />
      {[BODY, STRONG].map((c, i) =>
        horizontal ? (
          <line key={i} x1={x + 3 + i * 14} x2={x + 13 + i * 14} y1={y + h / 2} y2={y + h / 2} stroke={c} strokeWidth={1.5} />
        ) : (
          <line key={i} x1={x + 3} x2={x + 13} y1={y + 4 + i * 4} y2={y + 4 + i * 4} stroke={c} strokeWidth={1.5} />
        ),
      )}
    </g>
  )
}

const MEANS = [30, 22, 26, 14]

function ErrorLook({ id }: { id: 'err-bar' | 'err-band' | 'err-points' }) {
  const xs = [12, 24, 36, 48]
  const line = xs.map((x, i) => `${x},${MEANS[i]}`).join(' ')
  return (
    <>
      <path d="M4 4 V44 H58" fill="none" stroke={AXIS} />
      {id === 'err-band' && <polygon points={`${xs.map((x, i) => `${x},${MEANS[i] - 6}`).join(' ')} ${[...xs].reverse().map((x, i) => `${x},${MEANS[3 - i] + 6}`).join(' ')}`} fill={ACCENT} opacity={0.45} />}
      <polyline points={line} fill="none" stroke={STRONG} strokeWidth={1.5} />
      {xs.map((x, i) => (
        <g key={x}>
          {id === 'err-bar' && (
            <path d={`M${x} ${MEANS[i] - 7} V${MEANS[i] + 7} M${x - 3} ${MEANS[i] - 7} H${x + 3} M${x - 3} ${MEANS[i] + 7} H${x + 3}`} stroke={ACCENT} fill="none" />
          )}
          {id === 'err-points' &&
            [-5, 2, 6].map((d, k) => <circle key={k} cx={x + (k - 1) * 2.5} cy={MEANS[i] + d} r={1.6} fill={ACCENT} />)}
          <circle cx={x} cy={MEANS[i]} r={2.2} fill={STRONG} />
        </g>
      ))}
    </>
  )
}

export function AnswerLook({ id }: { id: ChangePlanAnswerLook }) {
  let body: React.ReactNode
  if (id === 'sig-bracket')
    body = (
      <Bars
        mark={
          <>
            <path d="M18.5 20 V9 H41.5 V12" fill="none" stroke={ACCENT} />
            <text x={30} y={7} textAnchor="middle" fontSize={10} fill={ACCENT}>**</text>
          </>
        }
      />
    )
  else if (id === 'sig-stars') body = <Bars mark={<text x={41.5} y={13} textAnchor="middle" fontSize={11} fill={ACCENT}>**</text>} />
  else if (id === 'sig-p') body = <Bars mark={<text x={41.5} y={12} textAnchor="middle" fontSize={9} fill={ACCENT}>p=.003</text>} />
  else if (id === 'legend-inside')
    body = (
      <>
        <Plot x0={4} x1={58} />
        <Legend x={8} y={7} />
      </>
    )
  else if (id === 'legend-outside')
    body = (
      <>
        <Plot x0={4} x1={38} />
        <Legend x={42} y={18} />
      </>
    )
  else if (id === 'legend-top')
    body = (
      <>
        <Plot x0={4} x1={58} y0={13} />
        <Legend x={15} y={2} horizontal />
      </>
    )
  else body = <ErrorLook id={id} />
  return (
    <svg viewBox="0 -3 60 51" className="h-12 w-16 shrink-0" aria-hidden data-answer-look={id}>
      {body}
    </svg>
  )
}
