import type { CSSProperties, ReactNode } from 'react'

/** 字体样张：画的是字形，不是文案 */
const SPECIMEN = 'Aa'

const isColor = (v: unknown): v is string => typeof v === 'string' && /^#[0-9a-f]{3,8}$/i.test(v)
const first = (v: unknown) => (Array.isArray(v) ? String(v[0]) : String(v))
const isBold = (v: unknown) => /^(bold|semibold|heavy|black)$/.test(String(v)) || Number(v) >= 600

const DASH: Record<string, string> = { '--': '5 3', dashed: '5 3', ':': '1.2 2.6', dotted: '1.2 2.6', '-.': '6 2.5 1.2 2.5', dashdot: '6 2.5 1.2 2.5' }

/** 样张没有底色：近黑 / 近白换成随主题的墨色，深浅两种界面都看得见 */
function legible(c: string): string {
  const h = c.length < 7 ? c.slice(1, 4).split('').map((x) => x + x).join('') : c.slice(1, 7)
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16))
  const y = 0.3 * r + 0.59 * g + 0.11 * b
  return y < 40 ? 'var(--color-ink)' : y > 235 ? 'var(--color-ink-4, var(--color-ink-3))' : c
}

/** 一个元素的小样张：按 `v(prop)` 给的值画。没有底色块；颜色数组 = 按次序的多种颜色 */
export function ElementSample({ role, v }: { role: string; v: (p: string) => unknown }) {
  const num = (p: string, d: number) => (typeof v(p) === 'number' ? (v(p) as number) : d)
  const at = (p: string, k: number) => { const x = v(p); return Array.isArray(x) && isColor(x[k % x.length]) ? legible(x[k % x.length] as string) : col(p) }
  const col = (p: string, d = 'var(--color-ink-2)') => { const x = v(p), c = Array.isArray(x) ? x[0] : x; return isColor(c) ? legible(c) : d }
  const w = (p: string, d = 1) => Math.min(4, Math.max(0.6, num(p, d) * 1.3))
  const svg = (children: ReactNode) => <svg viewBox="0 0 44 36" className="h-full w-full" fill="none" aria-hidden>{children}</svg>
  let body: ReactNode
  if (['title', 'axis_label', 'text', 'legend_text', 'ticklabel'].includes(role)) {
    const css: CSSProperties = {
      fontFamily: v('fontfamily') ? (Array.isArray(v('fontfamily')) ? (v('fontfamily') as string[]) : [first(v('fontfamily'))]).map((f) => (/^(serif|sans-serif|monospace|cursive)$/.test(f) ? f : `"${f}"`)).join(',') : undefined,
      fontWeight: isBold(v('weight')) ? 700 : 400,
      fontStyle: v('style') && v('style') !== 'normal' ? 'italic' : undefined,
      color: col('color', 'var(--color-ink)'),
      fontSize: Math.min(22, Math.max(12, num('fontsize', 8) * 2)),
    }
    body = <span style={css} className="leading-none">{SPECIMEN}</span>
  } else if (role === 'line' || role === 'errorbar' || role === 'linecoll') {
    const mk = v('marker') && !/^(none|)$/i.test(first(v('marker')))
    body = svg(<>
      <path d={role === 'errorbar' ? 'M22 7V29M16 7H28M16 29H28' : 'M5 27C14 26 16 11 39 9'} stroke={col('color')} strokeWidth={w('linewidth', 1.2)} strokeDasharray={DASH[first(v('linestyle'))]} strokeLinecap="round" />
      {mk && [[5, 27], [19, 17.5], [39, 9]].map(([x, y]) => <circle key={x} cx={x} cy={y} r={2.4} fill={col('color')} />)}
    </>)
  } else if (role === 'scatter') {
    body = svg([[10, 25], [17, 19], [23, 22], [28, 13], [36, 10]].map(([x, y]) => <circle key={x} cx={x} cy={y} r={2.8} fill={at('facecolor', 0)} />))
  } else if (role === 'bar_series' || role === 'bar') {
    body = svg([[5, 18], [14, 9], [23, 21], [32, 13]].map(([x, y], k) => <rect key={x} x={x} y={y} width={7} height={30 - y} fill={at('facecolor', k)} stroke={col('edgecolor', 'none')} strokeWidth={w('linewidth', 0.6)} />))
  } else if (role === 'ticks') {
    const d = first(v('direction')), out = d !== 'in' ? 5 : 0, inn = d !== 'out' ? 5 : 0
    body = svg(<path d={`M7 22H37${[12, 22, 32].map((x) => `M${x} ${22 - inn}V${22 + out}`).join('')}`} stroke={col('color')} strokeWidth={w('width', 0.9)} />)
  } else if (role === 'legend') {
    body = svg(<>
      {v('frameon') !== false && <rect x={6} y={7} width={32} height={22} rx={2} stroke={col('edgecolor', 'var(--color-ink-3)')} />}
      <path d="M11 14H19M11 22H19" stroke="var(--color-ink-2)" strokeWidth={1.6} /><path d="M23 14H33M23 22H30" stroke="var(--color-ink-3)" strokeWidth={1.6} />
    </>)
  } else if (role === 'colorbar') {
    body = svg(<rect x={17} y={6} width={10} height={24} fill="var(--color-ink-3)" stroke="var(--color-ink)" strokeWidth={w('outline_width', 0.8)} />)
  } else {
    body = svg(<rect x={9} y={7} width={26} height={22} fill={role === 'axes' || role === 'figure' ? 'none' : col('facecolor', 'none')} stroke={col('spine_color')} strokeWidth={w('spine_linewidth', 0.9)} />)
  }
  return <span className="pointer-events-none relative flex h-9 w-11 shrink-0 items-center justify-center overflow-hidden">{body}</span>
}
