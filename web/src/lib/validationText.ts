/**
 * 「问题在界面上怎么说」的**唯一实现**（与 `readinessText.ts`、`profileText.ts`
 * 同一条纪律）。
 *
 * 三条硬规矩：
 *
 * 1. **普通界面里不出现内部标识**。`axes_0.xlabel` / `axes_0.lines_1` /
 *    对象 id / 文件路径一个都不显示——主语说人话（「X 轴标题」「图例」
 *    「标注文字」），精确名词只出现在每行的「技术详情」里，默认收起。
 * 2. **等级不只靠颜色**。图标形状 + 文字标签 + 颜色三重表达；灰度屏与色觉
 *    障碍下同样读得出来。
 * 3. **不存翻译后的字符串**。这里全是现算的读法，问题本身存的是 message key
 *    与结构化参数（`ValidationIssue.message`）。
 */
import { CircleDashed, Lightbulb, OctagonAlert, TriangleAlert } from '@/components/ui/icons'
import { formatQuantity } from '@/i18n/format'
import { formatMessage, t as translate } from '@/i18n'
import { engineLabel, roleName } from '@/components/inspector/roles/registry'
import { singleActionLabelKey } from './issueFix'
import type { Severity } from './profile'
import type { ValidationIssue } from './validation'

const pr = (key: string, values?: Record<string, unknown>): string =>
  translate(`problems.${key}`, { ns: 'errors', ...(values ?? {}) })

/**
 * 四个等级共用的图标表。**问题面板与导出面板同一份**（图标一致的看护点）。
 *
 * 阻断是八角（停车牌的形状），警告是三角：两级此前共用一个三角、只靠红 / 琥珀色
 * 区分，灰度或色弱下只剩「阻断 / 警告」两个字可辨（2026-09-14 二审 C1）。形状与
 * 颜色各说一遍，才不是「状态只靠颜色」。
 *
 * 「无法核验」是虚线圆（2026-10-07 设计审计 §9.4）：查不了 ≠ 有问题，它是一圈没画完的线，
 * 不是第四种警报。此前这里是盾牌问号、卡片层入口又是虚线圆——同一个等级两种形状。
 * 颜色在 `SEVERITY_INK`：阻断 / 警告取状态锚点（图标 ≥3:1），其余两档 ink-3。
 */
export const SEVERITY_ICON: Record<Severity, typeof TriangleAlert> = {
  error: OctagonAlert,
  warn: TriangleAlert,
  not_verifiable: CircleDashed,
  suggestion: Lightbulb,
}

/** 等级图标的颜色：只有阻断与警告带色（锚点，不是 -content：这是图标不是字） */
export const SEVERITY_INK: Record<Severity, string> = {
  error: 'text-danger',
  warn: 'text-warn',
  not_verifiable: 'text-ink-3',
  suggestion: 'text-ink-3',
}

export const severityLabel = (s: Severity): string =>
  pr(`severity.${s === 'not_verifiable' ? 'notVerifiable' : s}`)

/**
 * 短标题：一眼看出是哪一类问题。**按 rule code 查**——措辞改了不影响判据，
 * 而 rule code 是稳定的（golden vectors 与 proof report 认的就是它）。
 * 没登记的 code 退回完整成文，不显示 code 本身。
 */
export function issueTitle(issue: ValidationIssue): string {
  const title = translate(`problems.title.${issue.ruleCode}`, { ns: 'errors', defaultValue: '' })
  return title || formatMessage(issue.message)
}

/** 完整成文（行内 title、技术详情、导出留档共用）。 */
export const issueDetailText = (issue: ValidationIssue): string => formatMessage(issue.message)

/**
 * 「当前值 → 要求」。两个数字都取自**这一条命中自己的** message 参数
 * （聚合项那份属于最糟的一次，拿来描述别的对象会说出假数字）。
 */
export interface IssueValues {
  current: string | null
  expected: string | null
  /**
   * 「要求」在**一行里**的写法：边界那几句（`…AtBoundary`）在要求后面补了一句解释（「，当前值实际略低，显示已四舍五入。」），
   * 行内只留要求本身（`atLeast` / `atMost` 那条裸文案），整句留给 title / 技术详情。
   * **由来源处的比较词模板直接算出**（`comparatorKey` 的裸档），不是对整句按标点截——规范值本身可以带逗号、分号
   * （坐标轴标签格式「Surname, year」）。没有比较词的规则它就等于 `expected`。
   */
  expectedHead: string | null
  /**
   * 「要求」是一张档位表（线宽）时：行内 `expected` 只写**这一个对象会被修到的那一档**（就近取档），
   * 整张表留在这里给 title / tooltip；其余规则没有这个字段。
   */
  expectedAll?: string
}

/**
 * 「要求」那半句用得到的**全部比较词**，闭集。
 *
 * 它同时是 `errors:problems.cmp.*` 子键的唯一出处：**每个比较词恰好两条文案**
 * ——裸的那条（`atLeast`）与就在边界上的那条（`atLeastAtBoundary`，见
 * `comparatorKey`）。`tests/test_i18n_dead_keys.py` 现读这一行核对两种语言的
 * 文案表，多一条少一条都红：边界那几条只由模板串拼出来，逐键的字面量扫描
 * 看不见它们，整片放行又会让某个比较词被删掉之后文案静默变成死键。
 *
 * 加一个比较词 = 这里加一项 + 两种语言各加两条文案，缺一门禁就红。
 */
export const COMPARATORS = ['atLeast', 'atMost'] as const

export type Comparator = (typeof COMPARATORS)[number]

/** 每条规则的当前值 / 要求分别读哪个参数、带什么单位。没登记的就不显示数字。 */
const VALUES: Record<
  string,
  { current?: string; expected?: string; unit?: string; cmp?: Comparator }
> = {
  'font-too-small': { current: 'effective', expected: 'min', unit: 'pt', cmp: 'atLeast' },
  'font-below-absolute-floor': { current: 'effective', expected: 'floor', unit: 'pt', cmp: 'atLeast' },
  'font-too-large': { current: 'effective', expected: 'max', unit: 'pt', cmp: 'atMost' },
  'legend-font-size': { current: 'effective', expected: 'min', unit: 'pt', cmp: 'atLeast' },
  'line-width-off-preset': { current: 'effective', expected: 'presets', unit: 'pt' },
  'line-width-below-min': { current: 'effective', expected: 'min', unit: 'pt', cmp: 'atLeast' },
  'raster-dpi': { current: 'dpi', expected: 'min', unit: 'ppi', cmp: 'atLeast' },
  'raster-dpi-kind-hint': { current: 'dpi', expected: 'min', unit: 'ppi', cmp: 'atLeast' },
  'page-width': { current: 'actual', expected: 'want', unit: 'mm' },
  'page-width-min': { current: 'actual', expected: 'min', unit: 'mm' },
  'panel-label-style': { current: 'current', expected: 'want' },
  'page-height': { current: 'actual', expected: 'max', unit: 'mm' },
  'page-aspect': { current: 'ratio', expected: 'allowed' },
  'font-family-substituted': { current: 'family', expected: 'want' },
  'text-weight-policy': { current: 'got', expected: 'want' },
  'tick-direction': { current: 'got', expected: 'want' },
  'tick-label-count': { current: 'count', expected: 'max' },
  'discouraged-colormap': { current: 'cmap', expected: 'recommended' },
  'unapplied-override': { current: 'count' },
  'log-axis-nonpositive': { current: 'count' },
  // 「当前值」是真正画出汉字的那张脸（回退链接手时 ≠ 正文族，ADR 0045）
  'cjk-fallback-missing': { current: 'face' },
  'axis-label-format': { current: 'label', expected: 'want' },
}

export function issueValues(issue: ValidationIssue): IssueValues {
  const base = VALUES[issue.ruleCode]
  if (!base) return { current: null, expected: null, expectedHead: null }
  // 画布标注那两条用的是 `size` 而不是 `effective`（同一条规则、两种主语）
  const params = (issue.message.values ?? {}) as Record<string, unknown>
  // 页宽超过期刊写的最大宽度（`pageWidthMax`）：要求是「≤ 最大宽度」，不是「等于某个栏宽」
  const spec =
    issue.ruleCode === 'page-width' && params.max != null
      ? { current: 'actual', expected: 'max', unit: 'mm', cmp: 'atMost' as Comparator }
      : base
  const read = (key: string | undefined): string | null => {
    if (!key) return null
    const raw = params[key] ?? (key === 'effective' ? params.size : undefined)
    return raw == null || raw === '' ? null : String(raw)
  }
  const unit = spec.unit ? pr(`unit.${spec.unit}`) : ''
  const withUnit = (v: string | null) => (v == null ? null : formatQuantity(v, unit))
  const currentRaw = read(spec.current)
  const expectedRaw = read(spec.expected)
  let expected = withUnit(expectedRaw)
  let expectedAll: string | undefined
  if (issue.ruleCode === 'line-width-off-preset' && expectedRaw?.includes('/') && currentRaw != null) {
    // 档位表（「0.5/0.75/1」）：行内只写修复会吸到的那一档（`specfix._plan_line_width`），整张表给 tooltip
    // 与后端 `specfix._plan_line_width` 同一把尺：`min(presets, key=(|p − eff|, p))`——就近、等距取更细的一档。
    // 但这里拿到的 `effective` 只有两位小数（预检的 `toFixed(2)`），离两档几乎等距时（差 < 0.011）
    // 取哪档由被舍掉的那一位决定、前端算不准：这种行不猜，要求留空（行内只写当前值），整张表在 tooltip
    const cur = Number(currentRaw)
    const ranked = expectedRaw
      .split('/')
      .map((v) => ({ v, d: Math.abs(Number(v) - cur) }))
      .sort((a, b) => a.d - b.d || Number(a.v) - Number(b.v))
    const ambiguous = ranked.length > 1 && ranked[1].d - ranked[0].d < 0.011
    expected = ambiguous ? null : withUnit(ranked[0].v)
    expectedAll = withUnit(expectedRaw) ?? undefined
  }
  return {
    expectedAll,
    current: withUnit(currentRaw),
    expected:
      expected == null
        ? null
        : spec.cmp
          ? pr(`cmp.${comparatorKey(spec.cmp, currentRaw, expectedRaw)}`, { value: expected })
          : expected,
    expectedHead: expected == null ? null : spec.cmp ? pr(`cmp.${spec.cmp}`, { value: expected }) : expected,
  }
}

/**
 * 一组命中是否共用同一个要求（「线宽 → 0.75 pt」「≥ 8 pt」）。是：返回那个要求（行内写法），组头说一次，
 * 对象行只剩当前值；否（要求因对象而异，或有的规则根本没有要求）：返回 null，每行各说各的「当前 → 要求」。
 */
export function sharedTarget(issues: readonly ValidationIssue[]): string | null {
  let target: string | null = null
  for (const issue of issues) {
    const head = issueValues(issue).expectedHead
    if (head == null || (target != null && head !== target)) return null
    target = head
  }
  return target
}

/**
 * 「要求」那半句用哪个说法（审计 T41）。
 *
 * 边界的包含性**只有一个出处**：上面那张 `VALUES` 表里的 `cmp`，它照抄两侧
 * 求值器的判据形状——`font-below-absolute-floor` 与 `font-too-small` 现在都是
 * 含等号（`eff < floor - 容差` 才违规，要求是 **≥**；ADR 0029 修订 2026-10-28，
 * 容差 0.005 pt）。2026-09-06 的旧实测（8.00 命中绝对下限）已作废。
 *
 * 剩下的问题是**显示舍入**：图内文字的 `effective` 是 `toFixed(2)` 的结果，
 * 阈值却是 `%g`，于是 7.996pt 与 8.000pt 都显示成 `8.00`，配上「要求 大于 8pt」
 * 读起来像自相矛盾（审计原话：「8.00 需大于 8.00」）。两个数**在屏幕上相等**
 * 时换一句把这层说破的话，措辞对两种成因都成立：
 *
 *   * `above` —— 说的是**规则**（正好等于也不算通过），值究竟是不是正好等于
 *     不影响这句话的真假；
 *   * `atLeast` / `atMost` —— 判据含等号，既然它被判成违规、显示出来又相等，
 *     那真值就必然严格低于 / 高于阈值，只能是显示舍入。
 *
 * 判据一个字没动，动的只是这句话。
 */
function comparatorKey(cmp: Comparator, current: string | null, expected: string | null): string {
  // 每个比较词都有边界那一档（`COMPARATORS` 的注释里写着这条约定），所以这里
  // 不再另留一张「哪些有边界说法」的名单——两份清单必然漂
  return looksEqual(current, expected) ? `${cmp}AtBoundary` : cmp
}

/**
 * 这两个数**在界面上长得一样**吗。比的是即将显示出去的那两个字符串解析回来的
 * 数，不是真值——真值这一层根本拿不到（消息参数已经是 `toFixed(2)` / `%g` 的
 * 结果，`technicalDetails` 也只留了两位）。而要判的恰恰就是读者看到的那两个数：
 * `8.00` 与 `8` 是两个不同的字符串、同一个数。
 */
function looksEqual(current: string | null, expected: string | null): boolean {
  if (current == null || expected == null) return false
  const a = Number(current)
  const b = Number(expected)
  return Number.isFinite(a) && Number.isFinite(b) && a === b
}

/**
 * 一条规则的「要求」那半句，给**设置页**复用（审计 T41）：规范里填了 8，检查
 * 时到底是「≥ 8pt」还是「大于 8pt」——边界的包含性只有 `VALUES` 这一张表说了
 * 算，设置页不许照着判据再抄一遍（抄一遍就有了第二份规则，而它会在下一次改
 * 判据时安静地过期）。规则没登记比较词时返回 null，界面那一行就不出现。
 */
export function ruleExpectation(ruleCode: string, value: number | string): string | null {
  const spec = VALUES[ruleCode]
  if (!spec?.cmp) return null
  const unit = spec.unit ? pr(`unit.${spec.unit}`) : ''
  return pr(`cmp.${spec.cmp}`, { value: formatQuantity(value, unit) })
}

/**
 * 主语说人话。
 *
 * 图内元素取引擎给的标签（「X 轴标题」「图例」），过 `engineLabel()` 换成
 * 界面语言；拿不到就退到角色名，再拿不到才说面板名。**任何一档都不吐 gid。**
 */
export function subjectName(issue: ValidationIssue): string {
  const s = issue.subject
  if (s.kind === 'page') return pr('subjectPage')
  if (s.kind === 'element') {
    if (s.elementLabel) return engineLabel(s.elementLabel)
    if (s.elementRole) return roleName(s.elementRole)
    return s.objectName ?? pr('subjectElement')
  }
  if (s.objectName) return s.objectName
  switch (s.objectType) {
    case 'text':
      return pr('subjectText')
    case 'arrow':
      return pr('subjectArrow')
    case 'shape':
      return pr('subjectShape')
    case 'panel':
      return pr('subjectPanel')
    default:
      return pr('subjectObject')
  }
}

/**
 * 技术详情（默认收起，排障用）。**只有这里**出现 gid、对象 id 与量化字段。
 * 每行 `名字：值`，值走 JSON 以免把对象拼成 `[object Object]`。
 */
export function technicalDetailLines(issue: ValidationIssue): string[] {
  const out = [`${pr('techRule')}: ${issue.ruleCode}`]
  if (issue.objectRef.objectId) out.push(`${pr('techObject')}: ${issue.objectRef.objectId}`)
  if (issue.objectRef.gid) out.push(`${pr('techElement')}: ${issue.objectRef.gid}`)
  if (issue.propertyPath) out.push(`${pr('techProperty')}: ${issue.propertyPath}`)
  for (const [k, v] of Object.entries(issue.technicalDetails)) {
    out.push(`${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
  }
  return out
}

/** 「修复」按钮上写什么。`user_choice` 那档要说清还要选一下。 */
export const fixLabel = (issue: ValidationIssue): string => {
  // 只有一个动作的单项修复（图例跟随曲线）：按钮上写的就是那个动作，读屏也念它
  const single = issue.fixKind === 'user_choice' ? singleActionLabelKey(issue.ruleCode) : null
  if (single) return pr(`fixOption.${single}`)
  return pr(issue.fixKind === 'user_choice' ? 'fixChoose' : 'fix')
}

/**
 * 屏幕阅读器读到的一整句：**等级 + 对象 + 问题 + 要求 + 这颗按钮会做什么**。
 * 最后一段不能省——这一行是个按钮，光念完问题不说动作，用户不知道按下去会
 * 发生什么（读屏用户看不到那个悬停才出现的「定位」字样）。
 */
export function issueAriaLabel(issue: ValidationIssue): string {
  const v = issueValues(issue)
  return [
    severityLabel(issue.severity),
    subjectName(issue),
    issueTitle(issue),
    v.current && v.expected
      ? pr(issue.ruleCode === 'raster-dpi' ? 'ariaThresholdValues' : 'ariaValues', { current: v.current, expected: v.expected })
      : null,
    pr('ariaLocate'),
  ]
    .filter(Boolean)
    .join('，')
}
