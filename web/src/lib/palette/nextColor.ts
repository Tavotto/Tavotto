/**
 * 新建配色里「再加一种」给什么颜色（ADR 0210 修订 2026-12-24）：从已有的颜色推出来，与它们成一套，又看得出是新的一种。
 *
 * 在 OKLCH 里取：分类配色沿用平均明度与彩度，换到离已有颜色最远的色相；数值配色从末端接着走，明度继续朝同一个方向。
 */
import { deltaE, hexToRgb01 } from './cvd'

type Lch = [number, number, number]

const toLinear = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
const toGamma = (c: number) => (c <= 0.0031308 ? c * 12.92 : 1.055 * c ** (1 / 2.4) - 0.055)

function toLch(hex: string): Lch {
  const [r, g, b] = (hexToRgb01(hex) ?? [0, 0, 0]).map(toLinear)
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, Math.hypot(A, B), (Math.atan2(B, A) * 180) / Math.PI]
}

/** 超出 sRGB 就减彩度，色相与明度不变 */
function toHex([L, C, h]: Lch): string {
  for (let c = C; ; c -= 0.005) {
    const a = Math.max(0, c) * Math.cos((h * Math.PI) / 180)
    const b = Math.max(0, c) * Math.sin((h * Math.PI) / 180)
    const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3
    const rgb = [
      4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
      -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
      -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
    ]
    if (c <= 0 || rgb.every((v) => v >= -0.0005 && v <= 1.0005)) {
      return `#${rgb.map((v) => Math.round(Math.min(1, Math.max(0, toGamma(Math.max(0, v)))) * 255).toString(16).padStart(2, '0')).join('')}`
    }
  }
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))
const mean = (xs: readonly number[]) => xs.reduce((a, b) => a + b, 0) / xs.length

export function nextColor(colors: readonly string[], use: 'categorical' | 'colormap'): string {
  const lch = colors.map(toLch)
  if (use === 'colormap') {
    const [L, C, h] = lch[lch.length - 1]
    const before = lch[lch.length - 2]?.[0] ?? 0.5
    // 走到头（太暗 / 太亮）就折回来，否则加出来的与末端一个样
    const down = L <= before ? L > 0.3 : L > 0.88
    return toHex([clamp(L + (down ? -0.16 : 0.16), 0.15, 0.95), Math.max(C, 0.07), h + 25])
  }
  const L = clamp(mean(lch.map((x) => x[0])), 0.5, 0.75)
  const C = clamp(mean(lch.map((x) => x[1])), 0.08, 0.16)
  let best = ''
  let far = -1
  for (let h = 0; h < 360; h += 15) {
    for (const l of [L, L - 0.12, L + 0.12]) {
      const hex = toHex([l, C, h])
      const near = Math.min(...colors.map((c) => deltaE(c, hex)))
      if (near > far) [best, far] = [hex, near]
    }
  }
  return best
}
