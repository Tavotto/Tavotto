/**
 * 推荐配色的动作（ADR 0210 §一、§四）：读这张画布的系列 → 对上文档里的色键表 → 一次 commit 写回。
 *
 * - 读：每张面板的**结构性** manifest（`structuralPanelManifest`）。这里只要「有哪些系列、叫什么、
 *   身份摘要是什么」，与几何无关；刚写完颜色、新一版还没渲染回来时照样列得出组，不会闪空。
 * - 写：`documentStore.commit` 一次——色键表、每张面板的颜色 override、样式登记的让渡都在同一条历史里，
 *   一次撤销全部回去（ADR 0210 §一）。override 走 `actions.writePaletteOverrides`（与其它写入同一个 upsert）。
 * - 手改过的颜色不覆盖（`planPalette` 跳过）；画布样式写的颜色（`styleOwned` 登记、值仍是样式写的那个）
 *   归配色接手，并从样式的登记里注销，之后样式再改不会把它改回去。
 *
 * 界面入口在 `components/left/CanvasPaletteSection.tsx`，由 `lib/paletteUi.ts` 的总开关控制（1.0 起打开）。
 */
import { msg, type UiMessage } from '@/i18n'
import { aliasCovered } from '@/lib/aliasOverrides'
import { paletteById, type CatalogPalette } from '@/lib/palette/catalog'
import {
  canvasSlots,
  collectSeries,
  emptyTable,
  unidentifiedPanelIds,
  mergeKeys,
  readColorKeys,
  reconcile,
  setNeutral,
  setScheme,
  type ColorKeyTable,
  type Reconciled,
} from '@/lib/palette/colorKeys'
import { mergeOwned, planPalette } from '@/lib/palette/plan'
import { schemeOfTable, userPalettesOf, userScheme } from '@/lib/palette/userPalettes'
import { initialScheme } from '@/lib/palette/rank'
import { ownedLive, releaseOwned } from '@/lib/styleOwned'
import type { FigureDocument, PanelObject } from '@/types/document'
import { writePaletteOverrides } from './actions'
import { useDocumentStore, writesBlocked } from './documentStore'
import {
  finishActiveGesture,
  hasActiveGesture,
  hasActivePointerGesture,
  subscribeGestureCoordinator,
} from './gestureCoordinator'
import { paletteUi } from '@/lib/paletteUi'
import type { PalettePreviewEntry } from './palettePreviewStore'
import { useProfileStore } from './profileStore'
import { requestRender } from './renderScheduler'
import { structuralPanelManifest, useRenderStore } from './renderStore'

const hist = (key: string, values?: Record<string, unknown>): UiMessage =>
  msg(`history.${key}`, values, 'workspace')

const panelsOf = (doc: FigureDocument): PanelObject[] =>
  doc.objects.filter((o): o is PanelObject => o.type === 'panel')

/** 这张画布此刻的分组（没有表时按一张空表推：只读，不写文档） */
export function canvasPaletteState(
  doc: FigureDocument,
  renders: Parameters<typeof structuralPanelManifest>[0] = useRenderStore.getState(),
): Reconciled & { stored: boolean; pendingPanels: number; rasterPanels: number; unidentifiedPanels: number } {
  const stored = readColorKeys(doc.colorKeys)
  const panels = panelsOf(doc)
  const series = collectSeries(panels, (p) => structuralPanelManifest(renders, p))
  // 没进任何一组的图，各说一句原因：还没画好（暂时没有 manifest）、位图（本来就没有系列）、系列没有图例名
  const noManifest = panels.filter((p) => !structuralPanelManifest(renders, p))
  const base = stored ?? emptyTable('')
  const rec = reconcile(base, series)
  // 还没建过表：按此刻的组挑首选方案（默认方案过得了就用它，ADR 0210 §八）
  const scheme = stored?.scheme || initialScheme(canvasSlots(rec.groups, rec.unlabeled))
  return {
    ...rec,
    table: setScheme(rec.table, scheme),
    stored: !!stored,
    pendingPanels: noManifest.filter((p) => p.fileKind !== 'raster').length,
    rasterPanels: noManifest.filter((p) => p.fileKind === 'raster').length,
    // 有数据型的面没人认领、又认不出数据系列的图：整张不上色（ADR 0210 修订 2026-12-09）
    unidentifiedPanels: unidentifiedPanelIds(panels, (p) => structuralPanelManifest(renders, p)).length,
  }
}

/** 应用结果：写了几条、有几条因为手改过而没动、有几组色数不够没上色 */
export interface PaletteApplyResult {
  written: number
  skipped: number
  uncolored: number
}

/**
 * 把 `next`（已经改好方案 / 合并 / 中性设置的表）连同颜色一起写进文档：一次 commit。
 * 拿不到方案（目录里没有这个 id，比如被许可开关排除了）就什么都不写。
 */
function planTable(doc: FigureDocument, edit: (t: ColorKeyTable) => ColorKeyTable) {
  const state = canvasPaletteState(doc)
  const edited = edit(state.table)
  // 插件在没建表时写的那几格（`paletteOwned`）也是配色写的：只在写入计划里认，不让界面把画布当成选过方案
  const table = { ...edited, owned: mergeOwned(edited.owned, doc.paletteOwned) }
  const palette: CatalogPalette | null = schemeOfTable(table)
  if (!palette) return null
  // 编辑后的表重新对一遍组（合并 / 中性改了槽，组的颜色跟着变）
  const series = state.groups.flatMap((g) => g.series).concat(state.unlabeled)
  const rec = reconcile(table, series)
  const panels = panelsOf(doc)
  // 与写入时 `upsertOverrides` 清窄端用同一份 manifest：它会清的，这里先看有没有用户手改
  const renders = useRenderStore.getState()
  const plan = planPalette(
    rec.table,
    palette,
    rec.groups,
    panels,
    (p, gid, prop) => !!ownedLive(doc, p, gid, prop),
    (p, gid, prop) => aliasCovered(structuralPanelManifest(renders, p), gid, prop),
    rec.unlabeled,
  )
  return { rec, plan }
}

function commitTable(label: UiMessage, edit: (t: ColorKeyTable) => ColorKeyTable): PaletteApplyResult | null {
  finishActiveGesture()
  const doc = useDocumentStore.getState().doc
  const planned = planTable(doc, edit)
  if (!planned) return null
  const { rec, plan } = planned
  useDocumentStore.getState().commit(label, (d) => {
    for (const { panel, patches, removals } of plan.panels) {
      const o = d.objects.find((x) => x.id === panel.id)
      if (o?.type !== 'panel') continue
      writePaletteOverrides(o, patches, removals)
    }
    // 样式登记过的那几格归配色了：从样式的登记里注销，样式以后再改不会把它改回去。
    // 按 `plan.owned`（配色接手的**每一格**）注销，不按 `patches`：颜色恰好已经是这套方案那一格的，
    // 计划里不写 patch，但它同样归配色了——留着样式的登记，脚本原色一变，样式让位时会把配色选的颜色删掉
    const ownedByPanel = new Map<string, { gid: string; prop: string }[]>()
    for (const k of plan.owned) {
      const list = ownedByPanel.get(k.panel) ?? []
      list.push({ gid: k.gid, prop: k.prop })
      ownedByPanel.set(k.panel, list)
    }
    for (const [id, keys] of ownedByPanel) {
      const o = d.objects.find((x) => x.id === id)
      if (o?.type === 'panel') releaseOwned(d, o, keys)
    }
    d.colorKeys = { ...rec.table, owned: plan.owned }
    delete d.paletteOwned
  })
  for (const { panel } of plan.panels) {
    const next = useDocumentStore.getState().doc.objects.find((x) => x.id === panel.id)
    if (next?.type === 'panel') requestRender(next, true)
  }
  return {
    written: plan.panels.reduce((n, p) => n + p.patches.length, 0),
    skipped: plan.skipped.length,
    uncolored: plan.uncolored.length,
  }
}

/** 一个方案 id 此刻指的是哪套：目录里的、本机自建的，或这份文档自己带着快照的那一套 */
function schemeById(id: string): CatalogPalette | null {
  const known = paletteById(id)
  if (known) return known
  const mine = userPalettesOf(useProfileStore.getState().palettes, 'categorical').map(userScheme).find((p) => p.id === id)
  if (mine) return mine
  const stored = readColorKeys(useDocumentStore.getState().doc.colorKeys)
  return stored?.scheme === id ? schemeOfTable(stored) : null
}

/** 目录方案只存 id；自建的把名字与颜色一起存进文档 */
const withScheme = (t: ColorKeyTable, p: CatalogPalette): ColorKeyTable =>
  setScheme(t, p.id, paletteById(p.id) ? undefined : { name: p.name, colors: [...p.colors] })

/**
 * 选用一套方案（换方案只换「槽 → 颜色」，组与槽不动）。`merges` = 同一次里顺手并掉的组
 * （第一次建表时确认对话框里点了「并成一组」），与上色在同一条历史里。
 */
export function applyPaletteScheme(
  schemeId: string,
  merges: readonly { into: string; from: string }[] = [],
): PaletteApplyResult | null {
  const p = schemeById(schemeId)
  if (!p) return null
  return commitTable(hist('applyPalette', { name: p.name }), (t) =>
    withScheme(merges.reduce((acc, m) => mergeKeys(acc, m.into, m.from), t), p),
  )
}

/**
 * 选用这套方案**会**写下的颜色，按面板摊开、带上每个元素的 role——画布预览用（ADR 0210 §六）。
 * 与 `applyPaletteScheme` 走同一个 `planTable`：预览里看到的就是选用后会写的那些格（手改过的照样跳过）。
 * 只读，不碰文档。
 */
export function planPaletteSchemePreview(schemeId: string): PalettePreviewEntry[] {
  const scheme = schemeById(schemeId)
  if (!scheme) return []
  const doc = useDocumentStore.getState().doc
  const planned = planTable(doc, (t) => withScheme(t, scheme))
  if (!planned) return []
  const renders = useRenderStore.getState()
  return planned.plan.panels.flatMap(({ panel, patches }) => {
    const manifest = structuralPanelManifest(renders, panel)
    const roles = new Map((manifest?.elements ?? []).map((e) => [e.gid, e.role]))
    const withRole = patches.flatMap((p) => {
      const role = roles.get(p.gid)
      return role ? [{ gid: p.gid, prop: p.prop, value: p.value, role }] : []
    })
    return withRole.length ? [{ panelId: panel.id, patches: withRole, sizeMm: manifest?.size_mm }] : []
  })
}

/** 把一组设成 / 取消中性灰（用户确认之后才调，ADR 0210 §四：只建议，不自动生效） */
export function setPaletteGroupNeutral(key: string, on: boolean): PaletteApplyResult | null {
  return commitTable(hist(on ? 'paletteNeutralOn' : 'paletteNeutralOff'), (t) => setNeutral(t, key, on))
}

/** 把同名不同身份的两组并成一组（中等证据，用户点「并入」才合） */
export function mergePaletteGroups(into: string, from: string): PaletteApplyResult | null {
  return commitTable(hist('paletteMerge'), (t) => mergeKeys(t, into, from))
}

/**
 * 方案选定之后才画好的图（manifest 刚就绪）：按当前方案补一次色，不用用户再选一次。
 *
 * - 只补「从没被配色碰过」的面板（`colorKeys.owned` 里没有它）；手改过的格 `planPalette` 照旧跳过。
 * - 「待补面板」= 有 manifest、还没评估过的面板，每次触发时现算，没有另存的队列。执行条件三个同时满足：
 *   写闸开着（`writesBlocked`：只读窗口 / 占位文档不写）、没有手势进行中、没有可重做的历史（`future` 为空，
 *   补色这一次 commit 会清掉 redo）。不满足就什么都不动、也不记已评估，等条件满足的下一个信号再补：
 *   渲染落账、手势登记 / 注销、文档变化（含新编辑落下后 `future` 清空）都会重试。
 * - 每张面板只在**评估完成**后记入 `evaluated`：评估后没有可写的，或 commit 真的落下了。commit 被写闸静默拒绝
 *   不算（文档引用没变）——之后恢复可写还会补。所以每次渲染都不会重复写，用户撤销这次补色之后也不会被补回。
 * - 补色是一次 commit、进撤销栈（标题「配色：补上新画好的图」）。
 */
const evaluated = new Set<string>()

export function backfillPalette(): void {
  if (!paletteUi()) return
  const before = useDocumentStore.getState()
  if (!before.doc.colorKeys) return
  if (hasActiveGesture() || hasActivePointerGesture()) return
  if (before.future.length > 0) return
  if (writesBlocked(false)) return
  const doc = before.doc
  const stored = readColorKeys(doc.colorKeys)
  if (!stored) return
  const renders = useRenderStore.getState()
  const fresh = panelsOf(doc).filter((p) => !evaluated.has(p.id) && structuralPanelManifest(renders, p))
  if (!fresh.length) return
  const ownedPanels = new Set(stored.owned.map((o) => o.panel))
  const only = new Set(fresh.filter((p) => !ownedPanels.has(p.id)).map((p) => p.id))
  const planned = only.size ? planTable(doc, (t) => t) : null
  const panels = planned ? planned.plan.panels.filter((x) => only.has(x.panel.id)) : []
  if (!planned || !panels.length) {
    for (const p of fresh) evaluated.add(p.id)
    return
  }
  const { rec, plan } = planned
  useDocumentStore.getState().commit(hist('paletteBackfill'), (d) => {
    for (const { panel, patches, removals } of panels) {
      const o = d.objects.find((x) => x.id === panel.id)
      if (o?.type === 'panel') writePaletteOverrides(o, patches, removals)
    }
    const mine = plan.owned.filter((k) => only.has(k.panel))
    const byPanel = new Map<string, { gid: string; prop: string }[]>()
    for (const k of mine) byPanel.set(k.panel, [...(byPanel.get(k.panel) ?? []), { gid: k.gid, prop: k.prop }])
    for (const [id, keys] of byPanel) {
      const o = d.objects.find((x) => x.id === id)
      if (o?.type === 'panel') releaseOwned(d, o, keys)
    }
    d.colorKeys = { ...rec.table, owned: [...stored.owned, ...mine] }
  })
  // commit 被写闸拒绝时文档引用没变：不记已评估，等下次
  if (useDocumentStore.getState().doc === doc) return
  for (const p of fresh) evaluated.add(p.id)
  for (const { panel } of panels) {
    const next = useDocumentStore.getState().doc.objects.find((x) => x.id === panel.id)
    if (next?.type === 'panel') requestRender(next, true)
  }
}

// 触发：渲染结果落下、手势登记 / 注销、文档变化（微任务里做，不在 store 通知的调用栈里写文档）
const kick = () => queueMicrotask(backfillPalette)
useRenderStore.subscribe(kick)
subscribeGestureCoordinator(kick)
useDocumentStore.subscribe(kick)
