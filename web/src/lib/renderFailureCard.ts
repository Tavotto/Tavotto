/**
 * 图渲染失败卡（右下角，`components/RenderFailureCard`）的判据：**只读渲染态与文档，不自己记账**。
 *
 * 失败卡不是一条会被「撤掉」的通知，而是此刻渲染态的一份投影：画布上还有面板指着一个落成 `error` 的变体，
 * 它就在；渲染成功、图被删、切项目（渲染态与文档一起换掉），它自己没了——没有「谁挂的、谁来撤」的账。
 * 唯一的本地状态是「用户关掉的是哪一次失败」（`store/renderFailureCardStore`，按失败发生序号 `failSeq` 记）。
 *
 * 分组（同一原因只出一张卡）：
 *  - 缺包（`missing_dependency`）按缺的那个包名合并——两张图都缺 openpyxl 就是一张卡、写明影响几张图；
 *  - 其余按「错误码 + 原因句」合并，同一句原因的多张图一张卡。
 *
 * 不出卡的失败：来源采用失败（`artifact_source_unavailable`，有自己那句「原因 + 出路」）、
 * 背景可见性需要确认（`artifact.backgroundVisibilityRequired`，是一次选择不是错误）。
 */
import type { PanelRender } from '@/store/renderStore'
import type { UiMessage } from '@/i18n'
import type { CanvasObject, PanelObject } from '@/types/document'

export interface FailurePanel {
  panel: PanelObject
  canvasId: string
  render: PanelRender
}

export interface FailureGroup {
  /** 合并键：`dep:<包名>` 或 `err:<码>:<原因句>` */
  key: string
  /** 这一组里最新一次失败的发生序号（关掉记的就是它） */
  seq: number
  /** 受影响的图（文件 id 去重后的张数） */
  count: number
  /** 展示用的头一张图（最新失败的那张） */
  lead: FailurePanel
  panels: FailurePanel[]
  code: string
  module: string
  error: UiMessage | null
}

const NOT_A_FAILURE_CODES: ReadonlySet<string> = new Set(['artifact_source_unavailable'])
const NOT_A_FAILURE_KEYS: ReadonlySet<string> = new Set(['artifact.backgroundVisibilityRequired'])

/** 这一条渲染态要不要出失败卡 */
export function isCardFailure(r: PanelRender | undefined): r is PanelRender {
  if (!r || r.status !== 'error') return false
  if (NOT_A_FAILURE_CODES.has(r.code)) return false
  if (r.error && NOT_A_FAILURE_KEYS.has(r.error.key)) return false
  return true
}

export function groupKeyOf(r: PanelRender): string {
  if (r.code === 'missing_dependency' && r.module) return `dep:${r.module}`
  return `err:${r.code}:${r.error ? JSON.stringify([r.error.key, r.error.ns ?? '', r.error.values ?? {}]) : ''}`
}

/**
 * 画布上现存的面板（所有画布）里落在失败态的那些，按原因合并，最新的在前。
 * `renderOf` 由调用方给（取 `byKey[renderKeyOf(panel)]`，本文件不碰 store，纯函数好测）。
 */
export function collectFailureGroups(
  canvases: ReadonlyArray<{ id: string; objects: readonly CanvasObject[] }>,
  renderOf: (panel: PanelObject) => PanelRender | undefined,
): FailureGroup[] {
  const groups = new Map<string, FailureGroup>()
  for (const canvas of canvases) {
    for (const o of canvas.objects) {
      if (o.type !== 'panel') continue
      const render = renderOf(o)
      if (!isCardFailure(render)) continue
      const key = groupKeyOf(render)
      const item: FailurePanel = { panel: o, canvasId: canvas.id, render }
      const seq = render.failSeq ?? 0
      const g = groups.get(key)
      if (!g) {
        groups.set(key, {
          key,
          seq,
          count: 1,
          lead: item,
          panels: [item],
          code: render.code,
          module: render.module,
          error: render.error,
        })
        continue
      }
      g.panels.push(item)
      if (!g.panels.slice(0, -1).some((p) => p.panel.fileId === o.fileId)) g.count += 1
      if (seq > g.seq) {
        g.seq = seq
        g.lead = item
        g.error = render.error
      }
    }
  }
  return [...groups.values()].sort((a, b) => b.seq - a.seq)
}

/** 面板的显示名：与问题面板同一取法（面板名，没有就文件 id），去目录与扩展名 */
export function failureName(p: PanelObject): string {
  const raw = p.name ?? p.fileId
  return raw.split('/').pop()?.replace(/\.[^.]+$/, '') || raw
}
