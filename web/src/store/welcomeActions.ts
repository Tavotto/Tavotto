/**
 * 欢迎状态上的两个动作（体验报告 v3.1 第 1 条）。界面只发意图，编排在这里；打开项目零执行（ADR 0013 §6）——
 * 只有用户点了按钮才加图、才运行。
 *
 * * `addWelcomeItems`：已有的图按清单顺序经 `addFigureToLayout` 依次加入（并成**一条**可撤销历史「添加 N 张图」），
 *   尚未生成的脚本交给 `batchPrepareStore` 在后台逐张生成、放进发起时的这张画布；
 * * `openWelcomeSingle`：清单只有 1 项时的「打开」——已有的图 `openFastEdit`，脚本走现有「打开并运行」，跑完由
 *   `enterEdit` 进入单图编辑（与「放入单图即进入单图编辑」的既定设计一致，不先放进画布）。
 */
import { msg } from '@/i18n/message'
import { batchGridCells, type Cell } from '@/lib/batchGrid'
import type { WelcomeItem } from '@/lib/welcomeItems'
import { useBatchPrepareStore } from '@/store/batchPrepareStore'
import { useDocumentStore } from '@/store/documentStore'
import { finishActiveGesture } from '@/store/gestureCoordinator'
import { scriptTarget, useProjectPreparationStore } from '@/store/projectPreparationStore'
import { addFigureToLayout, openFastEdit } from '@/store/workspace'

export function addWelcomeItems(items: readonly WelcomeItem[]): void {
  // 离散动作先收掉开着的连续编辑（否则加图会并进它的事务，squashTop 也会因事务未结束而不并）
  finishActiveGesture()
  const doc = useDocumentStore.getState()
  const before = doc.past.length
  let added = 0
  // 点击时按本批总数与纸面一次算好格子：第 i 项占第 i 格（已有的图立即放入，待生成的生成后放进自己的格）
  const cells = batchGridCells(doc.doc.page, items.length)
  const scriptCells: Record<string, Cell> = {}
  items.forEach((it, i) => {
    if (it.kind === 'script') scriptCells[it.script] = cells[i]
    else if (addFigureToLayout(it.panel.id, { cell: cells[i], select: false, quiet: true }) === 'added') added += 1
  })
  // 一次点击一条历史：撤销一下回到点击之前（只并本次加图产生的那几条）
  const grew = useDocumentStore.getState().past.length - before
  if (grew > 1) useDocumentStore.getState().squashTop(grew, msg('stage.batchHistory', { count: added }, 'workspace'))
  const entry = grew > 0 ? (useDocumentStore.getState().past.at(-1) ?? null) : null
  const scripts = items.flatMap((it) => (it.kind === 'script' ? [it.script] : []))
  if (added === 0 && scripts.length === 0) return
  useBatchPrepareStore.getState().start(scripts, { added, entry, cells: scriptCells })
}

export function openWelcomeSingle(item: WelcomeItem): void {
  if (item.kind === 'figure') {
    openFastEdit(item.panel.id)
    return
  }
  void useProjectPreparationStore.getState().open(scriptTarget(item.script, { reuse: true }), { run: true })
}
