/**
 * 脚本出错卡的原因句（`errors:scriptError.*`）：后端 `error.params.exception`（异常类型名）+ `error.params.line`（用户脚本里的行号）
 * → 一句书面语。**前端只查表**：闭集外的类型、缺字段一律落到通用句；没有行号用 `_noLine` 变体，绝不出现「第 null 行」。
 *
 * 键写成完整的引号字面量（不拼接）：`i18n:check` 与 `tests/test_i18n_dead_keys.py` 都只认字面量 / 完整键路径。
 */
export interface ScriptErrorReason {
  /** `errors` 命名空间里的完整键 */
  key: string
  values: { line?: number }
}

interface Row {
  line: string
  noLine: string
}

const NAME: Row = { line: 'scriptError.nameError', noLine: 'scriptError.nameError_noLine' }
const SYNTAX: Row = { line: 'scriptError.syntaxError', noLine: 'scriptError.syntaxError_noLine' }
const MODULE: Row = { line: 'scriptError.moduleError', noLine: 'scriptError.moduleError_noLine' }
const FILE: Row = { line: 'scriptError.fileError', noLine: 'scriptError.fileError_noLine' }
const ITEM: Row = { line: 'scriptError.itemError', noLine: 'scriptError.itemError_noLine' }
const VALUE: Row = { line: 'scriptError.valueError', noLine: 'scriptError.valueError_noLine' }
const ATTRIBUTE: Row = { line: 'scriptError.attributeError', noLine: 'scriptError.attributeError_noLine' }
const ZERO: Row = { line: 'scriptError.zeroDivisionError', noLine: 'scriptError.zeroDivisionError_noLine' }

/** 异常类型名 → 句子（后端给的是 `type(exc).__name__`，不带模块前缀） */
const BY_EXCEPTION: Record<string, Row> = {
  NameError: NAME,
  UnboundLocalError: NAME,
  SyntaxError: SYNTAX,
  IndentationError: SYNTAX,
  TabError: SYNTAX,
  ModuleNotFoundError: MODULE,
  ImportError: MODULE,
  FileNotFoundError: FILE,
  KeyError: ITEM,
  IndexError: ITEM,
  TypeError: VALUE,
  ValueError: VALUE,
  AttributeError: ATTRIBUTE,
  ZeroDivisionError: ZERO,
}

const OTHER = 'scriptError.other'

/** 行号：后端按线格式给字符串；只收正整数 */
export function scriptErrorLine(raw: unknown): number | null {
  const n = typeof raw === 'number' ? raw : typeof raw === 'string' && /^\d{1,9}$/.test(raw) ? Number(raw) : NaN
  return Number.isInteger(n) && n > 0 ? n : null
}

export function scriptErrorReason(exception: string | null | undefined, line: number | null): ScriptErrorReason {
  const row = exception ? BY_EXCEPTION[exception] : undefined
  if (!row) return { key: OTHER, values: {} }
  return line === null ? { key: row.noLine, values: {} } : { key: row.line, values: { line } }
}
