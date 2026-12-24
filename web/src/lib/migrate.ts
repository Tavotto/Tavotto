import { newId } from '@/lib/id'
import type {
  CanvasObject,
  FigureDocument,
  PanelObject,
  ProjectDocument,
  TextObject,
} from '@/types/document'
import { isRasterKind, sanitizeRasterKinds } from '@/lib/rasterKind'
import { SCHEMA_CURRENT, SCHEMA_PROJECT, emptyDocument, futureSchemaOf, migrateToProject, unknownDocKeys } from '@/types/document'

type Unknown = Record<string, unknown>

const num = (v: unknown, fallback: number): number =>
  typeof v === 'number' && Number.isFinite(v) ? v : fallback

const str = (v: unknown, fallback: string): string => (typeof v === 'string' ? v : fallback)

/** v1 布局对象 → schema 2 对象；无法识别的条目返回 null 并被丢弃。 */
function migrateObject(raw: Unknown): CanvasObject | null {
  const type = raw.type
  const base = {
    id: raw.uid != null ? `o_${raw.uid}` : newId(),
    x: num(raw.x, 0),
    y: num(raw.y, 0),
    w: num(raw.w, 20),
    h: num(raw.h, 20),
  }

  if (type === 'panel') {
    const panel: PanelObject = {
      ...base,
      type: 'panel',
      fileId: str(raw.id, ''),
      fileKind: raw.kind === 'raster' ? 'raster' : 'pdf',
      nativeW: num(raw.nativeW, base.w),
      nativeH: num(raw.nativeH, base.h),
      pxW: num(raw.pxW, 0) || undefined,
      pxH: num(raw.pxH, 0) || undefined,
      ...(isRasterKind(raw.rasterKind) ? { rasterKind: raw.rasterKind } : {}),
      script: typeof raw.script === 'string' ? raw.script : null,
      overrides: Array.isArray(raw.overrides) ? (raw.overrides as PanelObject['overrides']) : [],
      name: typeof raw.name === 'string' ? raw.name : undefined,
    }
    return panel.fileId ? panel : null
  }

  if (type === 'text') {
    const text: TextObject = {
      ...base,
      type: 'text',
      text: str(raw.text, ''),
      sizePt: num(raw.size ?? raw.sizePt, 10),
      bold: raw.bold === true,
      italic: raw.italic === true || undefined,
      color: str(raw.color, '#000000'),
      align: (['left', 'center', 'right'] as const).includes(raw.align as 'left')
        ? (raw.align as TextObject['align'])
        : 'left',
    }
    return text
  }

  return null
}

/**
 * 这份载荷是不是来自更新的 Tavotto：`schema` 比本构建新，或 `requires` 本构建满足不了时返回它的 schema 号，
 * 否则 null。与恢复列表 / 自动保存的判据同一条（`types/document.futureSchemaOf`）。
 */
export const tooNewSchema = futureSchemaOf

/**
 * 把 /api/layouts 返回的任意载荷规范化成当前文档模型。
 * schema:3 / schema:4 项目文档直接透传（switchDocument 会校验），
 * schema:2 原样透传（补齐缺失字段），v1 结构走字段映射。
 */
export function normalizeLayout(
  payload: unknown,
  name: string,
): FigureDocument | ProjectDocument {
  const schema = payload && typeof payload === 'object' ? (payload as { schema?: unknown }).schema : undefined
  // 必需功能满足不了与 schema 过新同一出口：先于下面把 3 / 4 直接交给 migrateToProject（那里只会回 null → 当成坏文件）
  if (tooNewSchema(payload) !== null) throw new Error('schema_too_new')
  if (schema === SCHEMA_PROJECT || schema === SCHEMA_CURRENT) {
    const pd = migrateToProject(payload)
    if (pd) return pd
    throw new Error('invalid_document')
  }
  if (typeof schema === 'number' && schema > 3) throw new Error('schema_too_new')
  const doc = emptyDocument()
  doc.name = name
  if (!payload || typeof payload !== 'object') return doc

  const raw = payload as Unknown
  const page = raw.page as Unknown | undefined
  doc.page = {
    w: num(page?.w, doc.page.w),
    h: num(page?.h, doc.page.h),
  }

  if (raw.schema === 2 && Array.isArray(raw.objects)) {
    doc.objects = sanitizeRasterKinds(
      (raw.objects as CanvasObject[]).filter((o) => o && typeof o === 'object' && typeof o.type === 'string'),
    )
    doc.guides = Array.isArray(raw.guides) ? (raw.guides as FigureDocument['guides']) : []
    doc.name = typeof raw.name === 'string' && raw.name ? raw.name : name
    // 样式绑定（ADR 0081）是 schema 2 形状里的可选字段：原样带过来，否则打开一份绑定的版面
    // 再存一次，绑定就静默没了（Codex #547 P1）。形状不对的不收
    const style = raw.style as Unknown | undefined
    if (style && typeof style.id === 'string' && style.snapshot && typeof style.snapshot === 'object') {
      doc.style = {
        id: style.id,
        snapshot: style.snapshot as Record<string, unknown>,
        ...(style.detached === true ? { detached: true as const } : {}),
        // 样式写的 override 登记（§十三）：丢了它，重开后样式写的全被当成用户手改，脚本重跑不再让位
        ...(style.owned && typeof style.owned === 'object' && !Array.isArray(style.owned)
          ? { owned: style.owned as NonNullable<FigureDocument['style']>['owned'] }
          : {}),
      }
    }
    // 插件配色的登记：丢了它，桌面换配色时那几格会被当成手改
    if (Array.isArray(raw.paletteOwned)) doc.paletteOwned = raw.paletteOwned as FigureDocument['paletteOwned']
    if (raw.pageView === true) doc.pageView = true
    // 不认识的键原样带过来（先铺未知键、已知字段压在后面）
    return { ...unknownDocKeys(raw), ...doc }
  }

  const objs = Array.isArray(raw.objs) ? raw.objs : []
  doc.objects = objs
    .map((o) => migrateObject(o as Unknown))
    .filter((o): o is CanvasObject => o !== null)
  return doc
}
