/**
 * token 配对的对比度门禁（2026-09-14 审计 S2 / S10；2026-09-15 打磨批次 A 改成半透明面之后重写）。
 *
 * 面（边框 / hover / selected）从 2026-09-15 起是 ink 的半透明叠加（color-mix），落到什么底上
 * 就是什么颜色——所以这里不再读它们的 hex，而是按 sRGB 线性混合把它们**合成到每个底色上**
 * 再量。判据的主语是「合成后的那个颜色」，不是 token 字面。
 *
 * 两条有意为之的「不达标」写在明处，别再回去「修」它们：
 *   - 可编辑框静态没有边：是一块比面板深一级的底（field 对白 ≈1.14:1，2026-09-15 参考 Codex 设置页的输入框）——
 *     OpenAI apps-sdk-ui 静态 alpha-16、Claude 产品壳 10%、Codex「底 +1 级灰」都不到 3:1；
 *     3:1 由聚焦态（不透明 accent 边）承担。
 *   - selected 12% 在纸底上 ≈1.2:1——它只是「轻 tint」，选中态还要靠字重 / 对勾再说一遍（宪法第一节）。
 *
 * **两套主题各量一遍**（2026-10-07 暗色主题，宪法第二十八节）：值表有两张——浅色是 `@theme` 里的值，暗色是
 * 文件末尾 `:root[data-theme='dark']` 那一段（媒体查询那一段与它逐字相同，这里也守着）。暗色表只写变了的那几项，
 * 没写的（公式类：hover / selected / -surface…，以及「纸」）从浅色表继承、再按暗色的值重算——与浏览器在
 * `:root` 上算 `var()` 的方式一致。下面每一条配对断言都对两套主题各跑一次，主语是「这一套主题里合成后的颜色」。
 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { PIN_COLORS } from './canvas/issuePinColors'
import { PageSheet } from './canvas/PageSheet'
import { DESK_FIELD_SCOPE } from './components/ui/fieldBox'
import { canvasSelectionFor, PAPER_INK_RGB, PAPER_RGB, SEL_RGB, SELECTION_RGB } from './lib/canvasSelection'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const CSS = readFileSync(path.resolve(HERE, 'index.css'), 'utf8')

type Theme = 'light' | 'dark'
const THEMES: readonly Theme[] = ['light', 'dark']

/** `--name: value;` 一段里的全部变量（注释先剥掉；值可跨行） */
function cssVars(block: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const m of block.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/--([a-z0-9-]+):\s*([^;]+);/g)) {
    out[m[1]] = m[2].replace(/\s+/g, ' ').trim()
  }
  return out
}
const THEME_BLOCK = CSS.match(/@theme \{([\s\S]*?)\n\}/)?.[1] ?? ''
/** `:root` 里的非 @theme 变量（--color-scrim 这类）也算浅色表 */
const ROOT_BLOCK = CSS.match(/\n:root \{([\s\S]*?)\n\}/)?.[1] ?? ''
const DARK_BLOCK = CSS.match(/\n:root\[data-theme='dark'\] \{([\s\S]*?)\n\}/)?.[1] ?? ''
const DARK_MEDIA_BLOCK =
  CSS.match(
    /@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-theme='light'\]\) \{([\s\S]*?)\n {2}\}\s*\}/,
  )?.[1] ?? ''
const LIGHT_VARS = { ...cssVars(ROOT_BLOCK), ...cssVars(THEME_BLOCK) }
const DARK_VARS = cssVars(DARK_BLOCK)
/** 坐在纸上的界面那一块（`[data-on-paper]`，index.css 末尾） */
const ON_PAPER_BLOCK = CSS.match(/\n\[data-on-paper\] \{([\s\S]*?)\n\}/)?.[1] ?? ''
/** `--color-paper-ink-N: color-mix(in srgb, var(--color-paper-ink) N%, transparent)` 里的 N */
function alphaOfPaperInk(name: string): number {
  const m = (LIGHT_VARS[`color-paper-${name}`] ?? '').match(
    /^color-mix\(in srgb, var\(--color-paper-ink\) ([\d.]+)%, transparent\)$/,
  )
  if (!m) throw new Error(`没有 paper-ink 半透明叠加的 --color-paper-${name}`)
  return Number(m[1]) / 100
}
const VARS: Record<Theme, Record<string, string>> = {
  light: LIGHT_VARS,
  dark: { ...LIGHT_VARS, ...DARK_VARS },
}

function tokenIn(theme: Theme, name: string): string {
  const v = VARS[theme][`color-${name}`]
  if (!v || !/^#[0-9a-f]{6}$/i.test(v)) throw new Error(`${theme} 表里没有不透明的 --color-${name}（${v}）`)
  return v.toLowerCase()
}
/** `color-mix(in srgb, var(--color-ink) N%, transparent)` 里的 N（公式两套主题共用；墨跟着主题换） */
function alphaOfInkIn(theme: Theme, name: string): number {
  const m = (VARS[theme][`color-${name}`] ?? '').match(
    /^color-mix\(in srgb, var\(--color-ink\) ([\d.]+)%, transparent\)$/,
  )
  if (!m) throw new Error(`${theme} 表里没有 ink 半透明叠加的 --color-${name}`)
  return Number(m[1]) / 100
}
const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
const hex = (c: number[]) => '#' + c.map((v) => Math.round(v).toString(16).padStart(2, '0')).join('')
/** ink（默认界面墨）以 alpha 叠在 ground 上（sRGB 直接混合，与浏览器 color-mix in srgb 一致） */
export function over(alpha: number, ground: string, theme: Theme = 'light', inkHex?: string): string {
  const g = rgb(ground)
  const i = rgb(inkHex ?? tokenIn(theme, 'ink'))
  return hex(g.map((gv, k) => gv * (1 - alpha) + i[k] * alpha))
}
function luminance(h: string): number {
  const c = rgb(h).map((v) => v / 255)
  const f = (v: number) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
  const [r, g, b] = c.map(f)
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
export function contrast(a: string, b: string): number {
  const la = luminance(a)
  const lb = luminance(b)
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
}

/* ---- 状态色锚点派生（2026-10-07 设计审计 §1）：`color-mix(in oklab, anchor N%, base)` 在这里按 CSS Color 4
   的 oklab 插值重算，量的是**合成后的颜色**（与 ink 叠加那一族同一个主语），不是 token 字面。 ---- */
const toLin = (v: number) => {
  const c = v / 255
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
}
const fromLin = (v: number) => {
  const c = v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055
  return Math.max(0, Math.min(255, c * 255))
}
function toOklab(h: string): number[] {
  const [r, g, b] = rgb(h).map(toLin)
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ]
}
function fromOklab([L, A, B]: number[]): string {
  const l = (L + 0.3963377774 * A + 0.2158037573 * B) ** 3
  const m = (L - 0.1055613458 * A - 0.0638541728 * B) ** 3
  const s = (L - 0.0894841775 * A - 1.291485548 * B) ** 3
  return hex(
    [
      4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
      -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
      -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
    ].map(fromLin),
  )
}
/** 解析 `--color-<name>`：hex 直接回；`var(--color-x)` 跟过去；`color-mix(in oklab, A N%, B)` 按 oklab 混 */
export function resolveColor(name: string, theme: Theme = 'light'): string {
  const v = VARS[theme][`color-${name}`]
  if (!v) throw new Error(`${theme} 表里没有 --color-${name}`)
  const ref = (x: string): string => {
    x = x.trim()
    if (x === 'black') return '#000000'
    if (x === 'white') return '#ffffff'
    if (/^#[0-9a-f]{6}$/i.test(x)) return x.toLowerCase()
    const r = x.match(/^var\(--color-([a-z0-9-]+)\)$/)
    if (r) return resolveColor(r[1], theme)
    throw new Error(`解析不了的颜色：${x}`)
  }
  const mix = v.match(/^color-mix\(in oklab, (.+?) ([\d.]+)%, (.+)\)$/)
  if (mix) {
    const p = Number(mix[2]) / 100
    const a = toOklab(ref(mix[1]))
    const b = toOklab(ref(mix[3]))
    return fromOklab(a.map((x, i) => x * p + b[i] * (1 - p)))
  }
  return ref(v)
}

const GROUNDS = ['surface', 'bg', 'surface-2'] as const

for (const theme of THEMES) {
  describe(`token 配对的对比度（${theme}）`, () => {
    // 这一组里的 token / 叠加 / 派生全按这一套主题的值表算（暗色表没写的项从浅色继承、按暗色的值重算）
    const token = (name: string) => tokenIn(theme, name)
    const alphaOfInk = (name: string) => alphaOfInkIn(theme, name)
    const rc = (name: string) => resolveColor(name, theme)
    const ov = (alpha: number, ground: string) => over(alpha, ground, theme)

    it('自检：公式对得上 WCAG 的黑白 21:1；叠加 0% 等于底色、100% 等于 ink', () => {
      expect(contrast('#000000', '#ffffff')).toBeCloseTo(21, 1)
      expect(ov(0, '#ffffff')).toBe('#ffffff')
      expect(ov(1, '#ffffff')).toBe(token('ink'))
    })

    it('焦点环（accent，不透明）对白 / 纸 / surface-2 / 画布灰 / 合成后的 selected ≥3:1', () => {
      for (const g of [...GROUNDS, 'canvas']) {
        expect(contrast(token('accent'), token(g)), g).toBeGreaterThanOrEqual(3)
      }
      for (const g of GROUNDS) {
        const sel = ov(alphaOfInk('selected'), token(g))
        expect(contrast(token('accent'), sel), `selected on ${g} = ${sel}`).toBeGreaterThanOrEqual(3)
      }
    })

    it('画布上唯一的一种彩色线（sel：选框 / 参考线 / 元素框）对纸白 / 画布灰 ≥3:1（2026-09-15 打磨 · 画布 C1 / C2）', () => {
      for (const g of ['surface', 'canvas']) {
        expect(contrast(token('sel'), token(g)), g).toBeGreaterThanOrEqual(3)
      }
    })

    it('focus-ring 用的是不透明 accent，不是 color-mix 出来的透明版', () => {
      const ring = CSS.match(/@utility focus-ring \{([\s\S]*?)\}/)?.[1] ?? ''
      expect(ring).toContain('var(--color-accent)')
      expect(ring).not.toContain('color-mix')
    })

    it('focus-ring-inset 与 focus-ring 同一根 2px 不透明 accent，只是 offset 为负（内凹）', () => {
      const ring = CSS.match(/@utility focus-ring-inset \{([\s\S]*?)\}/)?.[1] ?? ''
      expect(ring).toContain('2px solid var(--color-accent)')
      expect(ring).toMatch(/outline-offset:\s*-2px/)
    })

    it('控件边界（border-control：复选框 / 单选的边框——≥3:1；开关自 2026-12-15 走 switch-*，不在此列）对白 / 纸 / surface-2 ≥3:1', () => {
      for (const g of GROUNDS) {
        expect(contrast(token('border-control'), token(g)), `border-control on ${g}`).toBeGreaterThanOrEqual(3)
      }
    })

    it('可编辑框的底：field 对白是看得见的一级台阶（≥1.1:1，有意不到 3:1，理由见文件头），hover 比静态深，聚焦边 accent 对 field / 白 ≥3:1', () => {
      const field = token('field')
      const hover = token('field-hover')
      expect(contrast(field, token('surface'))).toBeGreaterThanOrEqual(1.1)
      expect(contrast(hover, token('surface'))).toBeGreaterThan(contrast(field, token('surface')))
      for (const g of [field, hover, token('surface')]) {
        expect(contrast(token('accent'), g), `accent edge on ${g}`).toBeGreaterThanOrEqual(3)
      }
    })

    it('桌面（bg）上的可编辑框：field 本身对桌面分不出（<1.1），桌面子树把 field 重定向成白面、hover 重定向成 field-hover-desk；两档对桌面都 ≥1.1:1，hover 不比静态面更暗', () => {
      const bg = token('bg')
      // 这是重定向存在的理由：浅色里不重定向，框直接坐在桌面上就「消失」（field 对桌面约 1.04:1）；暗色本来就分得开，重定向无害
      if (theme === 'light') expect(contrast(token('field'), bg)).toBeLessThan(1.1)
      // 静态：surface（`[--color-field:var(--color-surface)]`）
      const staticBox = token('surface')
      // hover：field-hover-desk = surface 混 ink N%（`[--color-field-hover:var(--color-field-hover-desk)]`）
      const m = VARS[theme]['color-field-hover-desk']?.match(/^color-mix\(in srgb, var\(--color-ink\) ([\d.]+)%, var\(--color-surface\)\)$/)
      expect(m, `${theme} 表里 --color-field-hover-desk 不是「surface 混 ink N%」`).toBeTruthy()
      const hoverBox = over(Number(m![1]) / 100, staticBox, theme)
      expect(contrast(staticBox, bg), '静态框对桌面').toBeGreaterThanOrEqual(1.1)
      expect(contrast(hoverBox, bg), 'hover 框对桌面').toBeGreaterThanOrEqual(1.1)
      // hover 与静态仍有可感差异（> 1.02:1），且不比所在的桌面更暗
      expect(contrast(hoverBox, staticBox), 'hover 对静态框').toBeGreaterThan(1.02)
      expect(luminance(hoverBox)).toBeGreaterThan(luminance(bg))
      // 重定向串本身与「它真的挂在 DOM 根上」由 components/ui/deskFieldScope.test.tsx 渲染后判；这里只钉串的内容
      expect(DESK_FIELD_SCOPE.split(' ').sort()).toEqual([
        '[--color-field-hover:var(--color-field-hover-desk)]',
        '[--color-field:var(--color-surface)]',
      ])
    })

    it('field 底上要读的字（值 ink、占位 / 单位 / 前缀 ink-3）≥4.5:1；hover 底上也是', () => {
      for (const name of ['ink', 'ink-2', 'ink-3']) {
        for (const g of ['field', 'field-hover']) {
          expect(contrast(token(name), token(g)), `${name} on ${g}`).toBeGreaterThanOrEqual(4.5)
        }
      }
    })

    it('墨阶拉开（2026-10-07 设计审计 §1.1）：ink-2 与 ink-3 在白上至少差 1.5:1 的对比度，不再几乎同色', () => {
      expect(
        contrast(token('ink-2'), token('surface')) - contrast(token('ink-3'), token('surface')),
      ).toBeGreaterThanOrEqual(1.5)
    })

    it('交互面三档：hover < active < selected，都是 ink 的半透明叠加，selected 是 hover 的三倍（G10：两倍时并排肉眼难分「鼠标在哪」与「选的是谁」）', () => {
      const h = alphaOfInk('surface-hover')
      const a = alphaOfInk('surface-active')
      const s = alphaOfInk('selected')
      expect(h).toBeLessThan(a)
      expect(a).toBeLessThan(s)
      expect(s).toBeCloseTo(h * 3, 2)
    })

    it('要读的字（ink / ink-2 / ink-3）对白 / 桌面 / surface-2 / 画布灰 ≥4.5:1；ink 与 ink-2 在合成后的 selected 上也 ≥4.5:1', () => {
      for (const name of ['ink', 'ink-2', 'ink-3']) {
        for (const g of [...GROUNDS, 'canvas']) {
          expect(contrast(token(name), token(g)), `${name} on ${g}`).toBeGreaterThanOrEqual(4.5)
        }
      }
      for (const name of ['ink', 'ink-2']) {
        for (const g of GROUNDS) {
          const sel = ov(alphaOfInk('selected'), token(g))
          expect(contrast(token(name), sel), `${name} on selected(${g})`).toBeGreaterThanOrEqual(4.5)
        }
      }
    })

    it('自检：oklab 混色在两端等于原色，派生链跟得过 var() 与别名', () => {
      expect(fromOklab(toOklab('#c4442a'))).toBe('#c4442a')
      expect(rc('info')).toBe(token('accent'))
      expect(rc('danger-subtle')).toBe(rc('danger-surface'))
    })

    it('状态色锚点派生（danger / warn / ok / info）：-content 落在自己的 -surface 底上、白上 ≥4.5:1；锚点（图标 / 圆点）对白 / 桌面 / 自己的底 ≥3:1；-border 比 -surface 深', () => {
      for (const s of ['danger', 'warn', 'ok', 'info']) {
        const anchor = rc(s)
        const surface = rc(`${s}-surface`)
        const border = rc(`${s}-border`)
        const content = rc(`${s}-content`)
        expect(contrast(content, surface), `${s}-content on ${s}-surface`).toBeGreaterThanOrEqual(4.5)
        expect(contrast(content, token('surface')), `${s}-content on surface`).toBeGreaterThanOrEqual(4.5)
        for (const g of [token('surface'), token('bg'), surface]) {
          expect(contrast(anchor, g), `${s} anchor on ${g}`).toBeGreaterThanOrEqual(3)
        }
        expect(contrast(border, token('surface')), `${s}-border`).toBeGreaterThan(contrast(surface, token('surface')))
      }
    })

    it('代码着色七档（syntax-*）在白 / 桌面 / surface-2 上都是要读的字 ≥4.5:1', () => {
      for (const k of ['keyword', 'function', 'string', 'number', 'comment', 'type', 'builtin']) {
        for (const g of GROUNDS) {
          expect(contrast(token(`syntax-${k}`), token(g)), `syntax-${k} on ${g}`).toBeGreaterThanOrEqual(4.5)
        }
      }
    })

    it('当字用的锚点（text-danger / text-ok：红字 ghost 按钮、行内失败字）对白 ≥4.5:1；warn 锚点不当字（字一律 warn-content）', () => {
      for (const s of ['danger', 'ok']) {
        expect(contrast(rc(s), token('surface')), s).toBeGreaterThanOrEqual(4.5)
      }
    })

    it('对话框页脚的危险浅底胶囊：danger-content 在 hover 底上也 ≥4.5:1', () => {
      expect(contrast(rc('danger-content'), rc('danger-surface-hover'))).toBeGreaterThanOrEqual(4.5)
    })

    it('Tooltip 是 ink 底白字：surface 对 ink ≥4.5:1', () => {
      expect(contrast(token('surface'), token('ink'))).toBeGreaterThanOrEqual(4.5)
    })

    it('画布尺寸标注 / 拖边把手（dim，图形元素）对画布灰与 surface（标注条底）≥3:1', () => {
      for (const g of ['canvas', 'surface']) {
        expect(contrast(token('dim'), token(g)), g).toBeGreaterThanOrEqual(3)
      }
    })

    it('画布等级标记：每一档 pin 的项数字（10px）对它自己的底色 ≥4.5:1；底色对画布灰 / 纸白 ≥3:1（Codex #832）', () => {
      for (const [severity, { fill, text }] of Object.entries(PIN_COLORS)) {
        const f = rc(fill)
        expect(contrast(rc(text), f), `${severity}: ${text} on ${fill}`).toBeGreaterThanOrEqual(4.5)
        for (const g of ['surface', 'canvas']) {
          expect(contrast(f, token(g)), `${severity}: ${fill} on ${g}`).toBeGreaterThanOrEqual(3)
        }
      }
    })
  })
}

/** 任意颜色以 alpha 叠在 ground 上（sRGB，与 `color-mix(in srgb, X N%, transparent)` 落在不透明底上一致） */
const mixOver = (color: string, alpha: number, ground: string) =>
  hex(rgb(ground).map((g, k) => g * (1 - alpha) + rgb(color)[k] * alpha))
/** `color-mix(in srgb, var(--color-<x>) N%, transparent)` → [x, N/100] */
function srgbAlphaOf(theme: Theme, name: string): [string, number] {
  const m = (VARS[theme][`color-${name}`] ?? '').match(
    /^color-mix\(in srgb, var\(--color-([a-z0-9-]+)\) ([\d.]+)%, transparent\)$/,
  )
  if (!m) throw new Error(`${theme} 表里 --color-${name} 不是 srgb 半透明叠加`)
  return [m[1], Number(m[2]) / 100]
}
/** 全局 `::selection` 规则里写的字色：`color: var(--color-<x>)` → x；没写（保留原色）→ null */
const SELECTION_FG = (() => {
  const block = CSS.replace(/\/\*[\s\S]*?\*\//g, '').match(/\n\s*::selection \{([^}]*)\}/)?.[1]
  if (block === undefined) throw new Error('index.css 里找不到全局 ::selection 规则')
  const m = block.match(/(?:^|[;\s])color:\s*var\(--color-([a-z0-9-]+)\)\s*;/)
  return m ? m[1] : null
})()
/** 界面里能选中文字的底：面板 / 桌面 / 画布灰 / surface-2（转写里的代码块）/ 可编辑框与它的 hover / 浮起的 thumb */
const SELECTABLE_GROUNDS = ['surface', 'bg', 'canvas', 'surface-2', 'field', 'field-hover', 'thumb'] as const
const TEXT_VIEW = readFileSync(path.resolve(HERE, 'canvas/TextView.tsx'), 'utf8')
/** 两套主题都不变的不透明 token：纸与纸上的墨是文档内容；sel 是画在纸上的那一种彩色线（对纸白与两种画布灰都 ≥3） */
// spotlight-shade：定位舞台灯压在画布内容（纸）上的暗幕，与纸一样不跟主题走（`canvas/IssueSpotlight`）
const THEME_INVARIANT = ['paper', 'paper-ink', 'paper-highlight', 'sel', 'spotlight-shade']
/**
 * 透明页面棋盘格的深格 `--color-paper-checker`：`color-mix(in srgb, var(--color-paper-ink) N%, var(--color-paper))`
 * → 合成后的不透明颜色。第二个参数必须是纸（不透明）——写成 transparent 就会透出纸下面的画布色（Codex P2）。
 */
function paperCheckerIn(theme: Theme): string {
  return paperMixIn(theme, 'paper-checker')
}
/** 「paper-ink N% 混进纸」的不透明纸色（`paper-checker` / `paper-tint`）→ 合成后的颜色；写成混进 transparent 就抛错 */
function paperMixIn(theme: Theme, name: string): string {
  const v = VARS[theme][`color-${name}`] ?? ''
  const m = v.match(/^color-mix\(in srgb, var\(--color-paper-ink\) ([\d.]+)%, var\(--color-paper\)\)$/)
  if (!m) throw new Error(`${theme} 表里 --color-${name} 不是「paper-ink N% 混进纸」的不透明色（${v}）`)
  return mixOver(tokenIn(theme, 'paper-ink'), Number(m[1]) / 100, tokenIn(theme, 'paper'))
}
const PANEL_VIEW = readFileSync(path.resolve(HERE, 'canvas/PanelView.tsx'), 'utf8')
/** 由脚本生成占位框（`data-runtime-placeholder`）那一段源码：根元素的底与里面每一档字 */
const RUNTIME_PLACEHOLDER = (() => {
  const i = PANEL_VIEW.indexOf('data-runtime-placeholder')
  if (i < 0) throw new Error('PanelView 里找不到 data-runtime-placeholder')
  return PANEL_VIEW.slice(i, PANEL_VIEW.indexOf('\n  )\n}', i))
})()

describe('暗色主题的值表（宪法第二十八节）', () => {
  it('两段生效条件写的是同一张表：媒体查询（没选浅色）那一段与 data-theme="dark" 那一段逐字相同', () => {
    expect(Object.keys(DARK_VARS).length).toBeGreaterThan(20)
    expect(cssVars(DARK_MEDIA_BLOCK)).toEqual(DARK_VARS)
    // 两段都把原生控件切成暗色
    expect(DARK_MEDIA_BLOCK).toMatch(/color-scheme: dark;/)
    expect(DARK_BLOCK).toMatch(/color-scheme: dark;/)
  })

  it('闭集：浅色表里每个不透明颜色，暗色表要么重写、要么在「两套同值」名单里（纸 / 纸上的墨 / sel）', () => {
    const opaque = Object.entries(LIGHT_VARS)
      .filter(([k, v]) => k.startsWith('color-') && /^#[0-9a-f]{6}$/i.test(v))
      .map(([k]) => k.slice('color-'.length))
    const missing = opaque.filter((k) => !(`color-${k}` in DARK_VARS) && !THEME_INVARIANT.includes(k))
    expect(missing, '暗色表漏了的颜色').toEqual([])
  })

  it('纸不跟主题走：--color-paper / --color-paper-ink 不在暗色表里，两套主题解析出同一个值', () => {
    for (const k of ['paper', 'paper-ink']) {
      expect(DARK_VARS[`color-${k}`], k).toBeUndefined()
      expect(tokenIn('dark', k)).toBe(tokenIn('light', k))
    }
    expect(tokenIn('light', 'paper')).toBe('#ffffff')
  })

  it('透明页面的棋盘格是不透明的纸色（Codex P2）：PageSheet 的两种格子都是不透明的纸 token，深格两套主题同值、浅色观感不变', () => {
    // 读取实际纸面的底色，避免依赖共享常量声明在哪个源码文件里。
    const sheet = (transparent: boolean) => renderToStaticMarkup(createElement(PageSheet, {
      w: 80, h: 60, showGrid: false, gridSize: 5, zoom: 1, transparent,
    }))
    expect(sheet(false)).toContain('background:var(--color-paper)')
    expect(sheet(true)).toContain(
      'background:repeating-conic-gradient(var(--color-paper-checker) 0% 25%, var(--color-paper) 0% 50%)',
    )
    // 纸上的东西不跟主题走：暗色表里不重写它
    expect(DARK_VARS['color-paper-checker']).toBeUndefined()
    expect(paperCheckerIn('dark')).toBe(paperCheckerIn('light'))
    // 浅色观感不变：等于旧的「paper-ink 6% 半透明叠在白纸上」的合成色
    expect(paperCheckerIn('light')).toBe(mixOver(tokenIn('light', 'paper-ink'), 0.06, tokenIn('light', 'paper')))
  })

  it('由脚本生成的占位框是不透明的小纸片（owner 方案 A）：底 --color-paper-tint 是 paper-ink 混进纸、两套同值、浅色观感不变', () => {
    expect(RUNTIME_PLACEHOLDER).toMatch(/className="[^"]*(?<![\w-])bg-paper-tint(?![\w-])[^"]*"/)
    expect(RUNTIME_PLACEHOLDER).not.toMatch(/bg-paper-ink/)
    expect(DARK_VARS['color-paper-tint']).toBeUndefined()
    expect(paperMixIn('dark', 'paper-tint')).toBe(paperMixIn('light', 'paper-tint'))
    // 浅色观感不变：等于旧的「paper-ink 3% 半透明叠在白纸上」
    expect(paperMixIn('light', 'paper-tint')).toBe(mixOver(tokenIn('light', 'paper-ink'), 0.03, tokenIn('light', 'paper')))
  })
})

for (const theme of THEMES) {
  describe(`两套主题都要过的配对（${theme}）`, () => {
    const t = (name: string) => tokenIn(theme, name)
    const rc = (name: string) => resolveColor(name, theme)

    it('纸上的线与字：sel 对纸 ≥3:1；纸上的墨对纸 ≥4.5:1（网格、占位框的字都画在纸上）', () => {
      expect(contrast(t('sel'), t('paper'))).toBeGreaterThanOrEqual(3)
      expect(contrast(t('paper-ink'), t('paper'))).toBeGreaterThanOrEqual(4.5)
      // 纸上的二 / 三级墨（缩略图里的文字与标注线）：从 paper-ink 派生、合成到纸白上 ≥4.5:1——不是界面的 ink-2 / ink-3
      // （那两档在暗色里变浅，落在不变的白纸上只剩 1.8 / 2.8）
      for (const name of ['paper-ink-2', 'paper-ink-3']) {
        const [base, alpha] = srgbAlphaOf(theme, name)
        expect(base, name).toBe('paper-ink')
        expect(contrast(mixOver(t(base), alpha, t('paper')), t('paper')), `${name} on paper`).toBeGreaterThanOrEqual(4.5)
      }
    })

    it('由脚本生成占位框里的字（要读的说明 + 脚本名 + 提示）落在它不透明的纸底上 ≥4.5:1；底不随下面是纸还是画布而变', () => {
      const ground = paperMixIn(theme, 'paper-tint')
      const inks = [...RUNTIME_PLACEHOLDER.matchAll(/(?<![\w-])text-(paper-ink(?:-[23])?)(?:\/(\d+))?(?![\w-])/g)]
      expect(inks.length).toBeGreaterThanOrEqual(3)
      for (const [cls, name, pct] of inks) {
        let fg: string
        if (pct) fg = mixOver(t(name), Number(pct) / 100, ground)
        else if (name === 'paper-ink') fg = t(name)
        else {
          const [base, alpha] = srgbAlphaOf(theme, name)
          fg = mixOver(t(base), alpha, ground)
        }
        expect(contrast(fg, ground), `${cls} on paper-tint`).toBeGreaterThanOrEqual(4.5)
      }
    })

    it('画布浮层玻璃（glass-chrome，宪法第二十二节）：底按最坏背景合成（浅色压在纯黑的照片 / 热图上、暗色压在纸白上）后，ink ≥7:1、ink-2 ≥4.5:1、ink-3 ≥3:1（只给图标）', () => {
      // 主语：玻璃底（surface N% 半透明）合成到「最坏的那块背景」上之后的颜色——模糊把背景平均掉，真实情况比纯色温和，这里按纯色兜底
      const [base, alpha] = srgbAlphaOf(theme, 'glass-chrome')
      expect(base).toBe('surface')
      const worst = theme === 'light' ? '#000000' : t('paper')
      const ground = mixOver(t('surface'), alpha, worst)
      expect(contrast(t('ink'), ground), 'ink on glass').toBeGreaterThanOrEqual(7)
      expect(contrast(t('ink-2'), ground), 'ink-2 on glass').toBeGreaterThanOrEqual(4.5)
      expect(contrast(t('ink-3'), ground), 'ink-3 (icons) on glass').toBeGreaterThanOrEqual(3)
    })

    it('透明棋盘格的深格与纸的差别两套主题一样（看得出、但不抢图）：合成后对纸 1.05–1.2:1', () => {
      const c = contrast(paperCheckerIn(theme), t('paper'))
      expect(c).toBeCloseTo(contrast(paperCheckerIn('light'), tokenIn('light', 'paper')), 6)
      expect(c).toBeGreaterThanOrEqual(1.05)
      expect(c).toBeLessThanOrEqual(1.2)
    })

    it('浮起的 thumb（分段 / 选项格 / 开关钮）上的字 ink / ink-2 ≥4.5:1；暗色里 thumb 比面板亮（浮起靠更亮）', () => {
      for (const name of ['ink', 'ink-2']) {
        expect(contrast(t(name), rc('thumb')), `${name} on thumb`).toBeGreaterThanOrEqual(4.5)
      }
      if (theme === 'dark') expect(contrast(rc('thumb'), t('surface'))).toBeGreaterThan(1.2)
    })

    it('文字选区（::selection）：选中后的字（::selection 设的 color；没设就是原色 = 每一档正文）合成到每一种能选字的底上 ≥4.5:1', () => {
      const [base, alpha] = srgbAlphaOf(theme, 'text-selection')
      // 没写 color 时选中的字保留原色——ink / ink-2 / ink-3 都可能被选中（Codex P2：ink-3 只剩 3.65 / 3.70）
      const fgs = SELECTION_FG ? [SELECTION_FG] : ['ink', 'ink-2', 'ink-3']
      for (const g of SELECTABLE_GROUNDS) {
        const ground = rc(g)
        const sel = mixOver(rc(base), alpha, ground)
        // 选区还得看得见：合成后的底与原底至少拉开 1.3:1（不许把 tint 调到几乎透明来「过」对比度）
        expect(contrast(sel, ground), `selection visible on ${g}`).toBeGreaterThanOrEqual(1.3)
        for (const name of fgs) {
          expect(contrast(t(name), sel), `${name} on selection(${g})`).toBeGreaterThanOrEqual(4.5)
        }
      }
    })

    it('纸上改字（canvas/TextView）的文字选区自己定不透明的底：任何底（0–255 灰阶、accent、深 / 浅页面色）上选中的字 ≥4.5:1、选区与底 ≥1.3:1（Codex P2 两轮）', () => {
      // 主语：`lib/canvasSelection` 对这块底挑出的那一块选区（index.css 里的 token，按公式合成成不透明色）与配它的纸墨——
      // 字量的是对**选区底**，选区量的是对**用户的底**；不假设底是白纸，也不靠半透明 tint
      for (const cls of [
        'selection:bg-paper-selection selection:text-paper-ink',
        'selection:bg-paper-selection-deep selection:text-paper',
      ]) {
        expect(TEXT_VIEW).toContain(`'${cls}'`)
      }
      const selectionToken = (name: string, onto: 'paper' | 'paper-ink') => {
        expect(DARK_VARS[`color-${name}`], `${name} 两套主题同值（纸上的东西）`).toBeUndefined()
        const m = (VARS[theme][`color-${name}`] ?? '').match(
          new RegExp(`^color-mix\\(in srgb, var\\(--color-sel\\) ([\\d.]+)%, var\\(--color-${onto}\\)\\)$`),
        )
        if (!m) throw new Error(`--color-${name} 不是「sel N% 混进 ${onto}」的不透明色`)
        return mixOver(t('sel'), Number(m[1]) / 100, t(onto))
      }
      const PAIR = {
        light: { bg: selectionToken('paper-selection', 'paper'), ink: t('paper-ink') },
        deep: { bg: selectionToken('paper-selection-deep', 'paper-ink'), ink: t('paper') },
      }
      // lib 里的镜像与 token 同值（它拿这几个算「与底拉得开」）
      expect(hex([...PAPER_RGB])).toBe(t('paper'))
      expect(hex([...PAPER_INK_RGB])).toBe(t('paper-ink'))
      expect(hex([...SEL_RGB])).toBe(t('sel'))
      expect(hex(SELECTION_RGB.light)).toBe(PAIR.light.bg)
      expect(hex(SELECTION_RGB.deep)).toBe(PAIR.deep.bg)
      // 用户能定的底：纯黑 / 深色页面 / 深蓝 / 深红 / 纸白 / 浅色页面 / 两套 accent / 选中蓝 / 两块选区自己，外加 0–255 的灰阶
      const grounds = [
        '#000000', '#101820', '#1a2b5c', '#5c1a1a', '#ffffff', '#fff8e1', '#e8f0ff',
        '#2c73de', rc('accent'), t('sel'), PAIR.light.bg, PAIR.deep.bg,
        ...Array.from({ length: 256 }, (_, i) => hex([i, i, i])),
      ]
      for (const g of grounds) {
        const { bg, ink } = PAIR[canvasSelectionFor(g, {})]
        expect(contrast(ink, bg), `${ink} on selection over ${g}`).toBeGreaterThanOrEqual(4.5)
        expect(contrast(bg, g), `selection ${bg} visible on ${g}`).toBeGreaterThanOrEqual(1.3)
      }
    })

    it('遮罩与投影从 --color-shadow 派生，shadow 比桌面暗（暗色里遮罩是压暗、不是提亮）', () => {
      expect(srgbAlphaOf(theme, 'scrim')[0]).toBe('shadow')
      expect(contrast(t('shadow'), '#000000')).toBeLessThan(contrast(t('bg'), '#000000'))
    })

    it('坐在纸上的界面（空画布提示）：两套主题都不垫底，界面墨重定向到纸上的墨，字对纸 ≥4.5:1', () => {
      // 纸两套主题同值：暗色表里不许出现纸，否则「纸上的墨」就不再是常数
      expect(DARK_VARS['color-paper']).toBeUndefined()
      expect(DARK_VARS['color-paper-ink']).toBeUndefined()
      const onPaper = cssVars(ON_PAPER_BLOCK)
      for (const name of ['ink', 'ink-2', 'ink-3']) {
        expect(onPaper[`color-${name}`]).toBe(`var(--color-paper-${name})`)
        const ink = name === 'ink' ? t('paper-ink') : over(alphaOfPaperInk(name), t('paper'), theme, t('paper-ink'))
        expect(contrast(ink, t('paper')), `${name} on paper`).toBeGreaterThanOrEqual(4.5)
      }
      // 按钮底的三档叠加与界面同一副公式，只是墨换成纸上的墨
      for (const name of ['surface-hover', 'surface-active', 'selected']) {
        expect(onPaper[`color-${name}`]).toBe(
          VARS.light[`color-${name}`].replace('var(--color-ink)', 'var(--color-paper-ink)'),
        )
      }
    })

    it('代码注释与 ink-3 同值（注释就是三级正文）', () => {
      expect(t('syntax-comment')).toBe(t('ink-3'))
    })
  })
}

/* ---- 按钮材质（拟物键帽，2026-12-22）：字对**材质合成之后**的底色 ----
   面 = 底色上叠一条自上而下到透明的线性渐变，最坏处只在两端（顶 = 渐变色叠上去，底 = 底色本身）。
   三态 × 两端 × 浅 / 深 / 纸上，全部从 index.css 读值。 */
type Rgba = [number, number, number, number]
const paperVars = () => ({ ...VARS.dark, ...cssVars(ON_PAPER_BLOCK) })

function colorIn(vars: Record<string, string>, expr: string): Rgba {
  const x = expr.trim()
  if (x === 'black') return [0, 0, 0, 1]
  if (x === 'white') return [255, 255, 255, 1]
  if (x === 'transparent') return [0, 0, 0, 0]
  if (/^#[0-9a-f]{6}$/i.test(x)) return [...(rgb(x) as [number, number, number]), 1]
  const fn = x.match(/^rgb\((\d+) (\d+) (\d+) \/ ([\d.]+)\)$/)
  if (fn) return [Number(fn[1]), Number(fn[2]), Number(fn[3]), Number(fn[4])]
  const ref = x.match(/^var\(--([a-z0-9-]+)\)$/)
  if (ref) {
    const v = vars[ref[1]]
    if (!v) throw new Error(`没有 --${ref[1]}`)
    return colorIn(vars, v)
  }
  const mix = x.match(/^color-mix\(in (srgb|oklab), (.+?) ([\d.]+)%, (.+)\)$/)
  if (mix) {
    const p = Number(mix[3]) / 100
    const a = colorIn(vars, mix[2])
    const b = colorIn(vars, mix[4])
    if (b[3] === 0) return [a[0], a[1], a[2], a[3] * p]
    if (mix[1] === 'oklab') {
      const la = toOklab(hex(a.slice(0, 3)))
      const lb = toOklab(hex(b.slice(0, 3)))
      return colorIn(vars, fromOklab(la.map((v, i) => v * p + lb[i] * (1 - p))))
    }
    return [0, 1, 2, 3].map((i) => a[i] * p + b[i] * (1 - p)) as Rgba
  }
  throw new Error(`解析不了的颜色：${x}`)
}
const paint = (top: Rgba, ground: string) =>
  hex(rgb(ground).map((g, i) => g * (1 - top[3]) + top[i] * top[3]))

const CSS_BARE = CSS.replace(/\/\*[\s\S]*?\*\//g, '')
function one(re: RegExp): string {
  const m = CSS_BARE.match(re)
  if (!m) throw new Error(`index.css 里找不到：${re}`)
  return m[1]
}
/** `.btn-x { … }` / `.btn-x:active… { … }` 一条规则的正文 */
const rule = (name: string, state: '' | 'hover' | 'active') =>
  one(new RegExp(`\\n {2}\\.${name}${state ? `:${state}:not\\([^)]*\\)` : ''} \\{([^}]*)\\}`))
const gradientTop = (body: string) => {
  const m = body.match(/background-image: linear-gradient\((.+), transparent\);/)
  if (!m) throw new Error(`规则里没有面的渐变：${body}`)
  return m[1]
}
const utilityColor = (name: string) =>
  one(new RegExp(`@utility ${name} \\{\\s*background-color: ([^;]+);`))

describe('按钮材质：字对底色的最坏处 ≥4.5:1（渐变两端 × 三态 × 浅 / 深 / 纸上）', () => {
  const keyRest = gradientTop(rule('btn-key', ''))
  const dangerRest = gradientTop(rule('btn-danger-key', ''))
  const cases: { name: string; text: string; states: { bg: string; top: string }[] }[] = [
    {
      name: 'primary',
      text: 'var(--color-surface)',
      states: [
        { bg: 'var(--color-ink)', top: gradientTop(rule('btn-primary', '')) },
        { bg: utilityColor('bg-btn-primary-hover'), top: gradientTop(rule('btn-primary', '')) },
        { bg: utilityColor('bg-btn-primary-active'), top: gradientTop(rule('btn-primary', 'active')) },
      ],
    },
    {
      name: 'secondary',
      text: 'var(--color-ink)',
      states: [
        { bg: 'var(--color-key)', top: keyRest },
        { bg: 'var(--color-key-hover)', top: keyRest },
        { bg: 'var(--color-key-hover)', top: gradientTop(rule('btn-key', 'active')) },
      ],
    },
    {
      name: 'danger-tinted',
      text: 'var(--color-danger-content)',
      states: [
        { bg: 'var(--color-danger-surface)', top: dangerRest },
        { bg: 'var(--color-danger-surface-hover)', top: dangerRest },
      ],
    },
  ]
  const themes = { light: VARS.light, dark: VARS.dark, 纸上: paperVars() }
  for (const [theme, vars] of Object.entries(themes)) {
    for (const c of cases) {
      it(`${theme} · ${c.name}`, () => {
        const text = hex(colorIn(vars, c.text).slice(0, 3))
        for (const [i, s] of c.states.entries()) {
          const bg = hex(colorIn(vars, s.bg).slice(0, 3))
          for (const end of [bg, paint(colorIn(vars, s.top), bg)]) {
            expect(contrast(text, end), `状态 ${i}：${text} on ${end}`).toBeGreaterThanOrEqual(4.5)
          }
        }
      })
    }
  }

  it('纸上回到浅色那一份材质：暗色表改过的按钮 token 在 [data-on-paper] 里逐个写回浅色值（墨换成纸墨）', () => {
    const names = Object.keys(DARK_VARS).filter((n) => n.startsWith('btn-') || n.startsWith('color-key'))
    expect(names.length, '暗色表里一个按钮 token 都没解析到：判据恒真').toBeGreaterThanOrEqual(10)
    const paper = cssVars(ON_PAPER_BLOCK)
    for (const n of names) {
      expect(paper[n], `--${n}`).toBe(LIGHT_VARS[n]?.replace('var(--color-ink)', 'var(--color-paper-ink)'))
    }
  })

  it('纸上的危险色重新声明成浅色那一份：派生色在 :root 上按界面值算好才继承，不重写就会在白纸上出深色胶囊', () => {
    const paper = cssVars(ON_PAPER_BLOCK)
    for (const n of ['danger', 'danger-surface', 'danger-surface-hover', 'danger-border', 'danger-content']) {
      expect(paper[`color-${n}`], n).toBe(LIGHT_VARS[`color-${n}`])
    }
  })

  it('静止 / 悬停 / 按下的投影层数与内外逐层对应（对不上 box-shadow 就不插值、直接跳）', () => {
    const layers = (body: string, v: string) => {
      const m = body.match(new RegExp(`${v}:([^;]+);`))
      if (!m) return null
      // 按顶层逗号切层（color-mix( … ) 里的逗号不算）
      const out: string[] = ['']
      let depth = 0
      for (const ch of m[1]) {
        depth += ch === '(' ? 1 : ch === ')' ? -1 : 0
        if (ch === ',' && depth === 0) out.push('')
        else out[out.length - 1] += ch
      }
      return out.map((l) => (l.trim().startsWith('inset') ? 'in' : 'out'))
    }
    for (const [name, states] of [
      ['btn-primary', ['hover', 'active']],
      ['btn-key', ['hover', 'active']],
      ['btn-danger-key', ['active']],
      ['btn-quiet', ['active']],
    ] as const) {
      for (const state of states) {
        for (const v of ['--tw-inset-shadow', '--tw-shadow']) {
          const next = layers(rule(name, state), v)
          if (next) expect(next, `${name}:${state} ${v}`).toEqual(layers(rule(name, ''), v))
        }
      }
      expect(layers(rule(name, 'active'), '--tw-inset-shadow'), `${name} 按下要有内影`).not.toBeNull()
    }
  })
})
