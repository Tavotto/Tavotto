/**
 * 中间省略（路径与长文件名共用的唯一算法）。
 *
 * 规则：放得下就完整显示；放不下时保住开头和结尾、中间用「…」，像手机号只遮中间。
 * 尾部截断（`Q4-board-deck-fi…`）和左截断（`…chpad/e2e/figures`）都会让不同的项分不清，不许用。
 *
 *   * 文件名（`kind: 'name'`）：头 + `…` + 尾；尾部至少带住扩展名与扩展名前几个字符
 *     （`Q4-boar…final-v3.pdf`），其余宽度按头 : 尾 ≈ 11 : 9 分。
 *   * 路径（`kind: 'path'`）：按分隔符（`/` 与 `\`）断开，最后一段完整保住；先保开头一两级
 *     （盘符 / 用户目录那一侧），其余从中间往外丢，丢掉的部分写成一个 `/…`：
 *     `/Users/me/…/figures/fig2.pdf`。最后一段自己放不下时，对它做文件名式的头尾保留。
 *
 * 量宽由调用方传入（canvas `measureText`、或测试里的定宽），这里不碰 DOM，所以中文、
 * 等宽字体、比例字体都走同一套：只要 `measure` 量得准，结果就刚好放进盒宽。
 */

export type EllipsisKind = 'name' | 'path'

const ELLIPSIS = '…'

/** 按用户感知的字符切（组合字符 / emoji 不被劈开）；没有 Intl.Segmenter 时退回码点。 */
export function splitChars(text: string): string[] {
  const Seg = (Intl as unknown as { Segmenter?: new (l?: string, o?: { granularity: 'grapheme' }) => { segment(s: string): Iterable<{ segment: string }> } }).Segmenter
  if (Seg) return Array.from(new Seg(undefined, { granularity: 'grapheme' }).segment(text), (s) => s.segment)
  return Array.from(text)
}

/** 扩展名（含点）；点在开头（`.gitignore`）或过长（> 8，多半不是扩展名）都不算。 */
function extensionOf(chars: string[]): number {
  const s = chars.join('')
  const m = /\.[A-Za-z0-9]{1,8}$/.exec(s)
  if (!m || m.index === 0) return 0
  return splitChars(m[0]).length
}

type Measure = (s: string) => number

/**
 * 文件名 / 单段文字的头尾保留。`minTail` = 尾部至少保留的字符数（含扩展名）；不给就按扩展名 + 4 个字符。
 * 返回值保证 `measure(result) <= width`，除非连 `…` 加一个字都放不下（此时仍返回最小形态）。
 */
export function ellipsizeName(text: string, measure: Measure, width: number, minTail?: number): string {
  if (measure(text) <= width) return text
  const chars = splitChars(text)
  const n = chars.length
  const ext = extensionOf(chars)
  const floorTail = Math.min(n - 1, Math.max(1, minTail ?? ext + 4))
  const build = (k: number): string => {
    // k = 保留的字符总数（头 + 尾）；尾 ≈ 45%，但不少于 floorTail
    const tail = Math.min(k - 1, Math.max(floorTail, Math.round(k * 0.45)))
    const head = Math.max(1, k - tail)
    return chars.slice(0, head).join('') + ELLIPSIS + chars.slice(n - tail).join('')
  }
  let lo = 2
  let hi = n - 1
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2)
    if (measure(build(mid)) <= width) lo = mid
    else hi = mid - 1
  }
  // measure 不一定单调（比例字体）：向下找第一个放得下的
  for (let k = lo; k >= 2; k--) {
    const s = build(k)
    if (measure(s) <= width) return s
  }
  // 连 2 个字都放不下：只留 `…` + 尾部最后一个字，再不行就是 `…`
  const last = ELLIPSIS + chars[n - 1]
  return measure(last) <= width ? last : ELLIPSIS
}

/** `/a/b/c` → [`/a`,`/b`,`/c`]；`C:\x\y` → [`C:`,`\x`,`\y`]；末尾的分隔符并进最后一段。 */
export function pathUnits(path: string): string[] {
  const units = path.split(/(?=[\\/])/).filter((u) => u !== '')
  // 只有分隔符的单元（`/`、`//`、尾部 `/`）并进相邻一段，免得单独占一级
  const out: string[] = []
  for (const u of units) {
    if (/^[\\/]+$/.test(u) && out.length) out[out.length - 1] += u
    else out.push(u)
  }
  if (out.length > 1 && /^[\\/]+$/.test(out[0]!)) {
    out[1] = out[0]! + out[1]
    out.shift()
  }
  return out
}

function sepOf(unit: string): string {
  const m = /^[\\/]/.exec(unit)
  return m ? m[0] : '/'
}

/**
 * 路径的中间省略。至少保住「开头一级 + 最后一级」；剩余宽度**优先给靠近末尾的上级目录**
 * （末尾的上级最能区分项目），一级一级往上加整段；放不下的那一段对它做头尾保留来填满剩余宽度
 * （`/private/…/第三章…实验/figures`），剩余宽度连 4 个有意义的字都放不下才不显示这一段；
 * 紧挨着的上级已完整显示时，更上面的级别只加整段、不留残片（右边允许留一点空）；
 * 还有空就把开头多留一级。
 */
export function ellipsizePath(path: string, measure: Measure, width: number): string {
  if (measure(path) <= width) return path
  const units = pathUnits(path)
  const n = units.length
  if (n < 3) return ellipsizeName(path, measure, width)
  const last = units[n - 1]!
  const bare = (u: string) => u.replace(/^[\\/]+/, '')
  /** 头 h 级 + 丢弃的中间 + （可选）上一级的片段 + 尾 t 级（尾含最后一级） */
  const render = (h: number, t: number, partial: string | null): string => {
    const idx = n - t - 1 // 尾部之前紧挨着的那一级
    const head = units.slice(0, h).join('')
    const tails = units.slice(n - t).join('')
    if (partial === null) return head + sepOf(units[h]!) + ELLIPSIS + tails
    const gap = idx > h ? sepOf(units[h]!) + ELLIPSIS : ''
    return head + gap + sepOf(units[idx]!) + partial + tails
  }
  const fits = (h: number, t: number) => measure(render(h, t, null)) <= width
  if (fits(1, 1)) {
    let h = 1
    let t = 1
    // 1. 尾部整段往上加，能加几级加几级
    while (h + t + 1 < n && fits(h, t + 1)) t++
    // 2. 只有紧挨最后一段的那一级上级整段放不下（t === 1）时，才对它做头尾保留、填满剩余宽度（至少 4 个有意义的字）；
    //    这一级已完整时，更上面的级别只加整段，放不下就停，不显示残片
    const idx = n - t - 1
    if (t === 1 && idx >= h) {
      const overhead = measure(render(h, t, ''))
      const budget = width - overhead
      if (budget >= measure('0000…')) {
        const p = ellipsizeName(bare(units[idx]!), measure, budget, 2)
        if (splitChars(p).length >= 5 && measure(render(h, t, p)) <= width) return render(h, t, p)
      }
    }
    // 3. 还有空：开头多留一级
    while (h + t + 1 < n && fits(h + 1, t)) h++
    return render(h, t, null)
  }
  // 「开头一级 + … + 最后一级」都放不下：最后一级本身太长，对它做头尾保留，开头一级能留就留
  const first = units[0]!
  const room = (head: string) => width - measure(head + sepOf(units[1]!) + ELLIPSIS + sepOf(last))
  const sample = measure('0'.repeat(10))
  if (room(first) >= sample) {
    return first + sepOf(units[1]!) + ELLIPSIS + sepOf(last) + ellipsizeName(bare(last), measure, room(first))
  }
  const prefix = ELLIPSIS + sepOf(last)
  return prefix + ellipsizeName(bare(last), measure, width - measure(prefix))
}

export function ellipsize(text: string, kind: EllipsisKind, measure: Measure, width: number, minTail?: number): string {
  return kind === 'path' ? ellipsizePath(text, measure, width) : ellipsizeName(text, measure, width, minTail)
}
