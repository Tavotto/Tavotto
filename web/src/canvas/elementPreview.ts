/**
 * 图内元素预览的**接线层**：把「画布上挂的是哪一版 SVG」「提交后该等哪一版」
 * 这两件只有 store 才知道的事，收敛成三个动作，画布交互与属性页共用同一份。
 *
 * 分工再强调一遍（数据流见 store/svgPreviewStore.ts 顶部）：
 *   begin  → 只记账，不改任何东西
 *   预览   → 只改 SVG DOM（rAF 合并），**不 commit、不进历史、不发后端**
 *   commit → 调用方已经把正式 override 写进 documentStore（一条历史），
 *            这里只负责登记「等哪一版权威渲染」并让预览继续挂着
 */
import {
  beginPreview,
  cancelPreview,
  findPanelSvg,
  plainScaleBase,
  type PreviewScale,
  commitPreview,
  getHistoryMode,
  patchId,
  previewSession,
  type HistoryMode,
} from '@/store/svgPreviewStore'
import { activeRenderKey, panelRender, previewRenderForProject, renderKeyOf, useRenderStore } from '@/store/renderStore'
import { isAdoptedPanel } from '@/lib/artifactValidation'
import { svgPreviewTargets } from '@/lib/svgPreviewTargets'
import { currentProjectId } from '@/lib/session'
import { displayedExactManifest, useMountedSvgStore } from '@/store/mountedSvgStore'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import type { PanelObject } from '@/types/document'

/** 开一个预览会话。渲染键取「画布上此刻挂的那一版」——预览贴在哪份 DOM 上，
 *  账本就必须认哪个键，否则还原会写到一批野引用上。 */
/**
 * 手势开始那一刻面板上已有的 override（按会话记）。提交时只把**这次手势写出来的**
 * patch 交给预览会话：`settleUnbackedCommit` 拿它判「预览的依据还在不在文档里」，
 * 混进手势之前就有的无关 override 的话，等图期间改掉 / 删掉那条无关的，就会把
 * 仍有依据的拖动预览撤掉、元素先弹回原位（#591 评审）。
 */
let baseline: { session: number; ids: Set<string> } | null = null

export function beginElementPreview(panel: PanelObject, historyMode?: HistoryMode): void {
  const rs = useRenderStore.getState()
  const render = panelRender(rs, panel)
  const ids = new Set<string>()
  const explicitFills = new Set<string>()
  for (const patch of panel.overrides) {
    ids.add(patchId(patch))
    if (patch.prop === 'facecolor') explicitFills.add(patch.gid)
  }
  const session = beginPreview({
    panelId: panel.id,
    renderKey: activeRenderKey(rs, panel),
    rev: render?.rev ?? 0,
    historyMode: historyMode ?? getHistoryMode(),
    sizeMm: render?.manifest?.size_mm,
    explicitFills,
  })
  baseline = { session, ids }
}

/**
 * 收尾：正式 override 已经写进文档了，从**文档里现取**面板算出等待键。
 * 不接受调用方传进来的 patch 列表——闭包里那份 panel 可能是上一帧的，
 * 而等待键必须与 renderKeyOf 逐字节一致，否则权威渲染回来时认不出来，
 * 预览就永远挂着不走。
 */
export function commitElementPreview(panelId: string): void {
  const panel = useDocumentStore.getState().doc.objects.find((o) => o.id === panelId)
  if (panel?.type !== 'panel') {
    cancelPreview()
    return
  }
  const all = panel.overrides.map((o) => ({ gid: o.gid, prop: o.prop, value: o.value }))
  // 只留这次手势新写 / 改写的；认不出基线（会话已换）时退回全部——宁可多还原，不漏还原
  const own = previewSession()?.id
  const mine =
    baseline && own != null && baseline.session === own
      ? all.filter((p) => !baseline!.ids.has(patchId(p)))
      : all
  baseline = null
  commitPreview(mine, renderKeyOf(panel))
}

/**
 * 只允许绕已显示的单行标题基线锚点缩放。后端证明布局不变，前端核对挂载的
 * 变体、字号和字形结构。连续改字号时可以沿用原稿，其他待决编辑一律不猜。
 * 这里的结果仅贴 DOM，命中、保存和导出继续等权威渲染。
 */
export function fixedTitleScale(panelId: string, gid: string, value: unknown): PreviewScale | null {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return null
  const panel = useDocumentStore.getState().doc.objects.find(o => o.id === panelId)
  if (panel?.type !== 'panel' || panel.chart || panel.figureOrigin || isAdoptedPanel(panel)) return null
  // 保存可以给编辑中的图补快照。只有当前图内编辑、下方已核对的精确 SVG 能预览，归档图不能。
  if (panel.figureSnapshot && useUiStore.getState().elementPanelId !== panelId) return null
  const rs = useRenderStore.getState()
  const key = activeRenderKey(rs, panel)
  const render = previewRenderForProject(rs.byKey[key], currentProjectId())
  if (!render?.svg || render.preview?.mode !== 'vector' || render.stale
    || render.svg !== useMountedSvgStore.getState().byPanel[panelId]) return null
  const proof = render.preview.fixed_title
  if (!proof || proof.gid !== gid || !Number.isFinite(proof.max_pt) || value > proof.max_pt
    || !Number.isFinite(proof.size_pt) || proof.size_pt <= 0) return null
  let base = panel
  if (renderKeyOf(panel) !== key) {
    const size = (o: PanelObject['overrides'][number]) => o.gid === gid && o.prop === 'fontsize'
    if (panel.overrides.filter(size).length !== 1) return null
    base = { ...panel, overrides: panel.overrides.filter(o => !size(o)) }
    if (renderKeyOf(base) !== key) {
      base = { ...panel, overrides: panel.overrides.map(o => size(o) ? { ...o, value: proof.size_pt } : o) }
      if (renderKeyOf(base) !== key) return null
    }
  }
  const el = displayedExactManifest(base)?.elements.find(e => e.gid === gid)
  if (el?.role !== 'title' || !Array.isArray(el.anchor) || el.anchor.length !== 2 || !el.anchor.every(Number.isFinite)
    || el.editable.find(f => f.prop === 'fontsize')?.value !== proof.size_pt) return null
  const svg = findPanelSvg(panelId)
  const targets = svgPreviewTargets(svg, gid, 'transform')
  const node = targets?.nodes[0]
  const glyphs = node?.firstElementChild
  if (!svg || !node || targets?.mapped || node.localName !== 'g' || node.childElementCount !== 1
    || !plainScaleBase(panelId, gid, node) || glyphs?.localName !== 'g' || !glyphs.querySelector('use')
    || glyphs.querySelector('text, image')) return null
  for (let parent: Element | null = node.parentElement; parent && parent !== svg; parent = parent.parentElement) {
    if (parent.hasAttribute('transform')) return null
  }
  const scale = /^translate\([-.\d]+[ ,]+[-.\d]+\)\s*scale\(([\d.]+)[ ,]+(-[\d.]+)\)$/.exec(glyphs.getAttribute('transform') ?? '')
  // 例如 10.2 / 100 与 SVG 字面量 0.102 在二进制末位可能不同。
  if (!scale || Number(scale[1]) !== -Number(scale[2])
    || Math.abs(Number(scale[1]) * 100 - proof.size_pt) > Number.EPSILON * proof.size_pt) return null
  const [ox, oy] = el.anchor
  const s = value / proof.size_pt
  if (proof.pdf_dx_pt === undefined) return { s, ox, oy }
  // PDF 按目标字号量字宽。不能拿邻近字号的值插值，也不能把缺测当作位移为零。
  const hundredths = Math.round(value * 100)
  const dxPt = proof.pdf_dx_pt?.[hundredths]
  if (value !== hundredths / 100 || typeof dxPt !== 'number' || !Number.isFinite(dxPt)) return null
  return { s, ox, oy, dxPt }
}

export { cancelPreview as cancelElementPreview }
