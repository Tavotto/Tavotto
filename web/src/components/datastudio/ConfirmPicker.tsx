import { useState, type ReactNode } from 'react'
import { OptionGrid } from '@/components/inspector/controls/OptionGrid'

/** 示意点（不是用户的数据）：一列里各点离均值的上下位置 */
const DOTS = [
  [-3, -11], [3, -7], [-5, -3], [4, 1], [-1, 5], [5, 9], [-4, 12],
] as const
/** 两组各三个点的高度：`paired` 把同一行连起来；点之间留开，小尺寸下不相叠 */
const PAIRS = [[33, 26], [24, 15], [14, 6]] as const
/** 不同对象：右列高低与左列错开、多一个点，看不出一一对应 */
const OTHERS = [30, 22, 12, 4] as const

const Frame = ({ children }: { children: ReactNode }) => (
  <svg width={64} height={40} viewBox="0 0 64 40" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" aria-hidden>
    {children}
  </svg>
)

/** 一列点 + 误差棒：SD 说的是「点散得多开」，SEM / 95% CI 说的是「均值在哪一段」，所以后两种把点淡下去、均值点出来 */
function ErrorSketch({ kind }: { kind: 'sd' | 'sem' | 'ci95' }) {
  const half = { sd: 10, sem: 4.5, ci95: 8 }[kind]
  const ofMean = kind !== 'sd'
  return (
    <Frame>
      <g fill="currentColor" stroke="none" opacity={ofMean ? 0.4 : 0.75}>
        {DOTS.map(([x, y]) => <circle key={y} cx={22 + x} cy={20 + y} r={1.75} />)}
      </g>
      {kind === 'ci95' && <rect x={35} y={20 - half} width={14} height={half * 2} fill="currentColor" stroke="none" opacity={0.14} />}
      <path d={`M42 ${20 - half}V${20 + half}M38.5 ${20 - half}H45.5M38.5 ${20 + half}H45.5`} />
      <circle cx={42} cy={20} r={1.9} fill="currentColor" stroke="none" />
    </Frame>
  )
}

/** 两组点：不是同一批 = 两种记号、互不相连；同一批 = 每个对象连成一条线 */
function PairSketch({ linked }: { linked: boolean }) {
  return (
    <Frame>
      {linked && <g opacity={0.45} strokeWidth={1.25}>{PAIRS.map(([a, b]) => <path key={a} d={`M20 ${a}L44 ${b}`} />)}</g>}
      {PAIRS.map(([a]) => <circle key={a} cx={20} cy={a} r={2.5} fill="currentColor" stroke="none" />)}
      {linked
        ? PAIRS.map(([, b]) => <circle key={b} cx={44} cy={b} r={2.5} fill="currentColor" stroke="none" />)
        : OTHERS.map((y) => <circle key={y} cx={44} cy={y} r={2.1} strokeWidth={1.25} />)}
    </Frame>
  )
}

/** 重复测量：同一个样本测了多次 = 一条轨迹上的几个点；每行是不同的样本 = 散开的点 */
function RepeatSketch({ linked }: { linked: boolean }) {
  const pts = [[12, 27], [25, 19], [38, 22], [51, 12]] as const
  return (
    <Frame>
      {linked && <path d={`M${pts.map((p) => p.join(' ')).join('L')}`} opacity={0.45} strokeWidth={1.25} />}
      {pts.map(([x, y], k) => (linked || k % 2 === 0
        ? <circle key={x} cx={x} cy={y} r={2.5} fill="currentColor" stroke="none" />
        : <circle key={x} cx={x} cy={y} r={2.1} strokeWidth={1.25} />))}
    </Frame>
  )
}

const Unsure = () => (
  <Frame>
    <path d="M27.5 15.5a4.5 4.5 0 1 1 6.4 4.1c-1.4.7-1.9 1.4-1.9 2.9" />
    <circle cx={32} cy={27} r={1.1} fill="currentColor" stroke="none" />
  </Frame>
)

function sketchOf(topic: string, value: string): ReactNode {
  if (value === 'sd' || value === 'sem' || value === 'ci95') return <ErrorSketch kind={value} />
  if (value === 'unsure') return <Unsure />
  const linked = value === 'paired' || value === 'repeated'
  return topic === 'pairing' ? <PairSketch linked={linked} /> : <RepeatSketch linked={linked} />
}

/**
 * 「需要你确认」里一道题的小图选择（维护者 2026-12-28）：每格一张示意图 + 短名，全句在可达名里。
 * 只有点选（或回车）才算确认；方向键只在格子间移动（`draft`），不替用户作答。小图是固定的示意，
 * 不画用户数据算出来的误差长短，免得引导用户挑最短的那一种。
 */
export function ConfirmPicker({ topic, label, now, nowLabel, options, disabled, onConfirm }: {
  topic: string
  label: string
  /** 图上此刻用的取值（还没确认）；说不出就没有一格浮起 */
  now: string | null
  /** 此刻的取值不在选项里（「各列不同」「还不确定」）时写在标签右侧 */
  nowLabel?: string
  options: { value: string; label: string; short: string }[]
  disabled?: boolean
  onConfirm: (v: string) => void
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const value = draft ?? now
  return (
    <div className="flex flex-col gap-1.5" data-confirm-picker={topic}>
      <span className="flex items-baseline justify-between gap-2 text-sm text-ink-2">
        {label}
        {nowLabel && <span className="text-xs text-ink-3" data-confirm-now>{nowLabel}</span>}
      </span>
      <OptionGrid
        ariaLabel={label}
        value={options.some((o) => o.value === value) ? value : null}
        columns={options.length}
        cellClassName="h-auto min-h-18 flex-col py-1.5"
        previewHasLabel
        options={options.map((o) => ({
          value: o.value,
          label: o.label,
          disabled,
          preview: (
            <span className="flex min-w-0 flex-col items-center gap-0.5" title={o.label}>
              {sketchOf(topic, o.value)}
              <span className="line-clamp-2 px-0.5 text-center text-xs">{o.short}</span>
            </span>
          ),
        }))}
        onChange={setDraft}
        onPick={onConfirm}
      />
    </div>
  )
}
