/**
 * 项目默认的文字居中标记（ADR 0241）：`figure.text_box_centering`。由 `lib/textBoxCentering.syncProjectCentering`
 * 在文档写入口按项目字段派生，不是谁的修改。放在这个**不依赖任何模块**的叶子里，好让基线判据、图源判据这些
 * 被 `textBoxCentering` 依赖的底层模块也能认它而不成环。
 *
 * 判「用户改没改过」的地方去掉它（`userEditCount`、`hasRealEdits`、方案的 `samePatches`……）；判「画出来的
 * 东西是不是那一份」的地方**不能**去掉（烘焙基线 `isJustBakedBaselineOf`、存档配对 `sameFigureInputs`）：
 * 带不带它画出来的框不一样。
 */
import type { PanelOverride } from '@/types/document'

export const PROJECT_CENTERING_OVERRIDE: Readonly<PanelOverride> = Object.freeze({
  gid: 'figure',
  prop: 'text_box_centering',
  value: 'glyph',
})

/** 这一条是不是项目默认展开出来的那条（不论值） */
export const isProjectCenteringOverride = (o: Pick<PanelOverride, 'gid' | 'prop'>): boolean =>
  o.gid === PROJECT_CENTERING_OVERRIDE.gid && o.prop === PROJECT_CENTERING_OVERRIDE.prop

/** 去掉这条标记之后的列表（只给「用户改没改过」这类判据用） */
export const withoutProjectCentering = <T extends Pick<PanelOverride, 'gid' | 'prop'>>(list: readonly T[]): T[] =>
  list.filter((o) => !isProjectCenteringOverride(o))
