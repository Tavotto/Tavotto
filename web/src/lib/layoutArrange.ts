/**
 * 改图助手「目标是不是整张画布」的判定与画布级请求的载荷（ADR 0235 §一、§二）。纯函数，判据只在这一处。
 *
 * 目标优先级（自上而下，先成立先用）：
 * 1. 已经有目标图（图内编辑中 / 单选一张可编辑的图 / 画布上只有一张可编辑的图）→ 不是画布目标（`panel`，照旧）；
 * 2. 开关关着 / 内嵌画布（没有后端事务）/ 输入框附了参考图 → 不是；
 * 3. 选区里有矢量对象 → 不是（矢量助手，用户点名了它们）；
 * 4. 选中 ≥ 2 张可编辑的图 → 范围 = 所选的这几张；
 * 5. 什么都没选、画布上有 ≥ 2 张可编辑的图 → 范围 = 全部可编辑的图；
 * 6. 其余 → 不是。
 *
 * 「可编辑的图」与 `assistantUsesPlan` 同口径：不隐藏、有脚本、非位图、非来源驱动的 artifact。
 */
import { ArtifactValidationError, refuseArtifactOperation } from '@/lib/artifactValidation'
import { quickLayoutValid } from '@/lib/quickLayoutGrid'
import { isSubLabel } from '@/lib/stylePresets'
import type { CanvasObject, FigureDocument, PanelObject } from '@/types/document'
import type { LayoutArrangeBody } from '@/lib/api'

export function isEditableFigure(o: CanvasObject): o is PanelObject {
  if (o.type !== 'panel') return false
  const p = o as PanelObject
  if (p.hidden || !p.script || p.fileKind === 'raster') return false
  try {
    refuseArtifactOperation(p)
  } catch (err) {
    if (err instanceof ArtifactValidationError) return false
    throw err
  }
  return true
}

export interface CanvasTargetInput {
  objects: readonly CanvasObject[]
  selectedIds: readonly string[]
  /** 图内编辑中的面板 id */
  elementPanelId: string | null
  /** 选区里的矢量对象个数 */
  vectorSelCount: number
  /** 已经解析出了目标图（`useTargetPanel` 非空） */
  panelResolved: boolean
  embedded: boolean
  /** 改图助手的方案开关（`changePlanEnabled`） */
  enabled: boolean
  /** 输入框里已附了参考图 */
  hasRef: boolean
}

export interface CanvasTarget {
  scope: PanelObject[]
  /** 范围是用户选的（true），还是没选时取的全部可编辑图（false） */
  selected: boolean
}

export function canvasTargetOf(i: CanvasTargetInput): CanvasTarget | null {
  if (i.panelResolved || i.elementPanelId != null) return null
  if (!i.enabled || i.embedded || i.hasRef || i.vectorSelCount > 0) return null
  const editable = i.objects.filter(isEditableFigure)
  if (i.selectedIds.length > 0) {
    const ids = new Set(i.selectedIds)
    const scope = editable.filter((p) => ids.has(p.id))
    return scope.length >= 2 ? { scope, selected: true } : null
  }
  return editable.length >= 2 ? { scope: editable, selected: false } : null
}

/** 子图在这个端点里的投影：只有外框与变换、实测要的输入——**不带显示名、不带任何文字 / 矢量对象**（隐私句只列了位置、大小与项目相对文件名） */
const PANEL_KEYS = ['id', 'type', 'x', 'y', 'w', 'h', 'rotation', 'flipH', 'flipV', 'crop', 'hidden', 'fileId', 'fileKind', 'overrides'] as const
const FLAGS = ['figureSnapshot', 'figureOrigin', 'source'] as const

export function arrangePanelOf(o: CanvasObject): Record<string, unknown> | null {
  if (o.type !== 'panel') return null
  const src = o as unknown as Record<string, unknown>
  const out: Record<string, unknown> = {}
  for (const k of PANEL_KEYS) if (src[k] !== undefined) out[k] = structuredClone(src[k])
  for (const k of FLAGS) if (src[k] != null) out[k] = true
  return out
}

/** 画布载荷：全部不隐藏的子图（范围外的也给，让模型知道版面全貌）+ 「(a)」形的序号标签；没有任何别的对象 */
export function arrangeCanvasOf(doc: Pick<FigureDocument, 'page' | 'objects'>, canvasId: string): LayoutArrangeBody['canvas'] {
  const objects = doc.objects.flatMap((o) => {
    // 各图已有的序号标签（「(a)」形的文字）：只给位置与标签文字，别的画布文字一个字都不给
    if (o.type === 'text') return isSubLabel(o) && !o.hidden ? [{ id: o.id, type: 'text', x: o.x, y: o.y, w: o.w, h: o.h, text: o.text.trim() }] : []
    if (o.type !== 'panel' || o.hidden) return []
    const p = arrangePanelOf(o)
    return p ? [p] : []
  })
  return { id: canvasId, page: structuredClone(doc.page), objects }
}

/** 一键排版的网格记忆仍有效时的 `grid`（只给行列与每张图的格子），否则 undefined */
export function arrangeGridOf(doc: Pick<FigureDocument, 'quickLayout' | 'objects'>): LayoutArrangeBody['grid'] | undefined {
  const memo = doc.quickLayout
  if (!quickLayoutValid(memo, doc.objects)) return undefined
  return { rows: memo.rows, cols: memo.cols, cells: structuredClone(memo.cells) }
}
