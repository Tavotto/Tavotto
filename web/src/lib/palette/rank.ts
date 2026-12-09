/**
 * 推荐排序（ADR 0210 §五）：哪套方案配得上这张画布此刻的这几组。
 *
 * 硬约束：色数够（每个数字槽都有颜色）；四种视觉（正常 + 红弱 / 绿弱 / 蓝黄弱）下任意两组的 CAM02-UCS
 * 色差 ≥ `MIN_DELTA_E`。过了的排前，组内按四种视觉下的最小色差从大到小；没过的排后，同样按最小色差。
 * 只有一组或没有组时谈不上撞色，全都算过，保持目录顺序（默认方案在前）。
 *
 * 次级降权（2026-12-08 修订）：用到的颜色近乎单色（色相挤在一小段、或几乎没有彩度，如 turku S 前几色
 * 的黑 / 橄榄灰）的方案，在同一档（过 / 没过硬约束）里排到不单色的方案之后。硬约束与最小色差的逻辑不变。
 */
import { DEFAULT_SCHEME, PALETTES, neutralOf, type CatalogPalette } from './catalog'
import { closestPair, contrastRatio, hexToRgb01, toUcs, type Vision } from './cvd'
import type { ColorSlot } from './colorKeys'

/** 「分得开」的门槛：CAM02-UCS 里 10 左右是并排的两条细线一眼能分开的距离 */
export const MIN_DELTA_E = 10
/** 细线、小点对白底的最低对比度（WCAG 的非文字图形 3:1） */
export const MIN_CONTRAST = 3
/** 彩度（CAM02-UCS 的 a'b' 模长）低于它的颜色不算「有色相」 */
export const MONO_CHROMA_FLOOR = 5
/** 用到的颜色平均彩度低于它：几乎是灰阶 */
export const MONO_MEAN_CHROMA = 12
/** 有色相的颜色挤在不到这个角度的一段里：近乎单色 */
export const MONO_HUE_ARC = 45
/** 少于这么多个数字槽谈不上「单色」（只有一组时没有可比的颜色；两组起就判，否则两组的画布上 turku S 的黑 / 橄榄灰仍排第一） */
export const MONO_MIN_SLOTS = 2

/** 某个槽在某套方案下的颜色；数字槽超出方案的色数就是 null（色数不够，不循环复用） */
export function colorForSlot(slot: ColorSlot, palette: CatalogPalette): string | null {
  if (slot === 'neutral') return neutralOf(palette)
  return palette.colors[slot] ?? null
}

export interface RankedPalette {
  palette: CatalogPalette
  /** 与传入的 slots 一一对应 */
  colors: (string | null)[]
  /** 色数不够：有槽拿不到颜色 */
  tooFew: boolean
  /** 四种视觉下最近的那两组（下标指向 slots）；少于两组时是 null */
  closest: { i: number; j: number; vision: Vision; deltaE: number } | null
  /** 过了硬约束 */
  fits: boolean
  /** 用到的颜色近乎单色（次级降权，不影响 `fits`） */
  mono: boolean
  /** 对白底不到 3:1 的颜色有几个（细线、小点要提示） */
  lowContrast: number
}

/** 一组颜色里有色相的那些所占的最小弧长（度）；少于两个有色相的颜色是 0 */
function hueArc(hues: number[]): number {
  if (hues.length < 2) return 0
  const h = [...hues].sort((a, b) => a - b)
  let maxGap = 360 - h[h.length - 1] + h[0]
  for (let i = 1; i < h.length; i++) maxGap = Math.max(maxGap, h[i] - h[i - 1])
  return 360 - maxGap
}

/** 近乎单色：平均彩度很低，或有色相的颜色全挤在一小段色相里（只看数字槽，中性灰不算） */
export function isNearMonochrome(colors: readonly string[]): boolean {
  if (colors.length < MONO_MIN_SLOTS) return false
  const lab = colors.map((c) => {
    const rgb = hexToRgb01(c)
    if (!rgb) return null
    const [, a, b] = toUcs(rgb)
    return { chroma: Math.hypot(a, b), hue: ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360 }
  })
  if (lab.some((x) => x === null)) return false
  const pts = lab as { chroma: number; hue: number }[]
  const mean = pts.reduce((n, p) => n + p.chroma, 0) / pts.length
  if (mean < MONO_MEAN_CHROMA) return true
  const hues = pts.filter((p) => p.chroma >= MONO_CHROMA_FLOOR).map((p) => p.hue)
  return hues.length >= 2 && hueArc(hues) < MONO_HUE_ARC
}

export function evaluate(palette: CatalogPalette, slots: readonly ColorSlot[]): RankedPalette {
  const colors = slots.map((s) => colorForSlot(s, palette))
  const tooFew = colors.some((c) => c === null)
  const present = colors.map((c) => c ?? '')
  const closest = tooFew ? null : closestPair(present)
  const fits = !tooFew && (closest === null || closest.deltaE >= MIN_DELTA_E)
  const lowContrast = colors.filter((c) => c !== null && contrastRatio(c) < MIN_CONTRAST).length
  const numeric = slots.flatMap((sl, i) => (sl === 'neutral' || colors[i] === null ? [] : [colors[i] as string]))
  const mono = !tooFew && isNearMonochrome(numeric)
  return { palette, colors, tooFew, closest, fits, mono, lowContrast }
}

const score = (r: RankedPalette): number =>
  r.tooFew ? -1 : r.closest === null ? Number.POSITIVE_INFINITY : r.closest.deltaE

/** 全目录排一遍（`Array.prototype.sort` 是稳定的：分数相同保持目录顺序） */
export function rankPalettes(
  slots: readonly ColorSlot[],
  palettes: readonly CatalogPalette[] = PALETTES,
): RankedPalette[] {
  return palettes
    .map((p) => evaluate(p, slots))
    .sort((a, b) => Number(b.fits) - Number(a.fits) || Number(a.mono) - Number(b.mono) || score(b) - score(a))
}

/**
 * 一张画布第一次建色键表时用哪套：默认方案过得了硬约束就用它（ADR 0210 §八，可改），
 * 过不了就用排第一的。
 */
export function initialScheme(
  slots: readonly ColorSlot[],
  palettes: readonly CatalogPalette[] = PALETTES,
): string {
  const def = palettes.find((p) => p.id === DEFAULT_SCHEME)
  if (def && evaluate(def, slots).fits) return def.id
  return rankPalettes(slots, palettes)[0]?.palette.id ?? DEFAULT_SCHEME
}
