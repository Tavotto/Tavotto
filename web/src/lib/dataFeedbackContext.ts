import type { DiagDataContext } from '@/lib/api'
import { useDataFigureStore } from '@/store/dataFigureStore'

/**
 * 屏幕上这张表的上下文（ADR 0231 二期）：**与数据页发 `propose` 时同一组参数**（`dataFigureStore.proposeInner`：整理好的表 `prepared` > 合画 `tables` > 单份 `table` + `sheet`），
 * 引擎凭它查内存里的来源登记；路径不是用来读文件的。没有选中的表 = null（入口照旧能打开窗口，只是不提供附件）。
 */
export function dataContextOf(): DiagDataContext | null {
  const s = useDataFigureStore.getState()
  const prepared = s.group ? null : s.prepared
  if (prepared) return { prepared }
  if (s.group) return { tables: s.group.map((r) => ({ path: r.path, ...(r.sheet == null ? {} : { sheet: r.sheet }) })) }
  if (s.selected) return { table: s.selected.path, ...(s.selected.sheet == null ? {} : { sheet: s.selected.sheet }) }
  return null
}
