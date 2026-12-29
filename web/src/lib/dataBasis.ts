/**
 * 主图下面那一行灰字「依据」：这张图是按多少数、几组画出来的，以及有几行没算进去、为什么。封闭句式，只拼后端给的数（`facts`），不判断、不补数。
 * 纯函数：返回两段句子（key 在 `ai:dataFigureV2.basis.*`、带参数），翻译与连接（`then` / `join` / `line`）由界面做：
 * 「依据：」+ 主句（各部分用 `then` 相连）[+「；」+ 没画的行那一句] +「。」
 *
 *  - 主句：有分组 = 每组一样多 / 不一样多（趋势类再接「横轴有 X 个不同取值」）；没有分组的趋势类 =「按 N 个数值绘制，横轴有 X 个不同取值」；
 *    散点（`scatter` / `scatter_fit`）=「按 N 个点绘制，每行一个点」；其它 =「按 N 个数值绘制」
 *  - 没画的行：只有缺值 / 只有不是数 / 两种都有；旧响应没有拆开的两个数时按总数「另有 N 行未计入」；0 行没有这一句
 *  - 现成的误差列（`points_err` / `line_err`）：主句「按 N 行绘制，每行一个点」，再接「误差线取自「列名」列」
 *  - 算出来的误差线 / 带有位置只有 1 个数值：句末再接「N 处只有 1 个数值，算不出误差线（带）」（只有一处时点名：「「C」只有 1 个数值，算不出误差线」）；位置标签在 `missingFor`（整句的 title 提示里列出）
 *  - 多个 y（`series_facts`，每条线各自的数）：「N 个系列，各有 n 个数据点」/「分别有 a、b 个数据点」（超过 3 个系列用范围「各有 min–max 个数据点」）；
 *    数量相同但有效的行不是同一批再接「；有效数据覆盖位置不同」；现成误差列里有中心值却缺误差的，跟在「误差线取自…列」后面「，其中 N 处缺失」（界面拼；没有那半句时单独写「N 处缺少误差值」）。
 *    **绝不拿 `facts`（旧响应里是第一条线的数）顶替**：多个 y 却没有 `series_facts` 的旧响应不写数字那半句，误差线取自哪几列那半句照旧
 *  - 重复测量（`units` / `unit_column`）：主句后接「均值与误差按「列名」的 N 个个体计算，每个个体权重相同」
 *  - 没有 `facts`、也不是多个 y = 不显示（null）
 */
import type { AiDataFacts, AiDataSeriesFacts } from '@/lib/api'

/** 散点（relationship 一族）与折线 / 趋势（trend 一族）的画法码：族只在后端配方里，响应不带，所以按码认 */
const SCATTER = ['scatter_identity', 'scatter', 'scatter_fit', 'field_map']
const TREND = ['peak_fit', 'peak_fit_raised', 'line_points', 'line_band', 'line_units', 'step_line', 'trend_facets']
/** 表里现成的误差列画成误差线：已汇总的表，一行一个点，误差取自那一列；走专用句式（不按分组数句子），属比较（`points_err`）/ 趋势（`line_err`） */
const ERR_COLUMN = ['points_err', 'line_err', 'bar_err']
/** 每个类别恰好一行、只画一个数值的排序图（无现成误差列）：主句与 `*_err` 同一套「每行一个点 / 一根柱」，没有「误差线取自…」那半句 */
const RANKED = ['ranking_points', 'ranking_bar', 'ranking_dots']
/** 列名写明角色的专业图：一行不一定是一个点（桑基是一条流、雷达是一个指标），同热图一样不写依据行 */
const SPECIAL = ['bubble', 'event_raster', 'beeswarm', 'signal_stack', 'ridgeline', 'radar', 'sankey', 'network', 'pie', 'curves_3d', 'ridges_3d', 'shap_dashboard', 'tauc', 'offset_lines', 'volcano']
/** 构成图（每行是一个整体）：堆叠柱「每行一根柱」，并排的柱「每行 K 根柱」 */
const COMPOSITION = ['stacked_bar', 'grouped_bar']

export interface BasisSentence {
  key: 'rowsErr' | 'rowsBar' | 'rowsBars' | 'rowsMulti' | 'seriesEqual' | 'seriesApart' | 'seriesEach' | 'seriesRange' | 'errGap' | 'errColumn' | 'errColumns' | 'errMissing' | 'bandMissing' | 'errMissingOne' | 'bandMissingOne' | 'unitMeans' | 'points' | 'plain' | 'groupsEqual' | 'groupsRange' | 'xAlso' | 'xOnly' | 'skippedMissing' | 'skippedOther' | 'skippedBoth' | 'skippedAll'
    | 'analytePanels' | 'panelYShared' | 'panelYSeparate' | 'positionUnused'
  /** `errColumns` 的 `columns` 是列名数组（界面各加引号再相连）；别的都是数 / 字符串 */
  values: Record<string, number | string | string[]>
}

export interface Basis {
  /** 主句的各部分（界面用 `then` 连起来）；旧的多 y 响应没有数可写时是空数组 */
  main: BasisSentence[]
  /** 多个 y：有中心值却缺误差值的位置数那一句（紧跟主句）；没有 = null */
  errGap: BasisSentence | null
  /** 误差线相关的句子：取自哪一列（`*_err`）、算出来的误差线缺了几处；接在主句之后、没画的行之前 / 之后（见 `basisOf`） */
  errColumn: BasisSentence | null
  /** 重复测量：均值与误差按几个个体算（不是测量值个数）；没有 = null */
  unitMeans: BasisSentence | null
  /** 没画的行那一句；没有 = null */
  skipped: BasisSentence | null
  /** 算出来的误差线 / 带缺了几处（只有 1 个数值）那一句；没有 = null */
  errMissing: BasisSentence | null
  /** 缺误差线的位置标签（给整句的 title 提示用）；没有 = 空数组 */
  missingFor: string[]
}

type ErrorSources = {
  error_column?: string
  error_lower_column?: string
  error_columns?: { column: string }[]
}

export function basisOf(c: ErrorSources & {
  title_code: string
  facts?: AiDataFacts | null
  series_facts?: AiDataSeriesFacts | null
  /** 这张图的配方：只取 `y` 判断是不是多个 y（形状不对就当没有） */
  values?: Record<string, unknown> | null
  unplotted?: { count: number } | null
  error_missing_for?: string[]
}): Basis | null {
  // 热图：格子数不是「行数」，现成的句子都说不准——不给依据行（不加新文案）
  if (c.title_code.startsWith('heatmap') || SPECIAL.includes(c.title_code)) return null
  const sf = c.series_facts
  // 多个 y 的趋势图：有 `series_facts`、或趋势画法配方的 y 不止一列、或各配各的误差列（不能只看 `error_columns`：普通折线也可以多个 y）。
  // 别的族的多列纵轴（区间 / 构成 / 把列当分组……）不在此列，照旧按 `facts` 写；旧响应的多 y 趋势图有 `facts`（第一条线的数）而没有 `series_facts`
  // 几列是重复测量（`values.replicates`）时 `y` 也不止一列，但画的是一个量、有 `facts`：不算多个 y
  // 编号坐标对已经按当前图的所有有效点计过数，一行可能贡献多个点。
  const paired = Array.isArray(c.values?.pairs) && c.values.pairs.length > 1
  const multi = !!sf || (!paired && c.values?.replicates !== true && (TREND.includes(c.title_code) || c.title_code === 'line_err') && ((Array.isArray(c.values?.y) ? c.values.y.length : 0) > 1 || (c.error_columns?.length ?? 0) > 1))
  const f = multi ? null : c.facts
  if (!f && !(sf || (multi && c.facts))) return null
  const viaColumn = ERR_COLUMN.includes(c.title_code)
  const main: BasisSentence[] = []
  let errGap: BasisSentence | null = null
  if (multi) {
    if (sf) {
      main.push(...seriesSentences(sf))
      errGap = errGapOf(sf)
    }
  } else if (f) {
    const trend = TREND.includes(c.title_code)
    if (paired) {
      if (f.groups != null && f.n_min != null && f.n_max != null) {
        main.push(f.n_min === f.n_max
          ? { key: 'seriesEqual', values: { k: f.groups, n: f.n_min } }
          : { key: 'seriesRange', values: { k: f.groups, min: f.n_min, max: f.n_max } })
      } else {
        main.push({ key: 'plain', values: { drawn: f.drawn } })
      }
    } else if (f.analytes) {
      const { id_column, samples, factor, groups, panel, panels, shared_y, unused_position } = f.analytes
      main.push(
        { key: 'analytePanels', values: { drawn: f.drawn, id: id_column, samples, factor, groups, panel, panels } },
        { key: shared_y ? 'panelYShared' : 'panelYSeparate', values: {} },
      )
      if (unused_position) main.push({ key: 'positionUnused', values: { column: unused_position } })
    } else if (COMPOSITION.includes(c.title_code)) {
      const ys = Array.isArray(c.values?.y) ? c.values.y.length : 0
      // 占比图「一根 100% 的柱」：每行是这根柱里的一段，不是「每行一根柱」
      if (c.values?.one_whole === true) main.push({ key: 'plain', values: { drawn: f.drawn } })
      else main.push(c.title_code === 'grouped_bar' && ys > 1 ? { key: 'rowsBars', values: { n: f.drawn, k: ys } } : { key: 'rowsBar', values: { drawn: f.drawn } })
    } else if (viaColumn || RANKED.includes(c.title_code)) {
      // 排序点图画了几个数值列（同一行几个颜色的点）：「每行 K 个点」；别的照旧
      const ys = Array.isArray(c.values?.y) ? c.values.y.length : 0
      if (ys > 1 && (c.title_code === 'ranking_dots' || c.title_code === 'ranking_points')) main.push({ key: 'rowsMulti', values: { n: f.drawn, k: ys } })
      // 几个系列各带误差列：每行是一个类别、并排 K 个点 / K 根柱
      else if (ys > 1 && viaColumn) main.push({ key: c.title_code === 'bar_err' ? 'rowsBars' : 'rowsMulti', values: { n: f.drawn, k: ys } })
      // 柱不是「点」：`bar_err` / `ranking_bar` 写「每行一根柱」
      else main.push({ key: c.title_code === 'bar_err' || c.title_code === 'ranking_bar' ? 'rowsBar' : 'rowsErr', values: { drawn: f.drawn } })
    } else if (SCATTER.includes(c.title_code)) {
      main.push({ key: 'points', values: { drawn: f.drawn } })
    } else if (f.groups != null && f.n_min != null && f.n_max != null) {
      main.push(
        f.n_min === f.n_max
          ? { key: 'groupsEqual', values: { groups: f.groups, n: f.n_min } }
          : { key: 'groupsRange', values: { groups: f.groups, min: f.n_min, max: f.n_max } },
      )
      if (trend && f.x_values != null) main.push({ key: 'xAlso', values: { x: f.x_values } })
    } else if (trend && f.x_values != null) {
      main.push({ key: 'xOnly', values: { drawn: f.drawn, x: f.x_values } })
    } else {
      main.push({ key: 'plain', values: { drawn: f.drawn } })
    }
  }
  const missingFor = c.error_missing_for ?? []
  // 多个 y 的没画的行优先用 `series_facts` 里拆好的数；旧响应退回 `facts`（那两个数是整张表的，不是第一条线的）
  const skipSrc = sf ?? c.facts ?? null
  const out: Basis = {
    main,
    errGap,
    errColumn: viaColumn ? errColumnOf(c) : null,
    unitMeans: skipSrc?.units != null && skipSrc.unit_column ? { key: 'unitMeans', values: { n: skipSrc.units, column: skipSrc.unit_column } } : null,
    skipped: skippedOf(skipSrc, c.unplotted?.count ?? 0),
    errMissing: missingOf(missingFor, c.title_code === 'line_band'),
    missingFor,
  }
  return out.main.length || out.errGap || out.errColumn || out.skipped || out.errMissing ? out : null
}

/** 多个系列的主句：数量相同且有效的行是同一批 =「各含 n 个」；数量相同但不是同一批 = 再注明覆盖不同；数量不同 = 至多 3 个系列逐个列出，更多用范围 */
function seriesSentences(sf: AiDataSeriesFacts): BasisSentence[] {
  const ns = sf.series.map((s) => s.n)
  if (ns.length < 2) return []
  const k = ns.length
  const lo = Math.min(...ns)
  const hi = Math.max(...ns)
  if (lo === hi) return [{ key: sf.rows_all === sf.rows_any ? 'seriesEqual' : 'seriesApart', values: { k, n: lo } }]
  if (k > 3) return [{ key: 'seriesRange', values: { k, min: lo, max: hi } }]
  return [{ key: 'seriesEach', values: { k, counts: ns.map(String) } }]
}

/** 有中心值却缺误差值的位置数（各系列相加）；没有配现成误差列（`err_missing` 不在）或没有缺 = null */
function errGapOf(sf: AiDataSeriesFacts): BasisSentence | null {
  if (sf.series.every((s) => s.err_missing === undefined)) return null
  const count = sf.series.reduce((a, s) => a + (s.err_missing ?? 0), 0)
  return count > 0 ? { key: 'errGap', values: { count } } : null
}

/** 误差线取自哪些列：多个 y 各配各的时写成「a_sd」和「b_sd」（逐列事实在 `error_columns`），单个 y 是 `error_column`，有符号的负偏差可单独一列 */
function errColumnOf(c: ErrorSources): BasisSentence | null {
  if (c.error_column && c.error_lower_column) return { key: 'errColumns', values: { columns: [c.error_column, c.error_lower_column] } }
  if (c.error_columns && c.error_columns.length > 1) return { key: 'errColumns', values: { columns: c.error_columns.map((x) => x.column) } }
  const one = c.error_column ?? c.error_columns?.[0]?.column
  return one ? { key: 'errColumn', values: { column: one } } : null
}

function skippedOf(f: Pick<AiDataFacts, 'skipped_missing' | 'skipped_other'> | null, total: number): BasisSentence | null {
  if (!f || (f.skipped_missing === undefined && f.skipped_other === undefined)) return total > 0 ? { key: 'skippedAll', values: { count: total } } : null
  const m = f.skipped_missing ?? 0
  const o = f.skipped_other ?? 0
  if (m > 0 && o > 0) return { key: 'skippedBoth', values: { missing: m, other: o } }
  if (m > 0) return { key: 'skippedMissing', values: { count: m } }
  if (o > 0) return { key: 'skippedOther', values: { count: o } }
  return null
}

/** 只有一处时直接说是哪一处（用户不用再去 title 里找）；多处说个数，位置在 title 提示里 */
function missingOf(labels: string[], band: boolean): BasisSentence | null {
  if (!labels.length) return null
  if (labels.length === 1) return { key: band ? 'bandMissingOne' : 'errMissingOne', values: { label: labels[0] } }
  return { key: band ? 'bandMissing' : 'errMissing', values: { count: labels.length } }
}

/**
 * 依据行末尾可以接多句各自成句的话（水平很多时「共 N 个，显示峰值最高的 8 个。」等）：每句自带句末标点，中文（简繁）与日文
 * 句号后直接连，其余语言（含韩文）空一格。
 * 空串 / null 的句子跳过；一句都没有 = null。接句的人只往 `parts` 里加，不自己拼连接符。
 */
export function joinBasisSentences(parts: (string | null | undefined)[], lng: string): string | null {
  const ok = parts.filter((p): p is string => typeof p === 'string' && p !== '')
  return ok.length ? ok.join(/^(zh|ja)/i.test(lng) ? '' : ' ') : null
}

/** `group_levels.basis.code` 里界面认得的码（子集：缺省 / 用户选的；被拒：五种原因）：不认得的码不写句子，免得露出键名 */
const GROUP_BASIS_CODES = ['group_subset_peak', 'group_subset_top', 'group_subset_chosen', 'group_subset_unselected', 'group_levels_too_many_levels', 'group_levels_one_row_per_level', 'group_levels_large_table', 'group_levels_merged_tables', 'group_levels_no_values'] as const
export type GroupBasisCode = (typeof GROUP_BASIS_CODES)[number]

/** 图下那句话的翻译键与参数（`t('ai:' + key, params)`）；没有 `group_levels` / 码不认得 = null。句子本身后端不写，只给码 + 参数 */
export function groupBasisOf(g: { basis: { code: string; params: Record<string, string | number | null> } } | null | undefined): { key: `dataFigureV2.groupLevels.${GroupBasisCode}`; params: Record<string, string | number | null> } | null {
  if (!g) return null
  const code = (GROUP_BASIS_CODES as readonly string[]).includes(g.basis.code) ? (g.basis.code as GroupBasisCode) : null
  return code ? { key: `dataFigureV2.groupLevels.${code}`, params: g.basis.params } : null
}

/**
 * 用户（或 AI 建议）点名了多列纵轴（`answers.y` 是 2 列以上的数组），而后端实际采用的（`roles.y`）是它的**真子集**（单位不同、超过排序点图的 3 列、别的「不合格当没给」）：
 * 返回实际画出的列名（给「所选的几列无法画在同一张图里，已只画「…」」那一句）；点名与采用一致、只点名一列、采用的不在点名里（换了别的）= null。
 * 请求在途时 `answers.y` 已是新的而 `roles.y` 还是旧的，调用方不要在那时调用（以响应为准，不闪一下）。
 */
export function yNotAdopted(asked: unknown, adopted: string[] | null | undefined): string[] | null {
  if (!Array.isArray(asked) || asked.length < 2 || !adopted || adopted.length === 0) return null
  const want = new Set(asked as string[])
  return adopted.length < want.size && adopted.every((c) => want.has(c)) ? adopted : null
}

/**
 * 预览的这张图能不能换横轴刻度：后端说这根横轴按倍数取值（`roles.xScale`），且这张是趋势一族（散点 / 分布不跟着换）。
 * 返回此刻的刻度；`log` 时依据行末尾多一句说明，两种都带切换按钮。不适用 = null。
 */
export function xScaleOf(roles: { xScale?: 'log' | 'linear' | null } | null | undefined, titleCode: string): 'log' | 'linear' | null {
  return roles?.xScale && (TREND.includes(titleCode) || titleCode === 'line_err') ? roles.xScale : null
}

/** 这张是不是趋势一族（刻度类说明与切换只跟着它们） */
export function isTrendCode(titleCode: string): boolean {
  return TREND.includes(titleCode) || titleCode === 'line_err'
}

/** 纵轴刻度同理（`roles.yScale`）：只有趋势一族跟着换；不适用 = null。 */
export function yScaleOf(roles: { yScale?: 'log' | 'linear' | null } | null | undefined, titleCode: string): 'log' | 'linear' | null {
  return roles?.yScale && (TREND.includes(titleCode) || titleCode === 'line_err') ? roles.yScale : null
}

/** `x_basis` 里界面写句子的码（`dataFigureV2.basis.xBasis.*`）；不认得的码不写句子，免得露出键名 */
const X_BASIS_CODES = ['wide_first', 'grid', 'grid_named', 'design_block', 'design_levels', 'date', 'picked_user', 'picked_ai'] as const
export type XBasisCode = (typeof X_BASIS_CODES)[number]

/**
 * 横轴依据那一句的翻译键与参数。后端点名一律给 `picked_user`（分不出是用户还是「读懂数据」点的）：横轴恰是 AI 套用的那一个（`autoPicks.x` 与 `answers.x` 同值）时改成 `picked_ai`。
 * 用户自己点的横轴不写句子（`picked_user` = null：他自己选的，不必再说一遍）；没有横轴 / 码不认得 = null。
 */
export function xBasisOf(
  roles: { x: string | null; xBasis?: string | null } | null | undefined,
  answers: Record<string, unknown>,
  autoPicks: Record<string, unknown>,
): { key: `dataFigureV2.basis.xBasis.${XBasisCode}`; column: string } | null {
  if (!roles || !roles.x || !roles.xBasis) return null
  let code = (X_BASIS_CODES as readonly string[]).includes(roles.xBasis) ? (roles.xBasis as XBasisCode) : null
  if (code === 'picked_user') code = autoPicks.x !== undefined && autoPicks.x === answers.x ? 'picked_ai' : null
  return code ? { key: `dataFigureV2.basis.xBasis.${code}`, column: roles.x } : null
}
