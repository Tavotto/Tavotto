/**
 * 「按期刊调整样式」的读与写（判据在 `lib/journalStyle`，这里只取数和落地）。
 *
 * - 读：当前画布每张图**此刻这一版**的 manifest（`exactPanelManifest`，与样式绑定同一口径——旧渲染的值
 *   不拿来判），逐个元素交给判据（页面 pt 换算在判据里，经 `stylePresets` 那一份），加上画布标注的字号。
 * - 写（只改不合要求的，Desk 卡 c-485b067c20）：字号 / 线宽逐个元素写 override、标注逐条改；样式只改它自己写着且出界的值
 *   与字体——画布跟随着样式就改那套样式（`editBoundStyleAll`），没跟随且要换字体才新建一套只含字体的样式再绑定。
 *   都是画布上的一次 commit、撤销一步。
 */
import { msg, type UiMessage } from '@/i18n'
import { journalCatalogUi } from '@/lib/journalUi'
import {
  FONT_FAMILY_ROLES,
  FONT_SIZE_SLOTS,
  LINE_WIDTH_SLOTS,
  journalStyleEdits,
  journalStyleTargets,
  type JournalElement,
  type JournalStyleResult,
  type JournalStyleWrite,
} from '@/lib/journalStyle'
import { effectiveOverride } from '@/lib/effectiveOverride'
import { isSubLabel, pagePtLens, type StyleProfileData } from '@/lib/stylePresets'
import { ownedLive } from '@/lib/styleOwned'
import type { FigureDocument, PanelObject, TextObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { useProfileStore } from './profileStore'
import { exactPanelManifest, useRenderStore } from './renderStore'
import { documentGeneration } from './styleWork'
import { bindCanvasStyle, canvasStyle, commitCanvasWrite, editBoundStyleAll, resolvedStyle } from './styleBinding'
import { useUiStore } from './uiStore'

const SLOTS: [string, string][] = [
  ...FONT_SIZE_SLOTS,
  ...LINE_WIDTH_SLOTS,
  ...FONT_FAMILY_ROLES.map((r): [string, string] => [r, 'fontfamily']),
]

/** 图上看到的元素。`style` 写了图例字号时，没有字号字段的图例看它的图例项（与 `planStyle` 落点一致） */
function observe(doc: FigureDocument, style: StyleProfileData | null): JournalElement[] {
  const out: JournalElement[] = []
  const state = useRenderStore.getState()
  const following = !!canvasStyle(doc)
  for (const o of doc.objects) {
    if (o.type !== 'panel' || o.hidden) continue
    const panel = o as PanelObject
    const m = exactPanelManifest(state, panel)
    if (!m) continue
    const lens = pagePtLens(panel)
    const push = (gid: string, role: string, prop: string, value: unknown) =>
      out.push({
        panel: panel.id,
        gid,
        role,
        prop,
        value,
        lens,
        protected: following && !!effectiveOverride(panel.overrides, gid, prop) && !ownedLive(doc, panel, gid, prop),
      })
    let legendWithoutSize = false
    for (const e of m.elements) {
      if (e.role === 'legend' && !e.editable.some((f) => f.prop === 'fontsize')) legendWithoutSize = true
      for (const [role, prop] of SLOTS) {
        if (e.role !== role) continue
        const f = e.editable.find((x) => x.prop === prop)
        if (f && f.value !== null && f.value !== undefined) push(e.gid, role, prop, f.value)
      }
    }
    if (legendWithoutSize && style?.element?.legend?.fontsize !== undefined) {
      for (const e of m.elements) {
        const f = e.role === 'legend_text' ? e.editable.find((x) => x.prop === 'fontsize') : undefined
        if (f && f.value !== null && f.value !== undefined) push(e.gid, 'legend', 'fontsize', f.value)
      }
    }
  }
  return out
}

/** 这张画布此刻按期刊要调的改动（没按期刊 = null；都合要求 = `edits` 空） */
export function journalStylePlan(
  renderable: readonly string[],
  doc: FigureDocument = useDocumentStore.getState().doc,
): ({ journal: string } & JournalStyleResult) | null {
  if (!journalCatalogUi()) return null
  const targets = journalStyleTargets(doc.profile)
  if (!targets) return null
  const binding = canvasStyle(doc)
  const style = binding ? resolvedStyle(binding) : null
  const result = journalStyleEdits(
    {
      style,
      elements: observe(doc, style),
      texts: doc.objects
        .filter((o): o is TextObject => o.type === 'text' && !o.hidden && !isSubLabel(o as TextObject))
        .map((t) => ({ id: t.id, sizePt: t.sizePt })),
      renderable,
    },
    targets,
  )
  return { journal: targets.journal, ...result }
}

/** 没跟随样式时新建的那套：只含字体（字号 / 线宽逐个元素写，不进样式） */
function fontStyleData(writes: JournalStyleWrite[]): StyleProfileData | null {
  const data: StyleProfileData = { element: {}, pt_basis: 'page' }
  for (const e of writes) {
    if (e.kind === 'element' && e.prop === 'fontfamily') data.element[e.role] = { fontfamily: e.value }
  }
  return Object.keys(data.element).length ? data : null
}

/** 用户点了「按期刊调整」：一次可撤销的修改。返回是否落地 */
export async function adjustStyleToJournal(renderable: readonly string[]): Promise<boolean> {
  const plan = journalStylePlan(renderable)
  if (!plan || !plan.edits.length) return false
  const label = (name: string) => msg('history.journalStyle', { journal: plan.journal, name }, 'workspace')
  // 没有样式名可写的那条历史沿用按钮上的字
  const plainLabel: UiMessage = msg('stylePanel.journalAdjust', undefined, 'workspace')
  const done = () =>
    useUiStore.getState().setStatus(msg('stylePanel.journalAdjusted', { journal: plan.journal }, 'workspace'), 'done')
  if (canvasStyle()) {
    if (!plan.styleWrites.length) {
      commitCanvasWrite(plainLabel, plan)
      done()
      return true
    }
    // 画布上要写什么在轮到这一笔时再量（排队期间用户手改的值要认得出）
    const ok = await editBoundStyleAll(plan.styleWrites, label, () => journalStylePlan(renderable) ?? plan)
    if (ok) done()
    return ok
  }
  const data = fontStyleData(plan.styleWrites)
  if (!data) {
    commitCanvasWrite(plainLabel, plan)
    done()
    return true
  }
  // 新建样式要等一次存库：期间换了画布 / 文档 / 项目，绑定会落到别的画布上——先记下发起时的代次，
  // 回来对不上就不绑，说一句（与 `editBoundStyleAll` 同一判据；Codex #1851 P1）
  const origin = documentGeneration(useDocumentStore.getState())
  const rec = await useProfileStore
    .getState()
    .create('style', plan.journal, data as unknown as Record<string, unknown>)
  if (!rec) {
    const err = useProfileStore.getState().error
    useUiStore
      .getState()
      .setStatus(
        err
          ? msg('stylePanel.saveFailed', { reason: err.message }, 'workspace')
          : msg('stylePanel.saveFailedPlain', undefined, 'workspace'),
        'error',
        // 存库失败（如自定义样式满了 / 写盘失败）：给一次重试，原样再走一遍
        { action: { label: msg('stylePanel.journalRetry', undefined, 'workspace'), run: () => void adjustStyleToJournal(renderable) } },
      )
    return false
  }
  if (documentGeneration(useDocumentStore.getState()) !== origin) {
    useUiStore.getState().setStatus(msg('stylePanel.bindCancelled', undefined, 'workspace'), 'error')
    return false
  }
  bindCanvasStyle(rec.id, () => journalStylePlan(renderable) ?? plan)
  done()
  return true
}
