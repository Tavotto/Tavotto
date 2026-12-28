import { figureFontChoice, figureFontPart } from '@/lib/figureFontChoice'
import { COPY_PROP, isCopyGid } from '@/lib/figureElementCopy'
import { isRedrawFrameOverride } from '@/lib/scriptedBitmaps'
import { isProjectCenteringOverride } from '@/lib/textBoxCentering'
import type { PanelObject, PanelOverride } from '@/types/document'

/**
 * 「恢复」动作的对象与数量（审计 T32）。
 *
 * 属性页的两颗恢复按钮各自说清自己的对象——「恢复此元素 · 3 项」「恢复整张图 ·
 * 22 项」——数字必须来自同一组 overrides，而不是各处自己 filter 一遍：数量对不上
 * 的时候用户会以为按下去清掉的是另一批东西。这里是那一份判据；快速编辑的右键
 * 菜单、属性页、历史标签都从这儿取数。
 */
export interface OverrideCounts {
  /** 落在这个元素（gid）上的修改数；没有 gid 时为 0。图内副本不数 `copy_of` 那条（它是副本的存在本身，不是「修改」；恢复不动它，ADR 0207） */
  element: number
  /** 整张图的修改总数（含写回时继承的基线） */
  figure: number
}

/** 不是用户改的那几条记号：「用脚本重画」（`isRedrawFrameOverride`）、项目默认的文字居中（`isProjectCenteringOverride`） */
const isMarker = (o: PanelOverride): boolean => isRedrawFrameOverride(o) || isProjectCenteringOverride(o)

type Sourced = readonly PanelOverride[] | undefined

type SourceOwner = Pick<PanelObject, 'fileId' | 'chart' | 'sourceStyles'>
type SourcedPanel = SourceOwner & Pick<PanelObject, 'overrides'>

/** 这张图自带的来源样式；没有、或那一份属于另一张图（素材或原场景对不上）时是 undefined */
export function sourceOverridesOf(panel: SourceOwner): PanelOverride[] | undefined {
  const { sourceStyles: styles, chart } = panel
  return styles && styles.of.fileId === panel.fileId && styles.of.sceneDigest === chart?.model.scene_digest
    ? styles.overrides
    : undefined
}

/** 记下来源样式，绑在面板**此刻**的素材与原场景上：同一次提交里要先换好 `fileId` / `chart` 再调 */
export function setSourceOverrides(panel: SourceOwner, overrides: PanelOverride[]): void {
  const sceneDigest = panel.chart?.model.scene_digest
  panel.sourceStyles = { of: { fileId: panel.fileId, ...(sceneDigest && { sceneDigest }) }, overrides }
}

const keyOf = (o: { gid: string; prop: string }) => JSON.stringify([o.gid, o.prop])
/** 同一 (gid, prop) 取最后一条（`effectiveOverride` 同一口径） */
const effectiveByKey = (list: readonly PanelOverride[]) => new Map(list.map((o) => [keyOf(o), o]))
const sameValue = (a: PanelOverride | undefined, b: PanelOverride | undefined) =>
  !!a === !!b && JSON.stringify(a?.value) === JSON.stringify(b?.value)

/**
 * 用户改过的那几条（不数记号，见 `isMarker`）。有来源样式时只数与来源的差别，两个方向都算：
 * 改了值、新增的，以及来源里有、此刻列表里没有的（给出来源那一条）。同一地址有重复项时只看生效的那条。
 */
export function userEdits(overrides: readonly PanelOverride[], source?: Sourced): PanelOverride[] {
  if (!source) return overrides.filter((o) => !isMarker(o))
  const now = effectiveByKey(overrides)
  const from = effectiveByKey(source)
  return [
    ...[...now.values()].filter((o) => !isMarker(o) && !sameValue(o, from.get(keyOf(o)))),
    ...[...from.values()].filter((o) => !isMarker(o) && !now.has(keyOf(o))),
  ]
}

/**
 * 这张图上要带出去的修改（发给 AI 的上下文、同步到别的图）：原图自带的样式不是用户做的，不带。
 * 没有来源样式的面板原样返回整份列表。
 */
export function editsToCarry(panel: SourcedPanel): PanelOverride[] {
  const { overrides } = panel
  const source = sourceOverridesOf(panel)
  if (!source) return overrides
  return userEdits(overrides, source).filter((o) => overrides.includes(o))
}

export function userEditCount(overrides: readonly PanelOverride[], source?: Sourced): number {
  return userEdits(overrides, source).length
}

/** 这个属性是不是用户改过（属性行的状态点与恢复按钮用） */
export function isEdited(
  panel: SourcedPanel,
  gid: string,
  prop: string,
): boolean {
  const at = (o: PanelOverride) => o.gid === gid && o.prop === prop
  const source = sourceOverridesOf(panel)
  if (!source) return panel.overrides.some(at)
  return !sameValue(panel.overrides.findLast(at), source.findLast(at))
}

/**
 * 把 `targets` 这几个地址放回来源样式：来源里有值就换回那个值，没有才删。
 * 结果与来源只差顺序时直接用来源那份，「全部恢复」之后与刚导入逐字相同。
 */
export function restoredOverrides(
  overrides: readonly PanelOverride[],
  source: Sourced,
  targets: readonly { gid: string; prop: string }[],
): PanelOverride[] {
  const hit = new Set(targets.map(keyOf))
  const from = effectiveByKey(source ?? [])
  const placed = new Set<string>()
  const out: PanelOverride[] = []
  for (const o of overrides) {
    const key = keyOf(o)
    if (!hit.has(key)) out.push(o)
    else if (from.has(key) && !placed.has(key)) {
      out.push(structuredClone(from.get(key)!))
      placed.add(key)
    }
  }
  for (const [key, o] of from) if (hit.has(key) && !placed.has(key)) out.push(structuredClone(o))
  if (source && out.length === source.length && userEdits(out, source).length === 0)
    return structuredClone([...source])
  return out
}

export function overrideCounts(
  overrides: readonly PanelOverride[],
  gid: string | null | undefined,
  source?: Sourced,
): OverrideCounts {
  const edits = userEdits(overrides, source)
  const element = gid
    ? edits.filter((o) => o.gid === gid && !(o.prop === COPY_PROP && isCopyGid(gid))).length
    : 0
  return { element, figure: edits.length }
}

/**
 * 字体的一半（英文 / 中文）是不是用户改过。两半共用一条 `fontfamily`，原图只给了英文那半时
 * 不能因为整条在列表里就说两半都改过。
 */
export function isFontPartEdited(
  panel: SourcedPanel,
  gid: string,
  part: 'primary' | 'fallback',
): boolean {
  const at = (o: PanelOverride) => o.gid === gid && o.prop === 'fontfamily'
  const value = panel.overrides.findLast(at)?.value
  const source = sourceOverridesOf(panel)
  if (source)
    return JSON.stringify(figureFontPart(value, part)) !==
      JSON.stringify(figureFontPart(source.findLast(at)?.value, part))
  const choice = figureFontChoice(value)
  return part === 'fallback' ? !!choice : choice ? choice.primary !== null : value !== undefined
}

/**
 * 存工程副本前的预览改了哪些地址，来源样式跟着改哪些：只有「原图现在长这样」的那几条。
 * 按 (gid, prop) 逐条判断——预览前与来源相同（用户没改过），并且后端在 `original` 里点名这一条
 * （新值读自原图，或撤掉的是继承下来、用户没动过的值）。没点名的一律不跟：用户改过的值取了近似、
 * 由用户修改推算出的值都仍算修改，宁可多算一处，也不能丢掉「恢复」。
 */
export function followedSource(
  source: readonly PanelOverride[],
  before: readonly PanelOverride[],
  after: readonly PanelOverride[],
  original: readonly { gid: string; prop: string }[],
): PanelOverride[] {
  const was = effectiveByKey(before)
  const is = effectiveByKey(after)
  const from = effectiveByKey(source)
  const native = new Set(original.map(keyOf))
  const changed = [...new Map([...was, ...is])].filter(([key]) =>
    !sameValue(was.get(key), is.get(key)) && sameValue(was.get(key), from.get(key)) && native.has(key),
  )
  const hit = new Set(changed.map(([key]) => key))
  return [
    ...source.filter((o) => !hit.has(keyOf(o))),
    ...changed.flatMap(([key]) => (is.has(key) ? [{ ...is.get(key)! }] : [])),
  ]
}
