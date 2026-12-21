/**
 * 结构块第二期「示意图」（ADR 0245）：概念题解释下面的预画示意。模型只挑 id，图由这里画——不让模型生成图形。
 * 颜色全走主题变量（浅 / 深色一致）；文字只有术语（SD、SEM）与两个轴名（走 i18n）。
 */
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
