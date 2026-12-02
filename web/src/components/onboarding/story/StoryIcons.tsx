/**
 * 故事线新手引导（ADR 0229）左边大卡片用的一套图标：64 × 48 的微缩器物，直接落在卡片留白里（没有外框、没有灰底）。
 *
 * 线条分三层：辅线（坐标轴、表格线、代码条）0.8–0.9，主曲线 1.6，观测点是实心小圆；琥珀色（`--color-warn`）除了线，
 * 还有一小块 12% 左右的淡「面」（误差带、纸面）托住它。颜色只用现有 token：墨色走 `currentColor`，纸面走 `--color-surface`。
 *
 * 状态（`story.css` 的 `.story-icon`）：未选中时克制（琥珀色半透），卡片悬停 / 选中时才点亮琥珀色并做一次小动作；
 * 出现时按顺序画出来。动效只播一次、不循环，减少动态效果时只显示静态终态。纯内联 SVG + CSS，没有新依赖。
 */

// 画在 64 × 48 的坐标里，卡片上按 72 × 54 显示（1.125 倍：最细的辅线 0.9 → 约 1px，1 倍屏下不发虚）
const BOX = 'story-icon block h-[54px] w-[72px] overflow-visible'
const AUX = { stroke: 'currentColor', strokeOpacity: 0.5, strokeWidth: 0.9, strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const }
const v = (i: number) => ({ ['--i' as string]: i })

/** 只有数据：左后方一张数据表纸片，右前方一副坐标轴里的观测点、拟合曲线与误差带 */
export function DataIcon() {
  const dots: [number, number, number][] = [
    [33, 35.6, 1.7],
    [39, 28.6, 2],
    [45, 26.2, 1.8],
    [51, 20, 2.1],
    [56, 18.9, 1.8],
  ]
  return (
    <svg viewBox="0 0 64 48" className={`${BOX} story-icon-data`} fill="none" aria-hidden>
      <g className="si-sheet">
        <rect x={4} y={6} width={20} height={25} rx={2.2} fill="var(--color-surface)" {...AUX} />
        <path d="M4.5 11.5 H23.5" {...AUX} />
        {[16, 20.5, 25].map((y, i) => (
          <path key={i} d={`M7.5 ${y} H11.5 M14.5 ${y} H${i % 2 ? 19 : 20.5}`} stroke="currentColor" strokeOpacity={0.3} strokeWidth={1.5} strokeLinecap="round" />
        ))}
      </g>
      <path className="si-axis" pathLength={1} d="M27 8 V42 H60" {...AUX} strokeOpacity={0.6} strokeWidth={0.9} />
      <path className="si-band si-amber" d="M29 34.5 C 37 26.5, 45 17.5, 59 13 L59 20 C 45 24.5, 37 33.5, 29 41 Z" fill="var(--color-warn)" fillOpacity={0.13} />
      <path className="si-curve si-amber" pathLength={1} d="M29 38 C 37 30, 45 21, 59 16.5" stroke="var(--color-warn)" strokeWidth={1.6} strokeLinecap="round" />
      {dots.map(([x, y, r], i) => (
        <circle key={i} className={`si-dot${i === 1 || i === 3 ? ' si-key' : ''}`} style={v(i)} cx={x} cy={y} r={r} fill="currentColor" />
      ))}
    </svg>
  )
}

/** 已有绘图脚本：左后方一页脚本（有缩进节奏的四行），右前方错位压一张成图小卡 */
export function ScriptIcon() {
  return (
    <svg viewBox="0 0 64 48" className={`${BOX} story-icon-script`} fill="none" aria-hidden>
      <g className="si-page">
        <rect x={4.5} y={5} width={29} height={33} rx={2.2} fill="var(--color-surface)" {...AUX} />
        <path className="si-bar si-amber" style={v(0)} pathLength={1} d="M9 12 H14" stroke="var(--color-warn)" strokeWidth={1.6} strokeLinecap="round" />
        <path className="si-bar" style={v(0)} pathLength={1} d="M16.5 12 H22" stroke="currentColor" strokeOpacity={0.4} strokeWidth={1.6} strokeLinecap="round" />
        <path className="si-bar" style={v(1)} pathLength={1} d="M13 18 H27" stroke="currentColor" strokeOpacity={0.4} strokeWidth={1.6} strokeLinecap="round" />
        <path className="si-bar" style={v(2)} pathLength={1} d="M13 24 H24" stroke="currentColor" strokeOpacity={0.4} strokeWidth={1.6} strokeLinecap="round" />
        <path className="si-bar" style={v(3)} pathLength={1} d="M9 30 H17" stroke="currentColor" strokeOpacity={0.4} strokeWidth={1.6} strokeLinecap="round" />
        <circle className="si-bar-dot" cx={20} cy={30} r={1.1} fill="currentColor" fillOpacity={0.45} />
      </g>
      <g className="si-card">
        <rect x={25.5} y={15.5} width={34} height={28} rx={2.4} fill="var(--color-surface)" stroke="currentColor" strokeOpacity={0.65} strokeWidth={0.9} />
        <path d="M30.5 20 V38.5 H55.5" {...AUX} />
        <path className="si-band si-amber" d="M31.5 37 C 37 27.5, 43 23, 54.5 21 L54.5 38.5 L31.5 38.5 Z" fill="var(--color-warn)" fillOpacity={0.12} />
        <path d="M31.5 37.5 C 38 33.5, 45 30.5, 54.5 28.5" stroke="currentColor" strokeOpacity={0.45} strokeWidth={1.1} strokeLinecap="round" />
        <path className="si-curve si-amber" pathLength={1} d="M31.5 37 C 37 27.5, 43 23, 54.5 21" stroke="var(--color-warn)" strokeWidth={1.6} strokeLinecap="round" />
      </g>
    </svg>
  )
}

/**
 * 图例位置（精修离线版的两种选法），两枚的轮廓刻意不同：
 * 右下角 = 坐标系占满，右下方让出的空白里一枚竖排两行的小卡；下方居中 = 坐标系整体上移，X 轴正下方一条横排图例条
 */
export function LegendIcon({ spot }: { spot: 'lower-right' | 'lower-center' }) {
  const right = spot === 'lower-right'
  return (
    <svg viewBox="0 0 64 48" className={`${BOX} story-icon-legend story-icon-legend-${right ? 'right' : 'center'}`} fill="none" aria-hidden>
      <g transform={right ? undefined : 'translate(0 -5)'}>
        <path className="si-axis" pathLength={1} d="M7 6 V40.5 H59" {...AUX} strokeOpacity={0.6} strokeWidth={0.9} />
        <g className="si-curves">
          <path className="si-curve-a" pathLength={1} d="M8.5 39.5 C 15 18, 26 10.5, 58 8.5" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" />
          <path className="si-curve-b" pathLength={1} d="M8.5 39.5 C 20 28, 34 21, 58 17.5" stroke="currentColor" strokeOpacity={0.5} strokeWidth={1.1} strokeLinecap="round" />
        </g>
      </g>
      {right ? (
        <g className="si-legend">
          <rect x={35} y={25} width={21} height={12} rx={1.8} fill="var(--color-surface)" />
          <rect className="si-amber" x={35} y={25} width={21} height={12} rx={1.8} fill="var(--color-warn)" fillOpacity={0.12} stroke="var(--color-warn)" strokeWidth={0.9} />
          <path d="M38 29 H42" stroke="currentColor" strokeWidth={1.4} strokeLinecap="round" />
          <path d="M44 29 H52.5" stroke="currentColor" strokeOpacity={0.35} strokeWidth={1.1} strokeLinecap="round" />
          <path d="M38 33.2 H42" stroke="currentColor" strokeOpacity={0.5} strokeWidth={1.1} strokeLinecap="round" />
          <path d="M44 33.2 H51" stroke="currentColor" strokeOpacity={0.35} strokeWidth={1.1} strokeLinecap="round" />
        </g>
      ) : (
        <g className="si-legend">
          <rect x={15} y={38.5} width={36} height={8} rx={1.8} fill="var(--color-surface)" />
          <rect className="si-amber" x={15} y={38.5} width={36} height={8} rx={1.8} fill="var(--color-warn)" fillOpacity={0.12} stroke="var(--color-warn)" strokeWidth={0.9} />
          <path d="M18.5 42.5 H22.5" stroke="currentColor" strokeWidth={1.4} strokeLinecap="round" />
          <path d="M24.5 42.5 H31" stroke="currentColor" strokeOpacity={0.35} strokeWidth={1.1} strokeLinecap="round" />
          <path d="M35 42.5 H39" stroke="currentColor" strokeOpacity={0.5} strokeWidth={1.1} strokeLinecap="round" />
          <path d="M41 42.5 H47.5" stroke="currentColor" strokeOpacity={0.35} strokeWidth={1.1} strokeLinecap="round" />
        </g>
      )}
    </svg>
  )
}

/** 收尾回顾的小勾（18 × 18）：带一处小缺口的细圆环顺时针画合，再勾出对勾、轻轻一弹（`index` 决定先后） */
export function RecapCheck({ index }: { index: number }) {
  return (
    <svg viewBox="0 0 18 18" className="story-icon story-icon-check block size-[18px] shrink-0 overflow-visible" fill="none" aria-hidden style={v(index)}>
      <path className="si-ring" pathLength={1} d="M12.6 2.6 A7.4 7.4 0 1 1 9.65 1.63" stroke="currentColor" strokeOpacity={0.4} strokeWidth={1.1} strokeLinecap="round" />
      <path className="si-tick" pathLength={1} d="M5.6 9.3 L8 11.6 L12.6 6.6" stroke="var(--color-warn)" strokeWidth={1.65} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}
