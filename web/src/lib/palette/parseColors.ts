/**
 * 用户粘贴 / 导入的配色 → 一串 `#rrggbb`（#1487）。认得的写法：
 *
 * - 任意文字里的 hex（`#1B9E77`、`#abc`、带引号的 `'1B9E77'`）与 `rgb(…)`：R / Python 向量、CSS、调色网站复制来的都是它；
 * - 一行一个颜色的数字表（.txt / .csv / GIMP .gpl），0–1 或 0–255；四列时表头写明位置、或第一列递增且末列
 *   不是清一色的不透明（1 / 255）= 位置 + 颜色，其余按 RGBA（matplotlib 打出来的就是这种）；
 * - GMT .cpt、ParaView .json（`RGBPoints`）、Plotly 的 `[[位置, 颜色], …]`、本产品导出的配色；
 * - 微软 RIFF .pal。
 *
 * 认不出就回 null，不猜一半：混着坏行的数字表整份不收。位置不等距、分段不等宽的重采样成等距（写进图里的定义只有等距色标）。
 */
import { MAX_COLORS, MAX_PALETTE_NAME } from './colormapValue'

export interface ParsedColors {
  colors: string[]
  /** 文件自己写的名字 */
  name?: string
  /** 来源写明了过渡方式：true = 每个颜色一格（.cpt 的分段色表、导出的配色），没写就不带 */
  discrete?: boolean
}

type Rgb = [number, number, number]
const byte = (n: number) => Math.max(0, Math.min(255, Math.round(n)))
const toHex = (c: Rgb) => `#${c.map((n) => byte(n).toString(16).padStart(2, '0')).join('')}`
const fromHex = (h: string): Rgb => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)) as Rgb

/** 色标插值成 `count` 个等距颜色 */
function resample(at: readonly number[], rgb: readonly Rgb[], count: number): string[] {
  const lo = at[0]
  const span = at[at.length - 1] - lo
  let k = 0
  return Array.from({ length: count }, (_, i) => {
    const x = lo + (span * i) / (count - 1)
    while (k < at.length - 2 && at[k + 1] <= x) k++
    const w = at[k + 1] > at[k] ? Math.max(0, Math.min(1, (x - at[k]) / (at[k + 1] - at[k]))) : 1
    return toHex(rgb[k].map((v, c) => v + (rgb[k + 1][c] - v) * w) as Rgb)
  })
}

/** 带位置的色标 → 等距色标；本来就等距的原样 */
function even(at: readonly number[], rgb: readonly Rgb[]): string[] | null {
  if (at.length < 2 || at.some((x, i) => !Number.isFinite(x) || (i > 0 && x < at[i - 1])) || at[at.length - 1] <= at[0]) return null
  const step = (at[at.length - 1] - at[0]) / (at.length - 1)
  const regular = at.every((x, i) => Math.abs(x - at[0] - i * step) <= step * 0.02)
  return regular && at.length <= MAX_COLORS ? rgb.map(toHex) : resample(at, rgb, MAX_COLORS)
}

/** 0–1 还是 0–255 由整份的最大值定：逐行判会把 0–255 表里的 (0, 1, 1) 看成纯青色 */
function scaled(rows: readonly number[][]): Rgb[] | null {
  const all = rows.flat()
  if (!all.length || all.some((n) => !Number.isFinite(n) || n < 0 || n > 255)) return null
  const k = Math.max(...all) <= 1 ? 255 : 1
  return rows.map((r) => r.map((n) => n * k) as Rgb)
}

function fromRows(rows: readonly number[][], positioned = false): string[] | null {
  if (rows.length < 2) return null
  const width = rows[0].length
  if (rows.some((r) => r.length !== width)) return null
  if (width === 3) return scaled(rows)?.map(toHex) ?? null
  if (width !== 4) return null
  // 四列既可能是「位置 + 颜色」，也可能是 RGBA（不收透明度）：红通道递增的 RGBA 与位置列长得一样，
  // 所以末列整列不透明的按 RGBA 认，除非表头写明了第一列是位置
  const opaque = (rows[0][3] === 1 || rows[0][3] === 255) && rows.every((r) => r[3] === rows[0][3])
  if ((positioned || !opaque) && rows.every((r, i) => i === 0 || r[0] > rows[i - 1][0])) {
    const rgb = scaled(rows.map((r) => r.slice(1)))
    return rgb && even(rows.map((r) => r[0]), rgb)
  }
  return scaled(rows.map((r) => r.slice(0, 3)))?.map(toHex) ?? null
}

const HEX_HASH = /#([0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3})(?![0-9a-z])/gi
/** 不带 # 的六位：要么在引号里，要么整段文字只有这种写法 */
const HEX_BARE = /^[\s,;'"[\]()]*(?:[0-9a-f]{6}[\s,;'"[\]()]+)*[0-9a-f]{6}[\s,;'"[\]()]*$/i
const RGB_FN = /rgba?\(\s*(\d+(?:\.\d+)?)[\s,]+(\d+(?:\.\d+)?)[\s,]+(\d+(?:\.\d+)?)[^)]*\)/gi

function fromTokens(text: string): string[] {
  const found: { at: number; hex: string }[] = []
  for (const m of text.matchAll(HEX_HASH)) {
    const h = m[1].length === 3 ? m[1].replace(/./g, '$&$&') : m[1].slice(0, 6)
    found.push({ at: m.index, hex: `#${h.toLowerCase()}` })
  }
  for (const m of text.matchAll(RGB_FN)) found.push({ at: m.index, hex: toHex([+m[1], +m[2], +m[3]]) })
  if (found.length) return found.sort((a, b) => a.at - b.at).map((f) => f.hex)
  return HEX_BARE.test(text) ? (text.match(/[0-9a-f]{6}/gi) ?? []).map((h) => `#${h.toLowerCase()}`) : []
}

const NUM = /^[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?$/i
const numbersOf = (line: string) => line.split(/[\s,;/|]+/).filter(Boolean)
const POSITION_HEADER = /^["']?(x|z|t|pos|position|value|stop|offset|位置)["']?$/i

function fromTable(text: string): string[] | null {
  const rows: number[][] = []
  let positioned = false
  for (const [i, raw] of text.split(/\r?\n/).entries()) {
    const line = raw.replace(/#.*$/, '').trim()
    if (!line) continue
    const cells = numbersOf(line)
    if (!cells.every((c) => NUM.test(c))) {
      if (i === 0) {
        positioned = POSITION_HEADER.test(cells[0]) // 表头
        continue
      }
      return null
    }
    rows.push(cells.map(Number))
  }
  return fromRows(rows, positioned)
}

/** `[(0.1, 0.2, 0.3), (…)]`、`c(…)` 之外的数字元组 */
function fromTuples(text: string): string[] | null {
  const rows = [...text.matchAll(/[([]\s*([-+.\de]+(?:\s*,\s*[-+.\de]+){2,3})\s*,?\s*[)\]]/gi)].map((m) => m[1].split(',').map(Number))
  return fromRows(rows)
}

function fromGpl(text: string): ParsedColors | null {
  if (!/^GIMP Palette/i.test(text)) return null
  const rows = [...text.matchAll(/^\s*(\d{1,3})\s+(\d{1,3})\s+(\d{1,3})(?:\s|$)/gm)].map((m) => [+m[1], +m[2], +m[3]] as Rgb)
  // .gpl 恒为 0–255，不按最大值猜
  return rows.length ? { colors: rows.map(toHex), name: /^Name:\s*(.+)$/m.exec(text)?.[1].trim() } : null
}

interface Band {
  from: number
  to: number
  rgb: Rgb
}

/**
 * 分段色表 → 等宽的格：本来就等宽的一段一格；不等宽的取最少的格数让每条分界都落在格边上，
 * 上限内对不齐就按上限取。每格的颜色看格中点落在哪一段，不插值
 */
function evenBands(bands: readonly Band[]): string[] | null {
  if (bands.some((b, i) => b.to < b.from || (i > 0 && b.from < bands[i - 1].from))) return null
  const lo = bands[0].from
  const span = bands[bands.length - 1].to - lo
  if (!(span > 0)) return null
  // 有宽度的段至少占一格：不然极窄的一段会被「对齐到 0 格」吞掉
  const fits = (n: number) =>
    bands.every((b) => {
      const end = ((b.to - lo) / span) * n
      return Math.abs(end - Math.round(end)) <= 1e-6 && (b.to === b.from || Math.round(end) > Math.round(((b.from - lo) / span) * n))
    })
  let count = bands.length
  while (count < MAX_COLORS && !fits(count)) count++
  count = Math.min(count, MAX_COLORS)
  let k = 0
  return Array.from({ length: count }, (_, i) => {
    const x = lo + (span * (i + 0.5)) / count
    while (k < bands.length - 1 && bands[k + 1].from <= x) k++
    return toHex(bands[k].rgb)
  })
}

/** GMT .cpt：每行 `z0 颜色 z1 颜色`，颜色写成 `r g b` 或 `r/g/b`（恒为 0–255） */
function fromCpt(text: string): ParsedColors | null {
  if (/COLOR_MODEL\s*=\s*\+?(HSV|CMYK)/i.test(text)) return null
  const at: number[] = []
  const rgb: Rgb[] = []
  let flat = true
  const bands: Band[] = []
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.replace(/#.*$/, '').replace(/;.*$/, '').trim()
    if (!line || /^[BFN]\s/i.test(line)) continue
    const cells = numbersOf(line)
    const n = cells.slice(0, 8).map(Number)
    if (n.length < 8 || n.some((x) => !Number.isFinite(x))) return null
    const [a, b] = [n.slice(1, 4) as Rgb, n.slice(5, 8) as Rgb]
    if ([...a, ...b].some((x) => x < 0 || x > 255)) return null
    if (a.join() !== b.join()) flat = false
    bands.push({ from: n[0], to: n[4], rgb: a })
    at.push(n[0], n[4])
    rgb.push(a, b)
  }
  if (!bands.length) return null
  if (flat) {
    const colors = evenBands(bands)
    return colors && { colors, discrete: true }
  }
  // 前一段的终点就是后一段的起点时只留一个
  const keep = at.map((x, i) => i === 0 || i % 2 === 1 || x !== at[i - 1] || rgb[i].join() !== rgb[i - 1].join())
  const colors = even(at.filter((_, i) => keep[i]), rgb.filter((_, i) => keep[i]))
  return colors && { colors }
}

const str = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : undefined)

function fromJson(v: unknown, depth = 0): ParsedColors | null {
  if (depth > 4 || !v || typeof v !== 'object') return null
  if (Array.isArray(v)) {
    if (v.length && v.every((x) => typeof x === 'string')) {
      const each = v.map((x) => fromTokens(x))
      return each.every((c) => c.length === 1) ? { colors: each.flat() } : null
    }
    // Plotly：[[0, 'rgb(…)'], [1, '#…']]
    if (v.length >= 2 && v.every((x) => Array.isArray(x) && x.length === 2 && typeof x[0] === 'number' && typeof x[1] === 'string')) {
      const hex = v.map((x) => fromTokens(x[1])[0])
      const colors = hex.every(Boolean) ? even(v.map((x) => x[0]), hex.map(fromHex)) : null
      return colors && { colors }
    }
    if (v.length >= 2 && v.every((x) => Array.isArray(x) && x.every((n) => typeof n === 'number'))) {
      const colors = fromRows(v as number[][])
      return colors && { colors }
    }
    return v.length ? fromJson(v[0], depth + 1) : null
  }
  const o = v as Record<string, unknown>
  const name = str(o.display_name) ?? str(o.Name) ?? str(o.name)
  // ParaView：[x, r, g, b, x, r, g, b, …]，颜色恒为 0–1
  if (Array.isArray(o.RGBPoints) && o.RGBPoints.length >= 8 && o.RGBPoints.length % 4 === 0 && o.RGBPoints.every((n) => typeof n === 'number')) {
    const p = o.RGBPoints as number[]
    const idx = Array.from({ length: p.length / 4 }, (_, i) => i * 4)
    const colors = even(idx.map((i) => p[i]), idx.map((i) => [p[i + 1] * 255, p[i + 2] * 255, p[i + 3] * 255]))
    return colors && { colors, name }
  }
  for (const key of ['colors', 'stops', 'palette', 'data']) {
    const hit = fromJson(o[key], depth + 1)
    if (hit) return { ...hit, name: name ?? hit.name, ...(typeof o.discrete === 'boolean' ? { discrete: o.discrete } : {}) }
  }
  return null
}

function finish(p: ParsedColors | null): ParsedColors | null {
  if (!p || !p.colors.length) return null
  const colors = p.colors.length > MAX_COLORS ? resample(p.colors.map((_, i) => i), p.colors.map(fromHex), MAX_COLORS) : p.colors
  const name = p.name?.slice(0, MAX_PALETTE_NAME)
  return { colors, ...(name ? { name } : {}), ...(p.discrete === undefined ? {} : { discrete: p.discrete }) }
}

export function parseColors(text: string, fileName = ''): ParsedColors | null {
  const body = text.replace(/^\uFEFF/, '').trim()
  if (!body) return null
  if (/^[[{]/.test(body)) {
    try {
      return finish(fromJson(JSON.parse(body)))
    } catch {
      /* 不是 JSON（Python 列表用单引号、元组）：按文字认 */
    }
  }
  const gpl = fromGpl(body)
  if (gpl) return finish(gpl)
  if (/\.cpt$/i.test(fileName)) return finish(fromCpt(body))
  const tokens = fromTokens(body)
  if (tokens.length) return finish({ colors: tokens })
  const rows = fromTable(body) ?? fromTuples(body)
  return finish(rows && { colors: rows })
}

/** 微软 RIFF .pal：`RIFF….PAL data` 之后是 u16 版本、u16 个数、每个 4 字节 r g b flags */
function parseRiffPal(b: Uint8Array): ParsedColors | null {
  const tag = (i: number) => String.fromCharCode(...b.subarray(i, i + 4))
  if (b.length < 24 || tag(0) !== 'RIFF' || tag(8) !== 'PAL ' || tag(12) !== 'data') return null
  const n = b[22] | (b[23] << 8)
  if (!n || 24 + n * 4 > b.length) return null
  return finish({ colors: Array.from({ length: n }, (_, i) => toHex([b[24 + i * 4], b[25 + i * 4], b[26 + i * 4]])) })
}

/** 一个文件最多读多大：配色文件都是几 KB，选错了大文件不必整份读进来 */
export const MAX_PALETTE_FILE = 4 * 1024 * 1024
export const PALETTE_FILE_ACCEPT = '.json,.txt,.csv,.tsv,.cpt,.gpl,.pal,.rgb,.hex'

export async function parseColorFile(file: File): Promise<ParsedColors | null> {
  if (file.size > MAX_PALETTE_FILE) return null
  const bytes = new Uint8Array(await file.arrayBuffer())
  const got = parseRiffPal(bytes) ?? parseColors(new TextDecoder().decode(bytes), file.name)
  return got && { ...got, name: got.name ?? file.name.replace(/\.[^.]+$/, '').slice(0, MAX_PALETTE_NAME) }
}
