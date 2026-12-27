/**
 * 「从数据到图」（ADR 0178）前端的纯函数：键、回答合并、文件清单 → 行状态。
 * 事实在后端（读表、认表头、出备选、核对数据），这里只做「把后端的话翻成界面要的形状」，不判断、不编造。
 */
import type { AiDataFileEntry, AiDataOption, AiDataOverview } from '@/lib/api'

/** 一张表的结构化键：项目相对路径 + 工作表名（文本表为 null）。不用文件名、不拼字符串（sheet 名里可以有任何字符） */
export interface TableRef {
  path: string
  sheet: string | null
  /** 只读这张工作表里的一块（`"D1:H80"`，用户挑的）；没有 = 整张。清单里的行永远没有它 */
  region?: string
}

/** 清单里对应的那一行：去掉块 */
export const sheetRefOf = (r: TableRef): TableRef => (r.region ? { path: r.path, sheet: r.sheet } : r)

/** 工作表里一块的名字：它自己的标题（`Figure 6C`）；没有就用列名 */
export const blockName = (b: { title: string | null; columns: string[] }): string => b.title ?? b.columns.join('、')

/** 作 Map / Record 的键用：JSON 数组，不会因路径或工作表名里的字符撞车 */
export const tableKey = (r: TableRef): string => JSON.stringify(r.region ? [r.path, r.sheet, r.region] : [r.path, r.sheet])

/** `headerRows` 的键：文本表是路径；工作表 / 其中一块各记各的（行号只对那一张成立），以 `\0` 开头，不会与路径相同 */
export const headerKey = (r: TableRef): string => (r.sheet == null && !r.region ? r.path : `\0${tableKey(r)}`)

/** `headerKey` 反过来取路径：按路径清记录（换关联文件夹）的地方用 */
export const headerKeyPath = (k: string): string => (k.startsWith('\0') ? (JSON.parse(k.slice(1)) as [string])[0] : k)

/** 合画的 `tables`：同一工作簿的几张表路径相同，工作表的列名行随各自那一项带（文本表的走 `header_rows`） */
export const mergeTablesFor = (refs: TableRef[], rows: Record<string, number>): { path: string; sheet?: string; header_row?: number }[] =>
  refs.map((r) => {
    const line = r.sheet == null ? undefined : rows[headerKey(r)]
    return { path: r.path, ...(r.sheet == null ? {} : { sheet: r.sheet }), ...(line == null ? {} : { header_row: line }) }
  })

/** 发给后端的 `header_rows`（路径 → 行号）：文本表的全带上，工作表只带这次要画的 `refs`；一条都没有 = 不带 */
export function headerRowsFor(refs: TableRef[], rows: Record<string, number>): Record<string, number> | undefined {
  const out = Object.fromEntries(Object.entries(rows).filter(([k]) => !k.startsWith('\0')))
  for (const ref of refs) {
    const line = rows[headerKey(ref)]
    if (line != null) out[ref.path] = line
  }
  return Object.keys(out).length ? out : undefined
}

export const sameTable = (a: TableRef | null, b: TableRef | null): boolean =>
  a != null && b != null && a.path === b.path && a.sheet === b.sheet && (a.region ?? null) === (b.region ?? null)

export const isWorkbook = (path: string): boolean => /\.xls[xm]$/i.test(path)

/**
 * 清单里这一项是不是工作簿：后缀在名单里（`isWorkbook`）**或**后端按内容认出来的（响应里带 `sheets` 键——数组或 null；文本表没有这个键）。
 * 后端 `ai_data_figure.table_kind` 是「按哪种读法读」的唯一出处，前端只照响应的形状翻译，不自己嗅探。
 */
export const entryIsWorkbook = (e: Pick<AiDataFileEntry, 'path' | 'sheets'>): boolean => isWorkbook(e.path) || e.sheets !== undefined

/**
 * 「大文件」的界线：文本表超过它，后端走流式读 + 缩减（`ai_data_figure.SMALL_BYTES`，严格同源对，看护 `tests/test_ai_data_large.py`）。
 * 只用来决定读的时候要不要说「正在读一个大文件」并给「取消」；行数超限（10 万行）要读完才知道，前端不猜。
 */
export const LARGE_FILE_BYTES = 5 * 1024 * 1024

/** 这份表是不是大文件（清单里的字节数；XLSX 永远只认小表，不算；清单没读到 = 不算） */
export function isLargeFile(entries: AiDataFileEntry[] | null | undefined, ref: TableRef | null): boolean {
  if (!ref || isWorkbook(ref.path)) return false
  const e = entries?.find((x) => x.path === ref.path)
  if (e && entryIsWorkbook(e)) return false
  // 大小界线之外还认后端读过之后的大表标记（不到 5 MiB 但超过 10 万行的表）
  return e != null && (e.size > LARGE_FILE_BYTES || e.table?.large === true)
}

/** 行数 / 点数的呈现：小于 1 万照旧写原数字，其余用紧凑写法（中文「万」、英文 K / M）；数据条的行数与候选上的「取了多少个点」共用 */
export function compactCount(n: number, lng: string): string {
  if (!Number.isFinite(n) || Math.abs(n) < 10_000) return String(n)
  return new Intl.NumberFormat(lng, { notation: 'compact', maximumFractionDigits: 1 }).format(n)
}

/** 「画的是 N 行里的 K 个点」里的两个数：`万` / `K` / `M` 紧凑写法（随界面语言）；整表没少画（kept ≥ rows）返回 null，界面不说 */
export function reducedNumbers(r: { rows: number; kept: number } | null | undefined, lng: string): { rows: string; kept: string } | null {
  if (!r || !(r.rows > 0) || !(r.kept > 0) || r.kept >= r.rows) return null
  return { rows: compactCount(r.rows, lng), kept: compactCount(r.kept, lng) }
}

/** 清单里一行（一张表）此刻怎么说 */
export type RowStatus =
  | { kind: 'table'; rows: number; columns: number }
  | { kind: 'unsure' }
  /** 一张工作表（或一份文本表，`file`）里放着几块数据：点开后挑一块 */
  | { kind: 'blocks'; count: number; file?: boolean }
  /** 工作表认不出表头：点开后由用户框选一块 */
  | { kind: 'select' }
  | { kind: 'unreadable'; code: string | null }
  /** 超出读取预算没读（`table: null` / 工作表四项全 null）：不是「读不了」 */
  | { kind: 'unread' }

export interface DataRow {
  ref: TableRef
  status: RowStatus
}

export interface DataFileRow {
  path: string
  /** 文本表：这一个；XLSX：每张工作表一行（可展开）；整本没读时没有子行 */
  rows: DataRow[]
  workbook: boolean
  /** XLSX 整本没读（`sheets` 是 null） */
  unread: boolean
}

/** 后端 `/api/ai/data-files?formats=all` → 清单行。读不出形状的项当「没读」，不当成空 */
export function fileRows(entries: AiDataFileEntry[]): DataFileRow[] {
  return entries.map((e) => {
    if (entryIsWorkbook(e)) {
      const sheets = Array.isArray(e.sheets) ? e.sheets : null
      return {
        path: e.path,
        workbook: true,
        unread: sheets === null,
        rows: (sheets ?? [])
          .filter((s) => !s.hidden)
          .map((s) => ({
            ref: { path: e.path, sheet: s.name },
            status:
              s.status === 'ok' && s.rows != null && s.columns != null
                ? { kind: 'table', rows: s.rows, columns: s.columns }
                : s.status === 'unreadable' && s.blocks
                  ? { kind: 'blocks', count: s.blocks }
                : s.status === 'unreadable' && s.selectable
                  ? { kind: 'select' }
                : s.status === 'unreadable'
                  ? { kind: 'unreadable', code: s.code }
                  : { kind: 'unread' },
          })),
      }
    }
    const t = e.table
    const status: RowStatus =
      !t || typeof t !== 'object'
        ? { kind: 'unread' }
        : t.status === 'ok' && t.rows != null && t.columns != null
          ? { kind: 'table', rows: t.rows, columns: t.columns }
          : t.blocks
            ? { kind: 'blocks', count: t.blocks, file: true }
          : t.status === 'unsure'
            ? { kind: 'unsure' }
            : t.status === 'unreadable'
              ? // 读不了但后端带着原文行（指定表头行就能救回来，如仪器说明行触发的 data_ragged）：和「没认准」同一档，别让人直接放弃
                Array.isArray(t.preview) && t.preview.length > 0
                ? { kind: 'unsure' }
                : { kind: 'unreadable', code: t.code }
              : { kind: 'unread' }
    return { path: e.path, workbook: false, unread: false, rows: [{ ref: { path: e.path, sheet: null }, status }] }
  })
}

/** 用户指定了「每列的名字」那一行并重读成功后，清单里这一行改说重读后的行列数 */
export function withOverview(row: DataRow, ov: AiDataOverview | undefined): RowStatus {
  if (!ov || ov.path !== row.ref.path || (ov.sheet ?? null) !== row.ref.sheet) return row.status
  if (ov.blocks?.length) return { kind: 'blocks', count: ov.blocks.length, ...(row.ref.sheet === null ? { file: true } : {}) }
  // 按记录汇总的表：清单里说的是原表的行列数，不是汇总出来的类别数
  if (ov.status === 'ok' && ov.rows != null && ov.columns != null) return { kind: 'table', rows: ov.frequency?.rows ?? ov.rows, columns: ov.frequency?.columns ?? ov.columns }
  if (ov.grid?.length) return { kind: 'select' }
  // 重读后仍读不了但还有原文行：还是「没认准」（可以接着点别的行）；没有原文行才是真读不了
  if (ov.status === 'unreadable') return (ov.raw_lines?.length ?? 0) > 0 ? { kind: 'unsure' } : { kind: 'unreadable', code: ov.code }
  return row.status
}

/** 一个回答并进已有回答：`cells` 按列深合并（后端一次可能问多列，浅合并只剩最后一列） */
export function mergeAnswers(cur: Record<string, unknown>, add: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = { ...cur }
  for (const [k, v] of Object.entries(add)) {
    if (k === 'cells' && v && typeof v === 'object' && out.cells && typeof out.cells === 'object') {
      out.cells = { ...(out.cells as Record<string, unknown>), ...(v as Record<string, unknown>) }
    } else out[k] = v
  }
  return out
}

/** 有文字输入的选项（「我来说明」）这版不出现：它要模型把说明整理成规则，没有就会 409 */
export const usableOptions = (opts: AiDataOption[] | undefined): AiDataOption[] => (opts ?? []).filter((o) => !o.free_text)

/** 混了文字的两个处理方式（`answer.cells.<列>.mode`），其余 mode 一律不出现 */
export type CellMode = 'skip' | 'extract'
export const cellModeOf = (o: AiDataOption): CellMode | null => {
  const cells = o.answer?.cells as Record<string, { mode?: string }> | undefined
  const mode = cells ? Object.values(cells)[0]?.mode : undefined
  return mode === 'skip' || mode === 'extract' ? mode : null
}

/** 会话过期 / 数据变了：不是用户的错，静默重新出备选 */
export const isStaleProposeCode = (code: unknown): boolean => code === 'propose_session_expired' || code === 'propose_data_changed' || code === 'propose_candidate_unknown'

/** 备选没出来的原因码里，界面认得的（其余走通用一句） */
/** 「合画一张」一次最多几份（后端合同：2–8 份，超过回 400 `tables_limit_exceeded`）；前端的禁用与后端的上限是同一个数，只在这里写 */
export const MAX_MERGE_TABLES = 8

/**
 * 「合并作图」失败、**换成分别作图就能画**的后端码（400）：列名或百分数尺度不一致、份数超限、几个文件的名字分不开。
 * 这些码在合并标签里都显示后端那一句（errors 命名空间）+「分别作图」出路，不给「再试一次」（点多少次都一样）；加新码只改这一处。
 */
export const MERGE_FAILURE_CODES: readonly string[] = ['tables_columns_differ', 'tables_percent_scale_mismatch', 'tables_limit_exceeded', 'tables_labels_collide']

/**
 * 读表失败的稳定码闭集（`errors.json` 里「这份数据本身读不成」的那一组）：备选区失败态的标题据此不再说「数据没问题」。
 * 不含整理 / 保存类（`data_changed`、`data_folder_not_writable`）与备选对不上数据（`data_figure_*`）。
 */
export const DATA_READ_FAILURE_CODES: readonly string[] = [
  'data_path_outside_project', 'data_not_found', 'data_not_csv', 'data_too_large', 'data_too_long', 'data_too_wide', 'data_unreadable', 'data_decode_error',
  'data_malformed', 'data_empty', 'data_header_invalid', 'data_ragged', 'data_format_unsupported', 'data_binary', 'data_not_table', 'data_header_row_invalid',
  'data_excel_unsupported', 'data_xlsx_invalid', 'data_xlsx_too_large', 'data_xlsx_unsafe', 'data_sheet_not_found',
]

export const KNOWN_NOTHING_REASONS: readonly string[] = [
  'no_usable_table',
  'interval_source_conflict',
  'value_column_mixed',
  'table_not_found',
  'no_numeric_column',
  'matrix_unsupported',
  'no_renderable_family',
  'all_candidates_rejected',
  'too_few_points',
  'x_not_categorical',
  'x_serial_like',
  'rank_too_many_labels',
  'group_units_differ',
  'candidate_template_unsupported',
  'candidate_render_failed',
  'candidate_timeout',
  'candidate_thumbnail_failed',
  'candidate_fingerprint_mismatch',
  'candidate_write_blocked',
]


/** 这张表里有没有能画的数值：数值列或「混有文字」的列（后者会先问怎么处理）。没有就不给「看看怎么画」 */
export const hasNumericColumn = (ov: AiDataOverview): boolean => ov.fields.some((f) => f.kind === 'numeric' || f.kind === 'mixed')

/** 分组水平的峰值（行右端的次级灰字）：小于 100 取三位有效数字、其余取整，随界面语言的数字写法；超过 1 万用紧凑写法；没有有限值 = null（界面不写） */
export function peakNumber(n: number | null | undefined, lng: string): string | null {
  if (typeof n !== 'number' || !Number.isFinite(n)) return null
  const abs = Math.abs(n)
  if (abs >= 10_000) return new Intl.NumberFormat(lng, { notation: 'compact', maximumFractionDigits: 1 }).format(n)
  return new Intl.NumberFormat(lng, abs >= 100 ? { maximumFractionDigits: 0 } : { maximumSignificantDigits: 3 }).format(n)
}
/**
 * 依据 / 「没有可画的」那句话后面接「指定的横轴未采用」说明的分隔：中文（简繁）与日文句号「。」后直接接，
 * 其余语言（含韩文，按词留空格）空一格。
 */
export const noteJoin = (lang: string): string => (/^(zh|ja)/i.test(lang) ? '' : ' ')
