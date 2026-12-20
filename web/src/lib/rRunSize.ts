import type { PageColumn } from './pageColumns'

/**
 * 「用 R 运行」对话框的默认图幅（mm）：宽取当前画布规范的单栏宽（没有单栏就取第一档栏位），
 * 高保持 R 默认 6×4 英寸的 3:2。用户在对话框里手填的值照旧优先，这里只给初值。
 * 栏位的唯一出处是 `pageColumns.resolvePageColumns`，这里不写第二个数。
 */
export function rRunDefaultSizeMm(columns: PageColumn[]): { width: number; height: number } | null {
  const column = columns.find((c) => c.id === 'single') ?? columns[0]
  if (!column || !Number.isFinite(column.w) || column.w <= 0) return null
  const round = (v: number) => Math.round(v * 10) / 10
  return { width: round(column.w), height: round((column.w * 2) / 3) }
}
