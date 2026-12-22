import { useEffect } from 'react'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'

/**
 * 打开项目后，项目里有数据文件、而画布上还没有任何图时，左栏先停在「数据」而不是「素材」（新手夜跑 12-14 至 12-21：
 * 「素材」只列由脚本生成的图，新用户找不到自己的 CSV，要自己想到切到「数据」）。
 *
 * 只在**每个项目第一次**满足条件时帮用户切一次：
 * - 左栏是开着的（用户关着就不替他打开）、停在默认的「素材」上（他已经去了别的页就不动）；
 * - 挂上之后用户自己换过页签（`leftTab` 变过）就不再替他换，包括数据清单还没回来的那几百毫秒里他点了「素材」；
 * - 教程项目不动（教程有自己的流程）。
 * 用户之后切回「素材」不会再被拉回去。
 */
// 「每个项目只帮切一次」的记录放模块级：画布一有对象 EmptyHint 就卸载，组件内的 ref 会跟着丢，
// 撤销 / 删光后重新挂上会把同一个项目当成第一次打开。
const decided = new Set<string>()
const touchedProjects = new Set<string>()

export function useDataFirstTab(hasData: boolean): void {
  const pj = useProjectStore((s) => s.project?.id ?? null)
  const tutorial = useProjectStore((s) => s.project?.tutorial === true)
  // 挂上之后（以及换项目之后）用户自己动过页签，就当他表过态
  useEffect(() => {
    const first = useUiStore.getState().leftTab
    return useUiStore.subscribe((s) => {
      if (s.leftTab !== first && pj) touchedProjects.add(pj)
    })
  }, [pj])
  useEffect(() => {
    if (!pj || tutorial || !hasData || decided.has(pj) || touchedProjects.has(pj)) return
    const ui = useUiStore.getState()
    decided.add(pj)
    if (!ui.leftOpen || ui.leftTab !== 'assets') return
    useUiStore.setState({ leftTab: 'data' })
  }, [pj, tutorial, hasData])
}
