/**
 * 项目级「文字背景框按字形上下居中」（ADR 0241 §二，分期 3b）。
 *
 * 引擎看不见项目文档，只认每张图的 override 列表；所以项目字段 `textBoxCentering === 'glyph'` 由这里
 * 展开成每张图一条图级 override `figure.text_box_centering = "glyph"`（引擎 `overrides.HANDLERS`
 * 同名键、块 `_bbox_default`），存进文档——保存、导出、写回、存档快照这些直接读文档 overrides 的后端路径
 * 与画布看到的是同一份。
 *
 * **只跟着「本来就由引擎画」的图走（维护者 2026-12-16 选乙）**：脚本现画的 runtime 图、带真实修改或
 * 用户点过「用脚本重画」的图。没改过、直接显示脚本自己存的 PDF / 位图原件的图不加——这条从不成为重画的
 * 理由，原件照旧逐像素是用户的文件；第一次改它、它改由引擎画时一并带上。计算图表不加（它们按自己的渲染档出图）。
 *
 * 这条不是用户的修改：「N 项已修改」与恢复菜单的数字不数它（`overrideCounts.userEditCount`），零编辑判据
 * 不把它当真实修改（`artifactValidation.hasRealEdits` ↔ 后端 `app._real_edits`，严格同源）。
 * 什么时候补、什么时候撤由 `syncProjectCentering` 在每次文档提交的收尾统一做（`documentStore.produceStamped`），
 * 不散在几十个写 override 的地方：撤销 / 重做按同一条补丁走，所以永远自洽。
 */
import { hasRealEdits, isAdoptedPanel } from '@/lib/artifactValidation'
import { isJustBakedBaselineOf, type BakedBaselineFacts } from '@/lib/bakedBaseline'
import type { CanvasObject, PanelObject, PanelOverride } from '@/types/document'

export type TextBoxCentering = 'glyph' | 'layout'

/** 字段缺失 / 不认识的值 = `layout`（本版之前的项目，ADR 0241 §二） */
export const centeringOf = (raw: unknown): TextBoxCentering => (raw === 'glyph' ? 'glyph' : 'layout')

export const PROJECT_CENTERING_OVERRIDE: Readonly<PanelOverride> = Object.freeze({
  gid: 'figure',
  prop: 'text_box_centering',
  value: 'glyph',
})

/** 这一条是不是项目默认展开出来的那条（不论值） */
export const isProjectCenteringOverride = (o: Pick<PanelOverride, 'gid' | 'prop'>): boolean =>
  o.gid === PROJECT_CENTERING_OVERRIDE.gid && o.prop === PROJECT_CENTERING_OVERRIDE.prop

/** 面板的 overrides；缺了这个数组（极旧 / 手写的文档）按空表看，不在这里补一个出来 */
const overridesOf = (panel: PanelObject): readonly PanelOverride[] =>
  Array.isArray(panel.overrides) ? panel.overrides : []

/** 素材的写回基线事实（`assetStore.byId[fileId]`）；取不到 = 没有基线 */
export type BakedFactsOf = (fileId: string) => BakedBaselineFacts | undefined

/**
 * 不看项目默认那条时，这张图是不是本来就由引擎画（乙：只有这些图跟项目默认）。
 * 写回过的 PDF 放上来时 overrides 是抄来的基线，与磁盘文件里烙好的一致：画布显示原件、不重画
 * （`isJustBakedBaselineOf`，`useEngineSync.renderTargets` 同一条判据），所以也不算（Codex #3022 P2）。
 */
export function drawnByEngineWithout(panel: PanelObject, factsOf?: BakedFactsOf): boolean {
  if (panel.chart || panel.chartSource !== undefined) return false
  if (panel.fileKind === 'runtime') return true
  const rest = overridesOf(panel).filter((o) => !isProjectCenteringOverride(o))
  if (isAdoptedPanel(panel)) return panel.showsRedraw === true || hasRealEdits(rest)
  return rest.length > 0 && !isJustBakedBaselineOf(rest, factsOf?.(panel.fileId))
}

/**
 * 按项目字段把每张图的那一条补上 / 撤掉（就地改 immer draft）。只动这一条，别的 override 顺序不变；
 * 补在末尾。值不是 `glyph` 时一张图都不留这条（旧项目从来没有它，什么都不发生）。
 */
export function syncProjectCentering(
  draft: { objects: CanvasObject[] },
  centering: TextBoxCentering,
  factsOf?: BakedFactsOf,
): void {
  for (const o of draft.objects) {
    if (o.type !== 'panel') continue
    const at = overridesOf(o).findIndex(isProjectCenteringOverride)
    const want = centering === 'glyph' && drawnByEngineWithout(o, factsOf)
    if (want) {
      if (at < 0) o.overrides = [...overridesOf(o), { ...PROJECT_CENTERING_OVERRIDE }]
      else if (o.overrides[at].value !== PROJECT_CENTERING_OVERRIDE.value) o.overrides[at].value = PROJECT_CENTERING_OVERRIDE.value
    } else if (at >= 0) {
      o.overrides = o.overrides.filter((p) => !isProjectCenteringOverride(p))
    }
  }
}
