import { preparationPanelEnabled } from '@/lib/preparationFlag'
import { scriptTarget, useProjectPreparationStore } from '@/store/projectPreparationStore'
import { isBusyPhase, useScriptRunStore } from '@/store/scriptRunStore'
import { msg } from '@/i18n'
import type { CanvasDropPlace } from '@/lib/canvasScriptDrop'
import { useDocumentStore } from '@/store/documentStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { useUiStore } from '@/store/uiStore'

/**
 * 「运行这个脚本」的唯一入口：素材库脚本行、素材卡 ▷ / 菜单、运行时图卡都走这里，行为一致。
 *
 * 开关开着（默认）：打开准备面板并认领后端的 run_when_ready（检查 → 授权 → 运行 → 进入编辑），失败落在同一张
 * 「运行出错了」卡上；同时丢掉这个脚本先前那条旧试运行行——否则它留着的旧失败会压过这一次准备结局，
 * 脚本在列表里一直停在旧分组（QA 1207 P1-4）。开关关闭时回到旧的同步试运行。正在跑的脚本不重入。
 */
export function runScriptFromEntry(script: string): void {
  const run = useScriptRunStore.getState().byScript[script]
  if (run && isBusyPhase(run.phase)) return
  if (preparationPanelEnabled()) {
    useScriptRunStore.getState().reset(script)
    void useProjectPreparationStore.getState().open(scriptTarget(script, { reuse: true }), { run: true })
    return
  }
  void useScriptRunStore.getState().run(script)
}

/**
 * 没运行过的脚本卡「放进当前画布」：拖到画布上、素材库的 ＋ / Shift+Enter / 右键「添加到画布」都走这里。
 * 与拖一个 .py 到画布同一条路——运行它，出图后放进 `place` 那张画布（`PrepEntry.placeIn`，出图时走 `planFigureAdd`）；
 * 失败落在准备面板的失败卡上。这一刻就说一句「正在运行……出图后放进这张画布」（复用 `canvasDrop.running`）。
 */
export function runScriptIntoCanvas(script: string, place: CanvasDropPlace): void {
  const run = useScriptRunStore.getState().byScript[script]
  if (run && isBusyPhase(run.phase)) return // 已经在跑：不重入，卡片上本来就显示「运行中」
  if (!preparationPanelEnabled()) {
    void useScriptRunStore.getState().run(script)
    return
  }
  useScriptRunStore.getState().reset(script)
  void useProjectPreparationStore.getState().open(scriptTarget(script, { reuse: true }), { run: true, placeIn: { ...place, stay: true } })
  // 进行中，不是「做成了」：转圈而不是 ✓；出图放进画布后由「已加入画布」收尾
  useUiStore.getState().setStatus(msg('canvasDrop.running', { name: script.split('/').pop() ?? script }, 'workspace'), 'progress')
}

/** 素材 id 是不是「还没运行过」的由脚本生成卡（没有描述符：尺寸与内容运行后才知道）；是就返回它的脚本 */
export function unrunScriptOf(assetId: string): string | null {
  const a = useRuntimeAssetStore.getState().assets?.find((x) => x.id === assetId)
  return a && !a.descriptor ? a.script : null
}

/** 把素材加进当前画布：没运行过的由脚本生成卡 = 运行它、出图后放进来；其余照旧加图。`at` = 拖放落点（mm） */
export function runScriptOrAdd(assetId: string, at: { x: number; y: number } | undefined, addNow: () => void): void {
  const script = unrunScriptOf(assetId)
  if (!script) return addNow()
  runScriptIntoCanvas(script, { canvasId: useDocumentStore.getState().activeCanvasId, ...(at ? { at } : {}) })
}
