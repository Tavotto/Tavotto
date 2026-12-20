import { useDocumentStore } from '@/store/documentStore'

/**
 * 不经 `switchDocument`、直接用仓库初始状态（初始状态 = 新建项目，ADR 0241 分期 4 起带 `textBoxCentering: 'glyph'`）的用例：
 * 把项目字段改回分期 4 之前的样子（同 `oldProject`）。与文字居中无关、断言精确 override 列表的用例用。
 */
export function forgetProjectCentering(): void {
  useDocumentStore.setState((s) => ({ projectMeta: { ...s.projectMeta, textBoxCentering: undefined } }))
}
