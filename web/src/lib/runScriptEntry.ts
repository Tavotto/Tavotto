import { preparationPanelEnabled } from '@/lib/preparationFlag'
import { scriptTarget, useProjectPreparationStore } from '@/store/projectPreparationStore'
import { isBusyPhase, useScriptRunStore } from '@/store/scriptRunStore'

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
