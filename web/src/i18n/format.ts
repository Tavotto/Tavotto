/**
 * 与当前界面语言一致的数字 / 日期 / 列表格式化。
 *
 * 全部现取 `currentLocale()`，**不缓存 Intl 实例的 locale**：切语言之后同一个
 * 调用点必须给出新语言的结果。以前散在各处的 `toLocaleTimeString('zh-CN')`
 * 之类硬编码就是在这里收口的——英文界面下再出现中文日期格式是明显的漏网。
 */
import { currentLocale } from './index'

/**
 * 列表连接。中文用顿号、英文用 "a, b and c"，其余语言按 `Intl.ListFormat` 各自的写法。
 * `Intl.ListFormat` 在 Safari 14.1+ / Chrome 72+ 都有；没有就退回逗号。
 */
export function listJoin(parts: string[], type: 'conjunction' | 'disjunction' = 'conjunction'): string {
  if (parts.length <= 1) return parts[0] ?? ''
  try {
    const pieces = new Intl.ListFormat(currentLocale(), { style: 'long', type }).formatToParts(parts)
    // 中文的「和 / 或」两侧是英文包名 / 文件名时要留空格（「pandas 和 openpyxl」，不是「pandas和openpyxl」）：
    // 只在连接词紧邻 ASCII 字母数字时补，汉字之间照旧不加。收在这一处，不在每条文案里手补
    const ascii = /[A-Za-z0-9]/
    return pieces
      .map((piece, i) => {
        if (piece.type !== 'literal' || !/^[和或]$/.test(piece.value)) return piece.value
        const before = pieces[i - 1]?.value.slice(-1) ?? ''
        const after = pieces[i + 1]?.value.charAt(0) ?? ''
        return `${ascii.test(before) ? ' ' : ''}${piece.value}${ascii.test(after) ? ' ' : ''}`
      })
      .join('')
  } catch {
    // 中文（简繁）与日文的列举都用顿号；其余语言逗号加空格
    return parts.join(/^(zh|ja)/.test(currentLocale()) ? '、' : ', ')
  }
}

export function formatNumber(n: number, opts?: Intl.NumberFormatOptions): string {
  return new Intl.NumberFormat(currentLocale(), opts).format(n)
}

/**
 * 当前界面语言的小数点：中英日韩是「.」，德法西意葡俄是「,」。从 `Intl.NumberFormat` 现取（切语言后立刻跟上）。
 */
export function decimalSeparator(): string {
  try {
    return new Intl.NumberFormat(currentLocale()).formatToParts(1.5).find((p) => p.type === 'decimal')?.value ?? '.'
  } catch {
    return '.'
  }
}

/**
 * 已按 `toFixed` / `String(n)` 成文的数字串换成当前语言的小数点：位数、舍入、不分组都与原串逐字节相同，
 * 用「.」的语言（zh-CN / en-US 等）原样返回，只有用小数逗号的语言把「.」换成「,」。
 * 不直接走 `formatNumber`：`Intl` 的舍入与分组和 `toFixed` 不完全一致，一档界面的既有读数一个字节都不该变。
 * **只给界面读数用**——要被 `Number()` 读回去的串（数字框的值、比较、拼进请求）不要过这里。
 */
export function localizeDecimal(s: string): string {
  const sep = decimalSeparator()
  return sep === '.' ? s : s.replace('.', sep)
}

/** `n.toFixed(digits)` 的界面语言版（见 `localizeDecimal`）：拖动读数里的「12.5」在德语界面是「12,5」。 */
export function formatFixed(n: number, digits: number): string {
  return localizeDecimal(n.toFixed(digits))
}

/**
 * 文件 / 诊断包大小的读数：≥ 1 MiB 一位小数 MiB，≥ 1 KiB 取整 KiB（至少 1），其余 B。
 * 单位符号用二进制前缀原样（IEC 符号，不随语言换写法），只有小数点跟界面语言走。
 */
export function formatBytes(n: number): string {
  if (n >= 1024 * 1024) return `${formatFixed(n / (1024 * 1024), 1)} MiB`
  if (n >= 1024) return `${Math.max(1, Math.round(n / 1024))} KiB`
  return `${n} B`
}

/** 数字与单位之间要不要留空：字母单位留一个空格，`%` / `°` 贴着数字（SI 的写法） */
const TIGHT_UNITS = new Set(['%', '°'])

/**
 * 「数值 + 单位」全站一个写法（2026-09-14 审计 S11）。
 *
 * 此前两套并存：i18n 里 `{{x}}pt` 21 处无空格、`{{x}} mm` 22 处有空格，问题面板同一屏
 * 「7.33pt」与「1.87 mm」；en-US 又是「7.33 pt」。字母单位（pt / mm / px / ppi / cm）与
 * 数字之间一个普通空格（不用 U+00A0：用例、搜索、复制都认普通空格），`%` / `°` 不空。
 * 数字框里的单位是框内独立的一列（`NumberField unit`），不经这里。
 */
export function formatQuantity(value: string | number, unit: string): string {
  const v = typeof value === 'number' ? String(value) : value
  if (!unit) return v
  return TIGHT_UNITS.has(unit) ? `${v}${unit}` : `${v} ${unit}`
}

/**
 * 「宽 × 高 + 单位」全站一个写法（2026-09-14 二审 A8，S11 的兄弟）：`×` 两侧各一个空格，
 * 单位前一个空格——与 Finder / 预览 的「1890 × 1361」同一读法。此前 `{{w}}×{{h}} mm` 十处、
 * `{{w}} × {{h}} mm` 五处、`{{w}}×{{h}}cm` 一处并存，同一屏里素材卡与导出对话框两种写法。
 * i18n 字串里直接写 `{{w}} × {{h}} mm`（resources.test 守着），代码里拼字符串走这里。
 */
export function formatSize(w: string | number, h: string | number, unit: string): string {
  return formatQuantity(`${w} × ${h}`, unit)
}

/** 时间戳 → 本地时间（默认「日期 + 时分」）。 */
export function formatDateTime(
  ts: number | Date,
  opts: Intl.DateTimeFormatOptions = { dateStyle: 'short', timeStyle: 'short' },
): string {
  return new Intl.DateTimeFormat(currentLocale(), opts).format(ts)
}

/** 只要时分（版本列表这类同一天内的条目）。 */
export function formatTime(ts: number | Date): string {
  return new Intl.DateTimeFormat(currentLocale(), { timeStyle: 'short' }).format(ts)
}

/**
 * 「月-日 时:分」（本地时区，24 小时制，补零）：与时间线节点的默认名同一种写法（后端 `%m-%d %H:%M`），
 * 恢复卡上区分同名候选的那行小字用它。
 */
export function formatStamp(ts: number | Date): string {
  const d = new Date(ts)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** 只要日期。 */
export function formatDate(ts: number | Date): string {
  return new Intl.DateTimeFormat(currentLocale(), { dateStyle: 'medium' }).format(ts)
}

/** 只要月和日（一年之内的日子，不必写年份）。 */
export function formatMonthDay(ts: number | Date): string {
  return new Intl.DateTimeFormat(currentLocale(), { month: 'long', day: 'numeric' }).format(ts)
}

/**
 * 索引页上的「短日期」（「全部项目」的最近项目列，一列几个字）：今天 / 昨天 → 说出来；
 * 六天内 → 星期几（周二 / Tue）；更早 → 月/日（10/21，跨年才带两位年份）。按本地日历日算，不按 24 小时。
 */
export function formatShortWhen(ts: number, now: number = Date.now()): string {
  const locale = currentLocale()
  const day = (t: number) => {
    const d = new Date(t)
    return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  }
  const diff = Math.round((day(now) - day(ts)) / 86_400_000)
  if (diff <= 1) {
    const word = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(-Math.max(0, diff), 'day')
    return word.charAt(0).toLocaleUpperCase(locale) + word.slice(1)
  }
  if (diff < 7) return new Intl.DateTimeFormat(locale, { weekday: 'short' }).format(ts)
  const sameYear = new Date(ts).getFullYear() === new Date(now).getFullYear()
  return new Intl.DateTimeFormat(
    locale,
    sameYear ? { month: 'numeric', day: 'numeric' } : { year: '2-digit', month: 'numeric', day: 'numeric' },
  ).format(ts)
}

const RELATIVE_STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['second', 60],
  ['minute', 60],
  ['hour', 24],
  ['day', 7],
  ['week', 4.35],
  ['month', 12],
  ['year', Number.POSITIVE_INFINITY],
]

/**
 * 「2 小时前 / 1 天前 / 3 weeks ago」：按最大的整单位取整（最近项目的时间列）。
 * 一律数字写法（`numeric: 'always'`）：「昨天 / 上周」与同一列里的「3 天前」混排读起来参差。
 * 不到一分钟按一分钟说（「0 秒前」不是人话）；未来的时间（本机时钟被调过）同样按一分钟算。
 */
export function formatRelativeTime(ts: number, now: number = Date.now()): string {
  let value = Math.max(60, (now - ts) / 1000)
  const rtf = new Intl.RelativeTimeFormat(currentLocale(), { numeric: 'always' })
  for (const [unit, size] of RELATIVE_STEPS) {
    if (value < size) return rtf.format(-Math.floor(value), unit)
    value /= size
  }
  return rtf.format(-Math.floor(value), 'year')
}
