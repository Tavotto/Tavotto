import type { PanelInfo } from './api'
import { exactPanelRender, matchesRequestIdentity, panelRender, renderKeyOf, type PanelRender } from '@/store/renderStore'
import { formatMessage, msg, type UiMessage } from '@/i18n'
import { PROOF_KIND } from './brand'
import {
  FALLBACK_MIN_FONT_SIZE_PT,
  FONT_FLOOR_TOL_PT,
  derivePageColumns,
  isSerifFontName,
  profileStamp,
  severityOf,
  type Advisory,
  type PublicationProfile,
  type Severity,
  MAX_HEIGHT_KEYS,
} from './profile'
import { SMALL_FORMAT_WIDTH_MM } from './checkCatalog'
import { effectiveCanvasFamily } from './typography'
import { textDiagnostics } from './glyphPlan'
import { mathBoxOf } from './mathtext'
import { isSourceFont } from './sourceFont'
import { sourceFontState } from './sourceFontCache'
import { parseRuns } from './richText'
import { isRasterKind } from './rasterKind'
import { embedsDiskBitmap, type ExportRoute, type ExportRouteScope } from './exportRoute'
import {
  CERTAIN_RANK,
  CHECK_LEGEND_OVER_DATA,
  CHECK_TEXT_OVER_AXES,
  CHECK_TEXT_OVERLAP,
  detectInterference,
  pyFixed,
} from './interference'
import type { CanvasObject, FigureDocument, FramePad, PanelObject, TextObject } from '@/types/document'
import { originalExportBox, panelFullSize, panelRotation, readPath, shapeStrokeOn } from '@/types/document'
import { panelFullRect } from './elementGeom'
import { strokeOpacityOf } from './shapeGeometry'
import { effectiveStrokeGradient } from './gradient'
import type { Manifest, ManifestElement } from './api'
import { hasFigureSnapshotPreview } from './figureSnapshotPreview'
import { needsFigureArchiveSource, figureSnapshotSourceKey, type PanelSourceEvidence } from './panelSourceEvidence'

/**
 * 出版规范预检 —— **规则全部来自 profile，一条都不在这里硬编码**。
 *
 * 这是同一套规则的第二个求值器：权威规范文件是
 * `src/tavotto/profiles/publication.json`（经 `@profiles` 别名 import），
 * Python 侧的求值器是 `src/tavotto/engine/preflight.py`（MCP server 走那条）。
 * 浏览器里跑不了 Python，所以求值器必须有两份；两份的判据靠
 * `tests/golden/preflight_vectors.json` 对齐——**pytest 与 vitest 各跑一遍
 * 同一份向量**，改任一侧必须让两边同时绿。
 *
 * 字号一律按**最终物理尺寸**判：manifest 里的 fontsize 是脚本坐标系里的 pt，
 * 面板缩到 60% 摆上版面时，读者量到的是 fontsize × scale。只看原始 fontsize
 * 会让「缩一缩就放行」变成常态，而那正是投稿被拒的头号原因。
 */

/**
 * 一次**具体命中**：某个对象 / 图内元素上的这一条规则，带它自己那份量化细节。
 *
 * 聚合项（`PreflightIssue`）回答「这份文档有没有过」，命中回答「是谁没过」。
 * 问题面板要的是后者：一行一个真实对象、一句它自己的当前值，点一下就能落到
 * 那个字段上。聚合项做不到——它的 `detail` 属于**最糟的那一次**，拿它去描述
 * 另外两个元素等于说了三遍同一个数字，其中两遍是假的。
 *
 * **不进跨语言合同。** `tests/golden/preflight_vectors.json` 比的是聚合投影
 * （id / severity / message / object_ids / gids / detail），Python 侧那份求值器
 * 服务的是 MCP 的聚合清单，不需要这一层。看护用例盯着两者的一致性：命中的
 * objectId / gid 并起来必须与聚合项逐字相等。
 */
export interface PreflightOccurrence {
  objectId: string | null
  /** 图内元素 gid；面板级 / 页面级命中为 null */
  gid: string | null
  /** 命中的那个属性（`fontsize` / `linewidth` / `sizePt`…）；说不出来时为 null */
  prop: string | null
  /** 这一次命中自己的文案（聚合项只保留最糟那次的） */
  message: UiMessage
  /** 这一次命中自己的量化细节 */
  detail: Record<string, unknown>
  /**
   * 这一次命中的**量化排名**（越大越糟），与聚合项挑「最糟那次」用的是同一把
   * 尺子；没法比大小的规则（family / cmap / 文本…）不带。
   *
   * 存在的理由只有一个：聚合项按对象裁一刀之后（`rawIssuesForObject`）得**重新
   * 挑一次**最糟的那条命中，而挑的规则必须与 `Sink` 完全一样。不带着排名的话，
   * 裁完只能沿用整画布最糟那次的文案与 detail——那正是「报告把别的面板的
   * 测量值记到这张图头上」的成因。
   */
  worse?: number
}

export interface PreflightIssue {
  id: string
  severity: Severity
  /**
   * 问题描述的**描述符**，不是翻好的字符串：预检结果会在导出对话框里一直挂着，
   * 中途切语言得跟着换。`id` 才是机器可读的稳定身份——golden vectors 与 proof
   * report 认的都是它，措辞怎么写不影响判据（见 preflight.golden.test.ts）。
   */
  message: UiMessage
  objectIds: string[]
  /** 命中的图内元素 gid（面板级问题为空）——配合元素树一键定位 */
  gids: string[]
  /** 量化细节（等效字号、dpi、比例…）；写进 proof report */
  detail: Record<string, unknown>
  /** 逐条命中（问题面板用）。聚合投影不含它——见 `PreflightOccurrence` */
  occurrences: PreflightOccurrence[]
}

/** 显示用文本（组件里请配合 useTranslation 订阅语言变化）。 */
export const issueText = (issue: PreflightIssue): string => formatMessage(issue.message)

/** 本文件的文案都在 `errors:preflight.*` 下 */
const pf = (key: string, values?: Record<string, unknown>): UiMessage =>
  msg(`preflight.${key}`, values, 'errors')

/** 页面/几何比较的容差（mm）。与 Python 的 EPS_MM 同值。 */
const EPS_MM = 0.05

/**
 * 「元素超出图幅」的容差（**图自身的 mm**，不乘面板缩放；与
 * `engine/preflight.py::FIGURE_CLIP_EPS_MM` 同名同值，理由写在那边：布局框不是
 * 墨迹，0.56 mm 的探出已经是肉眼可见的裁切，容差只吸收框自己的抖动）。
 */
export const FIGURE_CLIP_EPS_MM = 0.3

/** 超出图幅不查的角色（`figure` 按定义满幅；`ticks` 组由单条 `ticklabel` 代言） */
const CLIP_SKIP_ROLES = new Set(['figure', 'ticks'])

const CJK_RE =
  /[⺀-⻿぀-ヿ㐀-䶿一-鿿豈-﫿＀-￯]/

/** 带 fontsize 的角色 → text_weight_policy 的键（与 Python 的 _TEXT_ROLES 同源） */
const TEXT_ROLES = new Set([
  'text',
  'title',
  'axis_label',
  'legend_text',
  'ticklabel',
  'ticks',
  'legend',
  'colorbar',
])

const FIT_WORDS = /fit|拟合|regression|回归|trend|linear/i

export const hasCjk = (text: unknown): boolean =>
  typeof text === 'string' && CJK_RE.test(text)

const num = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null

const r2 = (v: number | null): number | null => (v == null ? null : Math.round(v * 100) / 100)

/** 数字的紧凑写法（%g 语义）：Python 的 f"{v:g}" 与它同形 */
const g = (v: number): string => String(Math.round(v * 1e6) / 1e6)

function field(el: ManifestElement, prop: string): unknown {
  for (const f of el.editable ?? []) if (f.prop === prop) return f.value
  return undefined
}

/** 元素 `data_fingerprint` 里唯一的那一份数据（曲线 `xy` / 散点 `offsets`）；状态不是 ok、缺席、多份都回 null（与 engine/preflight.py `_fp_part` 同一条判据） */
function fpPart(el: ManifestElement): { sha256?: string; finite?: number } | null {
  const fp = el.data_fingerprint
  if (!fp || typeof fp !== 'object' || fp.status !== 'ok') return null
  const parts = fp.parts
  if (!parts || typeof parts !== 'object') return null
  const all = Object.values(parts)
  return all.length === 1 && all[0] && typeof all[0] === 'object' ? all[0] : null
}

/** 这个散点系列是不是这条曲线的 marker（与 engine/preflight.py `_scatter_marks_line` 同一条判据，注释见那边） */
function scatterMarksLine(line: ManifestElement, scatter: ManifestElement): boolean {
  if (field(scatter, 'visible') === false) return false
  const alpha = num(field(scatter, 'alpha'))
  if (alpha != null && alpha <= 0) return false
  const lineColor = field(line, 'color')
  const dotColor = field(scatter, 'facecolor')
  if (typeof lineColor !== 'string' || typeof dotColor !== 'string' || !lineColor) return false
  if (lineColor.trim().toLowerCase() !== dotColor.trim().toLowerCase()) return false
  const a = fpPart(line)
  const b = fpPart(scatter)
  if (!a || !b) return false
  if (a.sha256 && a.sha256 === b.sha256) return true
  return Number.isInteger(a.finite) && (a.finite as number) > 0 && a.finite === b.finite
}

/** 元素 gid → 它所属的 axes 前缀（figure 级元素回空串） */
const axesOf = (gid: string): string => (gid.startsWith('axes_') ? gid.split('.')[0] : '')

/* ------------------------ 规范化输入（两侧同源） --------------------------- */

export interface PreflightPanelSpec {
  id: string
  name: string
  kind: 'pdf' | 'raster'
  /** 页面落位 [x, y, w, h]（mm） */
  rect_mm: [number, number, number, number]
  /** 最终尺寸 / 原生尺寸；字号与线宽都乘它 */
  scale: number
  manifest: Manifest | null
  px_w: number | null
  /**
   * 位图的图类（ADR 0227）：`basis: 'user'` = 用户在面板上确认的，`'auto'` = 后端自动识别（只是「看起来」）。
   * 缺席 = 不知道，按没有图类判。同源对：`engine/preflight.py` 的 `_panel_raster_kind`
   */
  raster_kind?: { status: 'line_art' | 'photo' | 'combination'; basis: 'user' | 'auto' }
  missing: boolean
  stale: boolean
  render_error: string | null
  unapplied_overrides: number
  /**
   * `manifest` 不是这张面板自己那份渲染，而是显示回退借来的（同文件另一变体 / 另一个面板，ADR 0017）。
   * 与 `unapplied_overrides` 互补：面板没有 override 时后者恒为 0，拦不住借来的。缺席 = false（旧输入兼容）。
   * 目前只有关系发现（`checkFigureRelations`）读它；同源对：`engine/preflight.py` 的 `_check_figure_relations`。
   */
  manifest_borrowed?: boolean
  /**
   * 整张图（未裁剪）在页面上的矩形 [x, y, w, h]（mm）：manifest 的分数坐标摊在它上面。只有裁剪过的面板才写（缺席 = 与 `rect_mm` 相同）。
   * 同源对：`engine/preflight.py` 的 `_panel_text_boxes`。
   */
  figure_rect_mm?: [number, number, number, number]
  /** 面板旋转 / 翻转过：分数坐标落不到页面上，「画布文字压住图内文字」判不了。缺席 = false */
  transformed?: boolean
  hidden: boolean
}

export interface PreflightTextSpec {
  id: string
  text: string
  size_pt: number
  bold: boolean
  /** **生效**的字体族（没设过 = 默认族），不是空串——没量过与量到默认是两个答案 */
  font_family: string
  /** **生效**的科学文本解释档（没设过 = auto）。缺字形判据要量渲染表示，不是原文 */
  interpretation?: 'auto' | 'scientific'
  /** 文字写法（缺席 = 旧标记）。缺字形判据按它拆标记（ADR 0152） */
  text_format?: 'latex'
  /**
   * 这段文字里**已知排不出来**的公式（ADR 0152 §七）。求值器是纯函数、不起排版进程，
   * 事实由调用方带进来：前端读 `lib/mathtext` 缓存里 `ok: false` 的，排版还没回来的不算。
   * 缺席 = 没有已知失败。
   */
  math_errors?: { src: string; why: string }[]
  /**
   * 原图字体（ADR 0164）此刻在这台机器上用不了：名字保留、导出按 `font_family` 的批准族画。
   * 本机状态由调用方带进来（前端读 `lib/sourceFontCache`，`ok` / 还没问到的不算）。缺席 = 能用 / 没有。
   */
  source_font_missing?: { family: string; reason: string }
  /** 文字由原图字体（本机用户脸）排：批准字体的覆盖表不适用，字形缺失以导出的 `glyph_missing` 为准 */
  source_font_in_use?: boolean
  rect_mm: [number, number, number, number]
  hidden: boolean
}

export interface PreflightSpec {
  page: {
    w_mm: number
    h_mm: number
    margin_mm: number
    /** 导出的就是这一张图（单图画布 / 原图导出）时：它的 id 与导出尺寸。最大图高按它判、挂在它身上；缺席 = 按页面判 */
    figure?: { id: string; w_mm: number; h_mm: number }
  }
  panels: PreflightPanelSpec[]
  texts: PreflightTextSpec[]
  objects: {
    id: string
    type: string
    rect_mm: [number, number, number, number]
    hidden: boolean
    /** 只有画得出描边的箭头 / 形状 / 路径才带（缺席 = 没有描边，ADR 0208）；页面上的绝对 pt */
    stroke_pt?: number
  }[]
}

/* ------------------------------- 收集器 ------------------------------------ */

/**
 * 一条检查项一个条目，命中的对象累积进 objectIds/gids。
 *
 * **文案与 detail 必须来自同一次命中。** 旧实现保留第一条命中的文案，却让
 * detail 被最后一条无条件覆盖：8.1pt 与 8.4pt 两个字号先后命中
 * `font-too-small`，文案说 8.1，`effective_pt` 却是 8.4——导出对话框据此把
 * 8.4 显示成「最小字号」，写进 proof 的那份留档自相矛盾。
 *
 * 规则（`engine/preflight.py` 的 `_Sink` 逐条同源）：
 * * 命中带 `worse`（越大越糟的量化排名）时，**最糟的那次**同时决定文案与
 *   detail，其余的只贡献 objectIds/gids；
 * * 不带 `worse` 的（family / cmap / 文本这类没法比大小的），**第一次命中
 *   说了算**——与保留第一条文案的做法一致，至少永远自洽。
 */
class Sink {
  private items = new Map<string, PreflightIssue>()
  private worst = new Map<string, number>()
  private order: string[] = []
  private profile: PublicationProfile
  /** 每条规则下按「对象 + 元素」去重的命中排名（与聚合项同一把尺子） */
  private hitWorst = new Map<string, number>()
  /**
   * 同一把键 → 它在 `occurrences` 里的下标。命中多的规则（干涉检测：几百段互相压着的刻度文字）
   * 逐条 `findIndex` 会让一次检查变成命中数的平方；键与去重判据是同一个，所以只是换了查法。
   */
  private hitIndex = new Map<string, number>()

  constructor(profile: PublicationProfile) {
    this.profile = profile
  }

  add(
    id: string,
    message: UiMessage,
    opts: {
      objectIds?: string[]
      gids?: string[]
      detail?: Record<string, unknown>
      worse?: number
      /** 命中的属性名（`fontsize` / `linewidth`…）——问题面板据此定位字段 */
      prop?: string
      /** 这一条比规范登记的等级低（后端 `_Sink.add` 的 `severity`） */
      severity?: Severity
    } = {},
  ): void {
    let item = this.items.get(id)
    let fresh = false
    if (!item) {
      item = {
        id,
        severity: opts.severity ?? severityOf(this.profile, id),
        message,
        objectIds: [],
        gids: [],
        detail: {},
        occurrences: [],
      }
      this.items.set(id, item)
      this.order.push(id)
      fresh = true
    }
    for (const oid of opts.objectIds ?? []) if (!item.objectIds.includes(oid)) item.objectIds.push(oid)
    for (const gid of opts.gids ?? []) if (!item.gids.includes(gid)) item.gids.push(gid)

    this.record(item, message, opts)

    const prev = this.worst.get(id)
    const ranked = opts.worse != null
    const wins = fresh || (ranked && (prev == null || opts.worse! > prev))
    if (ranked && (prev == null || opts.worse! > prev)) this.worst.set(id, opts.worse!)
    if (!wins) return
    item.message = message
    if (opts.detail) item.detail = { ...item.detail, ...opts.detail }
  }

  /**
   * 逐条命中入账。**同一个「规则 + 对象 + 元素」只留一条**——去重的尺子与
   * 聚合项完全一样（带 `worse` 的取最糟那次，不带的第一次说了算），否则同一
   * 个元素的三个字号字段会在面板上排成三行说同一件事。
   *
   * 一次调用可能带来多个命中：`out-of-page` 一次交上来一串对象 id，
   * 字号那类一次一个 gid。展开规则固定——有 gid 就按 gid 展开，
   * 否则按对象 id 展开，两者都没有就是页面级的一条。
   */
  private record(
    item: PreflightIssue,
    message: UiMessage,
    opts: { objectIds?: string[]; gids?: string[]; detail?: Record<string, unknown>; worse?: number; prop?: string },
  ): void {
    const detail = opts.detail ?? {}
    const prop = opts.prop ?? null
    const objectId = opts.objectIds?.[0] ?? null
    const pairs: [string | null, string | null][] = (opts.gids ?? []).length
      ? opts.gids!.map((gid) => [objectId, gid])
      : (opts.objectIds ?? []).length
        ? opts.objectIds!.map((oid) => [oid, null])
        : [[null, null]]
    for (const [oid, gid] of pairs) {
      const key = `${item.id}\u0000${oid ?? ''}\u0000${gid ?? ''}\u0000${prop ?? ''}`
      // 命中对象**只在这里造一次**：新增与顶掉旧条目是同一件事的两条路径，
      // 各写一份的话下一个字段只会被加进其中一条（`worse` 差点就是这样）
      const hit: PreflightOccurrence = { objectId: oid, gid, prop, message, detail }
      if (opts.worse != null) hit.worse = opts.worse
      const idx = this.hitIndex.get(key)
      if (idx == null) {
        if (opts.worse != null) this.hitWorst.set(key, opts.worse)
        this.hitIndex.set(key, item.occurrences.length)
        item.occurrences.push(hit)
        continue
      }
      // 已经有一条：只有「带排名且更糟」才顶掉它（与聚合项同一条规则）
      if (opts.worse == null) continue
      const prev = this.hitWorst.get(key)
      if (prev != null && opts.worse <= prev) continue
      this.hitWorst.set(key, opts.worse)
      item.occurrences[idx] = hit
    }
  }

  result(): PreflightIssue[] {
    return this.order.map((k) => this.items.get(k)!)
  }
}

/* -------------------------------- 各组检查 --------------------------------- */

/**
 * 页宽判据认的栏位（`page-width` 的合格范围由它们划定）：exact（等于）与 max（上限）；
 * typical / range 不参与。预检求值器与「一键修复」的选项都读这一份，不许各写一份筛选条件。
 */
export function judgedPageColumns(profile: PublicationProfile) {
  return derivePageColumns(profile).filter(
    (c) => num(c.width_mm) != null && ['exact', 'max'].includes(c.qualifier ?? 'exact'),
  )
}

/**
 * 这块画布的高度上限 → [规则路径, mm]；没规定 = null（ADR 0218 第 4 期）。
 * 期刊分大小开本时按画布宽度认：等于小开本栏宽用小开本的，否则用大开本的；几条都管得着取最宽松的。
 * 与后端 `page_height_cap` 同一口径。
 */
export function pageHeightCap(
  profile: PublicationProfile,
  widthMm: number,
): [(typeof MAX_HEIGHT_KEYS)[number], number] | null {
  const small = Math.abs(widthMm - SMALL_FORMAT_WIDTH_MM) <= (num(profile.widths_mm.tolerance_mm) ?? 0.5)
  let best: [(typeof MAX_HEIGHT_KEYS)[number], number] | null = null
  for (const path of ['max_height_mm', small ? 'max_height_small_mm' : 'max_height_large_mm'] as const) {
    const cap = num(profile[path])
    if (cap != null && cap > 0 && (best == null || cap > best[1])) best = [path, cap]
  }
  return best
}

/** 画布上 Tavotto 自己的子图编号（`(a)` 形，大小写都认）。后端 `SUB_LABEL_TEXT`，与 `isSubLabel` 同一判据。 */
const SUB_LABEL_TEXT = /^\([a-z]\)$/i

type PanelLabelKey = 'case' | 'bold'

/** 期刊对编号 `case` / `bold` 的要求 → 值与是否只是建议；没写 = null（ADR 0218 第 4 期）。后端 `panel_label_rule`。 */
export function panelLabelRule(
  profile: PublicationProfile,
  key: PanelLabelKey,
): { value: 'lower' | 'upper' | boolean; advised: boolean } | null {
  for (const [suffix, advised] of [['', false], ['_advised', true]] as const) {
    const value = profile[`panel_label_${key}${suffix}`]
    if (key === 'case' ? value === 'lower' || value === 'upper' : typeof value === 'boolean') {
      return { value: value as 'lower' | 'upper' | boolean, advised }
    }
  }
  return null
}

/** 新编号怎么写（期刊没写 = 小写、加粗）。**写法的唯一出处**：生成、检查、一键改都读它。后端 `panel_label_writing`。 */
export function panelLabelWriting(profile: PublicationProfile): { case: 'lower' | 'upper'; bold: boolean } {
  return {
    case: (panelLabelRule(profile, 'case')?.value ?? 'lower') as 'lower' | 'upper',
    bold: (panelLabelRule(profile, 'bold')?.value ?? true) as boolean,
  }
}

export const panelLabelText = (index: number, profile: PublicationProfile): string =>
  `(${String.fromCharCode((panelLabelWriting(profile).case === 'upper' ? 65 : 97) + index)})`

/** 这一个编号哪几样和期刊写的不一样；不是编号 / 期刊没写 = 空。后端 `panel_label_mismatch`。 */
export function panelLabelMismatch(profile: PublicationProfile, text: string, bold: boolean): PanelLabelKey[] {
  const stripped = String(text ?? '').trim()
  if (!SUB_LABEL_TEXT.test(stripped)) return []
  const bad: PanelLabelKey[] = []
  const letterCase = panelLabelRule(profile, 'case')
  if (letterCase && (stripped[1] === stripped[1].toUpperCase()) !== (letterCase.value === 'upper')) bad.push('case')
  const weight = panelLabelRule(profile, 'bold')
  if (weight && !!bold !== weight.value) bad.push('bold')
  return bad
}

/** 不一致的那几样（大小写|粗细|语气）→ 文案 key。后端 `_PANEL_LABEL_MESSAGES`。 */
const PANEL_LABEL_MESSAGES: Readonly<Record<string, string>> = {
  'upper||': 'panelLabelUpper',
  'lower||': 'panelLabelLower',
  '|bold|': 'panelLabelBold',
  '|regular|': 'panelLabelRegular',
  'upper|bold|': 'panelLabelUpperBold',
  'upper|regular|': 'panelLabelUpperRegular',
  'lower|bold|': 'panelLabelLowerBold',
  'lower|regular|': 'panelLabelLowerRegular',
  'upper||advised': 'panelLabelUpperAdvised',
  'lower||advised': 'panelLabelLowerAdvised',
  '|bold|advised': 'panelLabelBoldAdvised',
  '|regular|advised': 'panelLabelRegularAdvised',
  'upper|bold|advised': 'panelLabelUpperBoldAdvised',
  'upper|regular|advised': 'panelLabelUpperRegularAdvised',
  'lower|bold|advised': 'panelLabelLowerBoldAdvised',
  'lower|regular|advised': 'panelLabelLowerRegularAdvised',
  'upper|bold|mixed': 'panelLabelUpperBoldMixed',
  'upper|regular|mixed': 'panelLabelUpperRegularMixed',
  'lower|bold|mixed': 'panelLabelLowerBoldMixed',
  'lower|regular|mixed': 'panelLabelLowerRegularMixed',
}

/** 整张画布的编号写法只出一条（挂在第一个不一致的编号上）；从不说「符合」。后端 `_check_panel_labels`。 */
function checkPanelLabels(spec: PreflightSpec, profile: PublicationProfile, sink: Sink): void {
  const hits = spec.texts
    .filter((t) => !t.hidden)
    .map((t) => ({ t, bad: panelLabelMismatch(profile, t.text, t.bold) }))
    .filter((h) => h.bad.length)
  if (!hits.length) return
  const keys = (['case', 'bold'] as const).filter((k) => hits.some((h) => h.bad.includes(k)))
  const rules = keys.map((k) => ({ key: k, ...panelLabelRule(profile, k)! }))
  const advised = new Set(rules.map((r) => r.advised))
  const mode = advised.size > 1 ? 'mixed' : advised.has(true) ? 'advised' : ''
  const letterCase = rules.find((r) => r.key === 'case')
  const weight = rules.find((r) => r.key === 'bold')
  const first = (hits.find((h) => h.bad.includes('case')) ?? hits[0]).t
  const current = letterCase ? first.text.trim() : ''
  const want = letterCase?.value === 'upper' ? current.toUpperCase() : current.toLowerCase()
  const key = PANEL_LABEL_MESSAGES[`${letterCase?.value ?? ''}|${weight ? (weight.value ? 'bold' : 'regular') : ''}|${mode}`]
  sink.add('panel-label-style', pf(key, { current, want }), {
    objectIds: [first.id],
    detail: {
      label_ids: hits.map((h) => h.t.id),
      rule_paths: rules.map((r) => `panel_label_${r.key}${r.advised ? '_advised' : ''}`),
    },
    ...(mode === 'advised' ? { severity: 'suggestion' as const } : {}),
  })
}

/** 页宽是否落在规范的栏位里（没写栏位 = 是）。后端 `page_width_matches`。 */
export function pageWidthMatches(profile: PublicationProfile, widthMm: number): boolean {
  const tol = num(profile.widths_mm.tolerance_mm) ?? 0.5
  const columns = judgedPageColumns(profile)
  return (
    !columns.length ||
    columns.some((c) => (c.qualifier === 'exact' ? Math.abs(widthMm - c.width_mm) <= tol : widthMm <= c.width_mm + tol))
  )
}

/** 该不该报「图宽小于下限」（ADR 0218 第 4 期）：返回下限（mm），不报 = null。与后端 `reports_width_floor` 同一口径。 */
export function reportsWidthFloor(profile: PublicationProfile, pageWidthMm: number, widthMm: number): number | null {
  const floor = num(profile.min_width_mm)
  const tol = num(profile.widths_mm.tolerance_mm) ?? 0.5
  if (floor == null || floor <= 0 || widthMm >= floor - tol || !pageWidthMatches(profile, pageWidthMm)) return null
  return derivePageColumns(profile).some((c) => Math.abs(widthMm - c.width_mm) <= tol) ? null : floor
}

function checkWidthFloor(page: PreflightSpec['page'], profile: PublicationProfile, sink: Sink): void {
  const w = num((page.figure ?? page).w_mm) ?? 0
  const floor = w > 0 ? reportsWidthFloor(profile, num(page.w_mm) ?? 0, w) : null
  if (floor == null) return
  const key = severityOf(profile, 'page-width-min') === 'suggestion' ? 'pageWidthMinAdvised' : 'pageWidthMin'
  sink.add('page-width-min', pf(key, { actual: g(w), min: g(floor) }), {
    objectIds: page.figure ? [page.figure.id] : [],
    detail: { page_w_mm: r2(w), min_mm: floor, rule_path: 'min_width_mm' },
    prop: 'page.w',
  })
}

function checkPageHeight(page: PreflightSpec['page'], profile: PublicationProfile, sink: Sink): void {
  const w = num((page.figure ?? page).w_mm) ?? 0
  const h = num((page.figure ?? page).h_mm) ?? 0
  const found = pageHeightCap(profile, w)
  if (!found || h <= found[1] + (num(profile.widths_mm.tolerance_mm) ?? 0.5)) return
  const [path, cap] = found
  // 期刊只是建议时不说「规范允许」
  const key = severityOf(profile, 'page-height') === 'suggestion' ? 'pageHeightAdvised' : 'pageHeightMax'
  sink.add('page-height', pf(key, { actual: g(h), max: g(cap) }), {
    objectIds: page.figure ? [page.figure.id] : [],
    detail: { page_h_mm: r2(h), max_mm: cap, rule_path: path },
    prop: 'page.h',
  })
}

function checkPage(spec: PreflightSpec, profile: PublicationProfile, sink: Sink): void {
  const w = num(spec.page.w_mm) ?? 0
  const h = num(spec.page.h_mm) ?? 0
  const { single, double } = profile.widths_mm
  // 栏位只有一种读法：`page_columns`（期刊自有栏位），没写就由 widths_mm 派生单栏 / 双栏。
  // 参与判据的栏位：exact（页宽须与之相差 ≤ 容差）与 max（页宽不得超过它 + 容差）；
  // typical / range 的宽度不是「等于」也不是上限，不参与。
  const columns = judgedPageColumns(profile)
  const q = (c: { qualifier?: string }) => c.qualifier ?? 'exact'
  const maxes = columns.filter((c) => q(c) === 'max')
  if (!pageWidthMatches(profile, w)) {
    // detail.columns：exact 栏位保持 {id, width_mm}（缺省即 exact），非 exact 的带 qualifier
    const colDetail = columns.map((c) =>
      q(c) === 'exact'
        ? { id: c.id, width_mm: c.width_mm }
        : { id: c.id, width_mm: c.width_mm, qualifier: q(c) },
    )
    const message = maxes.length
      ? pf('pageWidthMax', { actual: g(w), max: g(Math.max(...maxes.map((c) => c.width_mm))) })
      : pf('pageWidth', {
          actual: g(w),
          want: columns.map((c) => g(c.width_mm)).join('/'),
          columns: columns
            .map((c) => `${c.label.zh} (${c.label.en}) ${g(c.width_mm)}`)
            .join(' / '),
        })
    sink.add('page-width', message, {
      detail: {
        page_w_mm: r2(w),
        single_mm: single,
        double_mm: double,
        column: null,
        columns: colDetail,
      },
      prop: 'page.w',
    })
  }

  checkWidthFloor(spec.page, profile, sink)
  checkPageHeight(spec.page, profile, sink)

  const ratios = profile.allowed_aspect_ratios ?? []
  if (ratios.length && w > 0 && h > 0) {
    const tolR = profile.aspect_tolerance ?? 0.04
    const actual = w / h
    let best: [string, number] | null = null
    for (const r of ratios) {
      if (!r.w || !r.h) continue
      const rel = Math.abs(actual - r.w / r.h) / (r.w / r.h)
      if (best == null || rel < best[1]) best = [r.id ?? `${g(r.w)}:${g(r.h)}`, rel]
      if (rel <= tolR) {
        best = [r.id ?? '', 0]
        break
      }
    }
    if (best != null && best[1] > tolR) {
      const allowed = ratios.map((r) => r.id).join('、')
      sink.add(
        'page-aspect',
        pf('pageAspect', { ratio: actual.toFixed(3), w: g(w), h: g(h), allowed }),
        { detail: { aspect: r2(actual), closest: best[0] } },
      )
    }
  }
}

function checkPanelState(panel: PreflightPanelSpec, sink: Sink): void {
  const pid = panel.id
  if (panel.missing) {
    sink.add('missing-asset', pf('missingAsset'), {
      objectIds: [pid],
    })
  }
  if (panel.render_error) {
    sink.add('render-error', pf('renderError'), {
      objectIds: [pid],
      detail: { error: String(panel.render_error).slice(0, 200) },
    })
  }
  if (panel.stale) {
    sink.add('stale-render', pf('staleRender'), { objectIds: [pid] })
  }
  const n = panel.unapplied_overrides | 0
  if (n > 0) {
    sink.add('unapplied-override', pf('unappliedOverride', { count: n }), {
      objectIds: [pid],
      detail: { count: n },
      worse: n,
    })
  }
}

/** 图类 → 规范里它的下限键（ADR 0227）。同源对：`engine/preflight.py` 的 `RASTER_KIND_FLOOR_KEYS` */
const RASTER_KIND_FLOOR_KEYS = {
  line_art: 'min_raster_dpi_line_art',
  photo: 'min_raster_dpi_photo',
  combination: 'min_raster_dpi_combination',
} as const

/** 面板的位图图类；缺席、形状不对、取值在闭集外一律 null（按今天判）。同源对：`_panel_raster_kind` */
function panelRasterKind(
  panel: PreflightPanelSpec,
): { status: keyof typeof RASTER_KIND_FLOOR_KEYS; basis: 'user' | 'auto' } | null {
  const fact = panel.raster_kind as unknown
  if (typeof fact !== 'object' || fact === null || Array.isArray(fact)) return null
  const { status, basis } = fact as Record<string, unknown>
  if (typeof status !== 'string' || !Object.hasOwn(RASTER_KIND_FLOOR_KEYS, status)) return null
  if (basis !== 'user' && basis !== 'auto') return null
  return { status: status as keyof typeof RASTER_KIND_FLOOR_KEYS, basis }
}

function checkPanelRaster(
  panel: PreflightPanelSpec,
  profile: PublicationProfile,
  sink: Sink,
): void {
  const pid = panel.id
  const wMm = num(panel.rect_mm[2]) ?? 0
  let minDpi = profile.min_raster_dpi ?? 300
  // 图类（ADR 0227 §四）：用户确认了的，按该类下限判（没有就还是 min_raster_dpi）；只是自动识别的，
  // 判据与今天逐字相同，仅当「看起来是线条图」且低于线条图下限时多一条建议级提示
  const kind = panelRasterKind(panel)
  const kindFloor = kind ? (num(profile[RASTER_KIND_FLOOR_KEYS[kind.status]]) ?? 0) : 0
  // 阈值是哪条规则路径定的：只有按图类的那条才写进 detail（缺席 = `min_raster_dpi`），出处卡据此只引那一条
  let rulePath: string | null = null
  if (kind && kind.basis === 'user' && kindFloor > 0) {
    minDpi = kindFloor
    rulePath = RASTER_KIND_FLOOR_KEYS[kind.status]
  }
  if (panel.px_w && wMm > 0) {
    const dpi = panel.px_w / (wMm / 25.4)
    if (dpi < minDpi) {
      sink.add(
        'raster-dpi',
        pf('rasterDpi', { dpi: dpi.toFixed(0), min: g(minDpi) }),
        {
          objectIds: [pid],
          detail: { dpi: r2(dpi), min_dpi: minDpi, ...(rulePath ? { rule_path: rulePath } : {}) },
          worse: -dpi,
        },
      )
    } else if (kind && kind.status === 'line_art' && kind.basis === 'auto' && dpi < kindFloor) {
      sink.add(
        'raster-dpi-kind-hint',
        pf('rasterDpiKindHint', { dpi: dpi.toFixed(0), min: g(kindFloor) }),
        { objectIds: [pid], detail: { dpi: r2(dpi), min_dpi: kindFloor }, worse: -dpi },
      )
    }
  }
  // 外部位图内部的文字字号无法可靠判定：如实报 not_verifiable，绝不假装通过
  sink.add(
    'raster-text-not-verifiable',
    pf('rasterTextNotVerifiable'),
    { objectIds: [pid] },
  )
}

/**
 * 被整体藏起来的图例的 gid。图例条目（`legend_text`，含标题）的 `visible` 是条目
 * 自己的可见性，图例整体 `set_visible(False)` 时它们仍报 true——「这段字画没画出来」
 * 要回到图例本体上问。与 `engine/preflight.py::_hidden_legends` 逐字同口径。
 */
function hiddenLegends(manifest: Manifest): Set<string> {
  const out = new Set<string>()
  for (const el of manifest.elements ?? []) {
    if (el.role === 'legend' && field(el, 'visible') === false) out.add(el.gid)
  }
  return out
}

/** gid 去掉最后一段（`axes_0.legend.texts_1` → `axes_0.legend`） */
function parentGid(gid: string): string {
  const i = gid.lastIndexOf('.')
  return i < 0 ? '' : gid.slice(0, i)
}

/**
 * 这个元素此刻画出来了吗——预检里所有「只量画出来的东西」共用的唯一判据：
 * `visible` 不是 false，且（图例条目）所在的图例没有被整体藏起来。
 * 与 `engine/preflight.py::_is_drawn` 同源。
 */
function isDrawn(el: ManifestElement, hidden: Set<string>): boolean {
  if (field(el, 'visible') === false) return false
  if (el.role === 'legend_text') return !hidden.has(parentGid(el.gid))
  return true
}

/**
 * 图例 gid → 它里面**画出来的条目文字**的字号（脚本值，不乘缩放）。`legend-font-size`
 * 量的是这个，不是图例的 `fontsize` 设置器；标题（`.title`）不在内——它是单独一个
 * 文字元素，由字号三条规则按自己的 gid 报。与 `engine/preflight.py::legend_entry_sizes` 同源。
 */
function legendEntrySizes(manifest: Manifest, hidden: Set<string>): Map<string, number[]> {
  const out = new Map<string, number[]>()
  for (const el of manifest.elements ?? []) {
    if (el.role !== 'legend_text' || !isDrawn(el, hidden)) continue
    const size = num(field(el, 'fontsize'))
    const leaf = el.gid.slice(el.gid.lastIndexOf('.') + 1)
    if (!leaf.startsWith('texts_') || size == null) continue
    const k = parentGid(el.gid)
    if (!out.has(k)) out.set(k, [])
    out.get(k)!.push(size)
  }
  return out
}

/**
 * 一切**画出来的文字元素**的字号。容器上的字号设置器（图例的 `fontsize` /
 * `title_fontsize`、色条的 `tick_fontsize`）不量：它们画出来的字已由 `legend_text`
 * （含图例标题）与 `ticks` 元素各自带着真实字号报过一遍，再量一次是同一段字报两次；
 * 而设置器的值与画出来的字会分叉（逐条改好图例项后 `_fontsize` 不动），那样的提醒
 * 用户永远消不掉。与 `engine/preflight.py::_iter_font_elements` 同源。
 */
function* fontElements(
  manifest: Manifest,
  hidden: Set<string>,
): Generator<[ManifestElement, number, string]> {
  for (const el of manifest.elements ?? []) {
    if (el.role === 'legend' || !isDrawn(el, hidden)) continue
    const size = num(field(el, 'fontsize'))
    if (size != null) yield [el, size, 'fontsize']
  }
}

/**
 * 有效字号低于参考记录的比较值时给 suggestion，并保留原话。该比较值由旧字段派生，
 * 不证明原文规定了下限；上下标求值器也无法区分。同源对：`preflight.py` 的 `_advise_font`。
 */
function adviseFont(
  profile: PublicationProfile,
  eff: number,
  sink: Sink,
  ids: { objectIds: string[]; gids?: string[] },
  prop: string,
): void {
  const adv = (profile.advisories ?? []).filter((a) => a.check === 'font-size-recommended')
  const body = adv.find((a) => a.role === 'body_min')
  const script = adv.find((a) => a.role === 'script_min')
  const lead = body ?? script
  if (!lead || lead.value_pt == null) return
  if (!(eff < lead.value_pt - FONT_FLOOR_TOL_PT)) return
  const quote = [body, script]
    .filter((a) => !!a)
    .map((a) => a!.quote)
    .join(' … ')
  const key = body && script ? 'fontSizeAdvisedBoth' : body ? 'fontSizeAdvisedBody' : 'fontSizeAdvisedScript'
  sink.add(
    'font-size-recommended',
    pf(key, {
      journal: lead.journal,
      body: body?.value_pt != null ? g(body.value_pt) : '',
      script: script?.value_pt != null ? g(script.value_pt) : '',
      quote,
    }),
    {
      ...ids,
      detail: {
        effective_pt: r2(eff),
        body_min_pt: body?.value_pt ?? null,
        script_min_pt: script?.value_pt ?? null,
      },
      worse: -eff,
      prop,
    },
  )
}

/** 期刊要求无衬线字体的提示（`advisories` 里 `font-family-serif`，只产生 suggestion 级提示，不是判据）。同源对：`preflight.py` 的 `_sans_advice`。 */
function sansAdvice(profile: PublicationProfile): Advisory | undefined {
  return (profile.advisories ?? []).find((a) => a.check === 'font-family-serif')
}

/** 图里用了衬线字体而期刊要求无衬线：suggestion，引用期刊原文。同源对：`preflight.py` 的 `_add_serif_advice`。 */
function addSerifAdvice(
  advice: Advisory,
  family: string,
  sink: Sink,
  ids: { objectIds: string[]; gids?: string[] },
  canvas: boolean,
  prop: string,
): void {
  sink.add(
    'font-family-serif',
    pf(canvas ? 'textFontFamilySerifAdvised' : 'fontFamilySerifAdvised', {
      family,
      journal: advice.journal,
      quote: advice.quote,
    }),
    { ...ids, detail: { family }, prop },
  )
}

function checkPanelFonts(
  panel: PreflightPanelSpec,
  profile: PublicationProfile,
  sink: Sink,
): void {
  const manifest = panel.manifest
  if (!manifest) return
  const pid = panel.id
  const scale = num(panel.scale) ?? 1
  const strict = num(profile.min_effective_font_size_pt) ?? FALLBACK_MIN_FONT_SIZE_PT
  const floor = num(profile.absolute_min_font_size_pt) ?? FALLBACK_MIN_FONT_SIZE_PT
  const biggest = profile.max_font_size_pt
  const fam = profile.font_family
  const accepted = new Set((fam.latin_accepted ?? []).map((s) => s.toLowerCase()))
  const flagged = new Set((fam.latin_substitutes_flagged ?? []).map((s) => s.toLowerCase()))
  const cjk = profile.cjk_fallback
  const cjkOk = new Set((cjk.accepted ?? []).map((s) => s.toLowerCase()))
  const weights = profile.text_weight_policy ?? {}
  const sans = sansAdvice(profile)
  const serifGids = new Map<string, { family: string; gids: string[] }>() // 小写族名 → 原样族名 + 用它的元素 gid

  const hidden = hiddenLegends(manifest)
  for (const [el, size, sizeProp] of fontElements(manifest, hidden)) {
    const gid = el.gid
    const eff = size * scale
    if (eff < floor - FONT_FLOOR_TOL_PT) {
      sink.add(
        'font-below-absolute-floor',
        pf('fontBelowFloor', { effective: eff.toFixed(2), floor: g(floor) }),
        { objectIds: [pid], gids: [gid], detail: { effective_pt: r2(eff), floor_pt: floor }, worse: -eff, prop: sizeProp },
      )
    } else if (eff < strict - FONT_FLOOR_TOL_PT) {
      sink.add(
        'font-too-small',
        pf('fontTooSmall', { effective: eff.toFixed(2), min: g(strict) }),
        { objectIds: [pid], gids: [gid], detail: { effective_pt: r2(eff), min_pt: strict }, worse: -eff, prop: sizeProp },
      )
    }
    if (eff > biggest) {
      sink.add(
        'font-too-large',
        pf('fontTooLarge', { effective: eff.toFixed(2), max: g(biggest) }),
        { objectIds: [pid], gids: [gid], detail: { effective_pt: r2(eff), max_pt: biggest }, worse: eff, prop: sizeProp },
      )
    }
    adviseFont(profile, eff, sink, { objectIds: [pid], gids: [gid] }, sizeProp)
  }

  for (const el of manifest.elements ?? []) {
    if (!isDrawn(el, hidden)) continue
    const gid = el.gid
    const family = field(el, 'fontfamily')
    const text = field(el, 'text')
    if (typeof family === 'string' && family) {
      const low = family.toLowerCase()
      if (sans && isSerifFontName(family)) {
        const hit = serifGids.get(low) ?? { family, gids: [] }
        hit.gids.push(gid)
        serifGids.set(low, hit)
      }
      if (accepted.size && !accepted.has(low)) {
        sink.add(
          'font-family-substituted',
          // 分两条完整句子而不是拼字符串：英文里那半句补语的位置和中文不一样
          flagged.has(low)
            ? pf('fontFamilySubstitutedKnown', { family, want: fam.latin })
            : pf('fontFamilySubstituted', { family, want: fam.latin }),
          { objectIds: [pid], gids: [gid], detail: { family }, prop: 'fontfamily' },
        )
      }
      // 中日韩白名单的主语是**真正画出汉字的那张脸**：正文族自己盖得住时是它；
      // 盖不住、由回退链（ADR 0045）接手时是 manifest 报的 `cjk_family`。
      // 只看正文族名会把回退链画得好好的中文报成「会是方框」。
      const face = typeof el.cjk_family === 'string' && el.cjk_family ? el.cjk_family : ''
      const drawnBy = face || family
      if (hasCjk(text) && cjk.required && !cjkOk.has(drawnBy.toLowerCase())) {
        sink.add(
          'cjk-fallback-missing',
          face ? pf('cjkFallbackUnaccepted', { family, face }) : pf('cjkFallbackMissing', { family }),
          { objectIds: [pid], gids: [gid], detail: { family, face: drawnBy }, prop: 'fontfamily' },
        )
      }
    }
    // 字形覆盖：判据是**引擎实际解析到的那套字体画不画得出这些字**
    // （manifest 的 `glyphs_missing` / `glyphs_fallback`，产生者只有
    // `engine/manifest._glyph_scan()` 一处）。与上面那条族白名单是两个问题：
    // 白名单里的字体没装上时它不响，而装了一个不在白名单里、却画得出中文的
    // 字体时它误报。
    const gone = el.glyphs_missing ?? []
    if (gone.length) {
      const chars = gone.join('')
      sink.add('glyph-missing', pf('glyphMissing', { chars, count: String(gone.length) }), {
        objectIds: [pid],
        gids: [gid],
        detail: { chars: gone, family: typeof family === 'string' ? family : '' },
        worse: gone.length,
        prop: 'fontfamily',
      })
    }
    const fellBack = el.glyphs_fallback ?? []
    if (fellBack.length) {
      const chars = fellBack.join('')
      sink.add(
        'glyph-substituted',
        pf('glyphSubstituted', { chars, count: String(fellBack.length) }),
        {
          objectIds: [pid],
          gids: [gid],
          detail: { chars: fellBack, family: typeof family === 'string' ? family : '' },
          prop: 'fontfamily',
        },
      )
    }
    const role = el.role
    const want = weights[role]
    if ((want === 'bold' || want === 'normal') && TEXT_ROLES.has(role)) {
      const got = field(el, 'weight')
      if (typeof got === 'string' && got && got !== want) {
        sink.add('text-weight-policy', pf('textWeightPolicy', { role, want, got }), {
          objectIds: [pid],
          gids: [gid],
          detail: { role, want, got },
          prop: 'weight',
        })
      }
    }
  }
  // 期刊要求无衬线、图里用了衬线：每个（面板，字体）一条，gids 列出用它的全部文字。同源对：`preflight.py` `_check_panel_fonts` 的收尾。
  if (sans) {
    for (const { family, gids } of serifGids.values()) {
      addSerifAdvice(sans, family, sink, { objectIds: [pid], gids }, false, 'fontfamily')
    }
  }
}

/**
 * 「数据线」线宽下限（`min_line_width_pt`）判的图元。同源对：`engine/preflight.py` 的 `DATA_LINE_ROLES`。
 * 只收确实画出描边的数据图元；坐标轴脊线 / 刻度 / 网格 / 图例框 / 标注箭头不是数据；
 * 散点与填充区域的描边不判（manifest 的 edgecolor 分不出「无边」与「黑边」）；误差棒不判（容器线宽不是误差线 / 帽的宽）。
 */
export const DATA_LINE_ROLES = ['line', 'linecoll', 'bar_series', 'bar']

function isDataLine(el: ManifestElement, role: string): boolean {
  if (!DATA_LINE_ROLES.includes(role)) return false
  if (role === 'line') {
    // 只画点不画线（plot(x, y, 'o')）：线宽是设置器，墨迹里没有这条线
    const ls = field(el, 'linestyle')
    return !(typeof ls === 'string' && ['none', ''].includes(ls.trim().toLowerCase()))
  }
  if (role === 'bar_series' || role === 'bar') {
    const ec = field(el, 'edgecolor')
    return !(typeof ec === 'string' && ['none', ''].includes(ec.trim().toLowerCase()))
  }
  return true
}

/**
 * `scale_domain` 里的计数：非负整数才算数（JSON 的 2.0 也算 2），其余一律当 0（不判）。
 * 同源对：`engine/preflight.py` 的 `_domain_count`。
 */
function domainCount(v: unknown): number {
  return typeof v === 'number' && Number.isInteger(v) && v > 0 ? v : 0
}

/**
 * V-001：对数轴上有 ≤ 0 的值（log 无定义，matplotlib 静默画到轴外 / 丢掉）。事实只读 axes 元素的
 * `scale_domain`（产生者只有 `engine/manifest.scale_domain`）：那一维 `status` 是 `ok` 且两个计数之和 > 0 才报，
 * `over_budget` / `unavailable` / 缺席一律不判。每个（axes, 维）一次命中，x 先于 y；与
 * `engine/preflight.py` 的 `_check_log_axis_nonpositive` 同源（golden `log-axis-*`）。
 */
function checkLogAxisNonpositive(
  manifest: Manifest,
  pid: string,
  hidden: Set<string>,
  sink: Sink,
): void {
  for (const el of manifest.elements ?? []) {
    if (el.role !== 'axes' || !isDrawn(el, hidden)) continue
    const domain = el.scale_domain
    if (!domain || typeof domain !== 'object' || Array.isArray(domain)) continue
    for (const dim of ['x', 'y'] as const) {
      const fact = domain[dim]
      if (!fact || typeof fact !== 'object' || fact.status !== 'ok') continue
      const points = domainCount(fact.nonpositive)
      const low = domainCount(fact.errorbar_low_nonpositive)
      const total = points + low
      if (total <= 0) continue
      sink.add(
        'log-axis-nonpositive',
        pf('logAxisNonpositive', { count: total, axis: dim }),
        {
          objectIds: [pid],
          gids: [el.gid],
          detail: { axis: dim, nonpositive: points, errorbar_low_nonpositive: low },
          worse: total,
          prop: `${dim}scale`,
        },
      )
    }
  }
}

/**
 * 轴上的数（柱的基线、轴范围的两端）写进文案的样子：约 4 位有效数字、去掉末尾的 0。
 * 同源对：`engine/preflight.py` 的 `_axis_num`（golden 连 message params 一起比）。小数位数按量级分档取
 * （不用 log10，两种语言在 10 的整次幂上可能差一个 ulp）；`toFixed` 对精确二进制值舍入、正好一半远离 0，
 * Python 侧用 `Decimal` 的 `ROUND_HALF_UP` 照做。
 */
const AXIS_NUM_EDGES = [
  1000, 100, 10, 1, 0.1, 0.01, 1e-3, 1e-4, 1e-5, 1e-6, 1e-7, 1e-8, 1e-9, 1e-10, 1e-11, 1e-12,
]
export function axisNum(v: number): string {
  const a = Math.abs(v)
  if (a >= 1e21) return String(v) // toFixed 在这里改写指数形式；轴范围到不了这么大
  const idx = AXIS_NUM_EDGES.findIndex((edge) => a >= edge)
  let text = v.toFixed(idx < 0 ? AXIS_NUM_EDGES.length : idx)
  if (text.includes('.')) text = text.replace(/0+$/, '').replace(/\.$/, '')
  return text === '-0' ? '0' : text
}

/** 「画了数据」的元素角色：坐标轴标题缺失只对画着这些的坐标轴判（与 engine/preflight.py `_AXIS_LABEL_DATA_ROLES` 同源） */
const AXIS_LABEL_DATA_ROLES = new Set(['line', 'scatter', 'bar_series', 'errorbar'])
/** 刻度文字是不是数字（与 engine/preflight.py `_NUMERIC_TICK` / `_YEAR_TICK` 逐字同源） */
const NUMERIC_TICK =
  /^[+\-\u2212]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)?(?:\.[0-9]+)?(?:[eE][+\-\u2212]?[0-9]+)?%?$|^\$?(?:\\mathdefault\{)?10\^\{?[+\-\u2212]?[0-9]+\}?\}?\$?$/
const YEAR_TICK = /^(?:1[89]|2[01])[0-9]{2}$/
const HAS_DIGIT = /[0-9]/

function numericTicks(texts: string[]): boolean {
  const shown = texts.map((t) => t.trim()).filter((t) => t)
  if (shown.length < 2 || !shown.every((t) => NUMERIC_TICK.test(t) && HAS_DIGIT.test(t))) return false
  return !shown.every((t) => YEAR_TICK.test(t))
}

function categoricalTicks(texts: string[]): boolean {
  const shown = texts.map((t) => t.trim()).filter((t) => t)
  return shown.length > 0 && !shown.every((t) => NUMERIC_TICK.test(t) && HAS_DIGIT.test(t))
}

/**
 * V-018：画着数据、刻度是数字的坐标轴没有标题（G-032）。主语、事实与例外见 `engine/preflight.py` 的
 * `_check_axis_label_missing`（golden `axis-label-missing-*`）；这里逐条同源。
 */
function checkAxisLabelMissing(
  manifest: Manifest,
  pid: string,
  hidden: Set<string>,
  sink: Sink,
): void {
  const elements = manifest.elements ?? []
  const labelled = new Set<string>()
  const ticks = new Map<string, string[]>()
  const hasData = new Set<string>()
  for (const el of elements) {
    const ax = axesOf(el.gid)
    if (!ax || !isDrawn(el, hidden)) continue
    if (el.role === 'axis_label') {
      const text = field(el, 'text')
      if ((el.gid === `${ax}.xlabel` || el.gid === `${ax}.ylabel`) && typeof text === 'string' && text.trim()) {
        labelled.add(el.gid)
      }
    } else if (el.role === 'ticklabel') {
      const m = /^([^.]+)\.([xy])ticklabels_/.exec(el.gid)
      const text = field(el, 'text')
      if (m && m[1] === ax && typeof text === 'string') {
        const key = `${ax}|${m[2]}`
        if (!ticks.has(key)) ticks.set(key, [])
        ticks.get(key)!.push(text)
      }
    } else if (AXIS_LABEL_DATA_ROLES.has(el.role) && el.gid.includes('.')) {
      hasData.add(ax)
    }
  }
  // 先筛出「满足本检查条件」的（axes, 维）：画出来、非内嵌、有数据、非分组图、这一维刻度全是数字
  const eligible = { x: new Set<string>(), y: new Set<string>() }
  const axesEls: Array<{ ax: string; el: (typeof elements)[number] }> = []
  for (const el of elements) {
    if (el.role !== 'axes' || !isDrawn(el, hidden) || el.inset_of) continue
    const ax = el.gid
    if (!hasData.has(ax)) continue
    // 分组的图整张不判：任意一根轴是类别 / 组别轴，两根轴都不报
    if (categoricalTicks(ticks.get(`${ax}|x`) ?? []) || categoricalTicks(ticks.get(`${ax}|y`) ?? [])) continue
    axesEls.push({ ax, el })
    for (const dim of ['x', 'y'] as const) {
      if (numericTicks(ticks.get(`${ax}|${dim}`) ?? [])) eligible[dim].add(ax)
    }
  }
  for (const { ax, el } of axesEls) {
    const peers = el.autoscale && typeof el.autoscale === 'object' ? el.autoscale.peers : undefined
    for (const dim of ['y', 'x'] as const) {
      if (!eligible[dim].has(ax)) continue
      const group = new Set<string>([ax])
      const shared = peers && typeof peers === 'object' ? peers[dim] : undefined
      if (Array.isArray(shared)) for (const g of shared) group.add(String(g))
      // 有标题看整组；代表只从组里满足条件的成员里挑（sharex 时只有底下一格画刻度）
      if ([...group].some((g) => labelled.has(`${g}.${dim}label`))) continue
      const first = [...group].filter((g) => eligible[dim].has(g)).sort()[0]
      if (ax !== first) continue
      sink.add(
        'axis-label-missing',
        pf(dim === 'y' ? 'axisLabelMissingY' : 'axisLabelMissingX'),
        { objectIds: [pid], gids: [ax] },
      )
    }
  }
}

/**
 * V-002：线性轴上柱的共同基线落在可见范围之外（柱底被截，柱长不再和数值成比例）。事实读 axes 元素的
 * `bar_baseline`（产生者只有 `engine/manifest.bar_baseline`）：那一维 `status` 是 `ok`，且同一元素 editable 里
 * 那一维的尺度正是 `linear`、范围是两个有限数（`lo < hi`，按 min / max 判）才判；缺范围 / 缺尺度 / 其它尺度一律
 * 不判。基线落在闭区间 `[lo, hi]` 外（容差为跨度的 1e-9）就报，每个（axes, 维）一次命中，x 先于 y，截得最远的
 * 基线决定 detail，`worse` 是截掉的距离占跨度的比例。与 `engine/preflight.py` 的
 * `_check_bar_baseline_truncated` 同源（golden `bar-baseline-*`）。
 */
function checkBarBaselineTruncated(
  manifest: Manifest,
  pid: string,
  hidden: Set<string>,
  sink: Sink,
): void {
  for (const el of manifest.elements ?? []) {
    if (el.role !== 'axes' || !isDrawn(el, hidden)) continue
    const facts = el.bar_baseline
    if (!facts || typeof facts !== 'object' || Array.isArray(facts)) continue
    for (const dim of ['x', 'y'] as const) {
      const fact = facts[dim]
      if (!fact || typeof fact !== 'object' || fact.status !== 'ok') continue
      if (field(el, `${dim}scale`) !== 'linear') continue
      const lim = field(el, `${dim}lim`)
      if (!Array.isArray(lim) || lim.length !== 2) continue
      const a = num(lim[0])
      const b = num(lim[1])
      if (a == null || b == null) continue
      const lo = Math.min(a, b)
      const hi = Math.max(a, b)
      const span = hi - lo
      if (!(span > 0)) continue
      const eps = span * 1e-9
      const entries = fact.baselines
      if (!Array.isArray(entries)) continue
      let worst: { dist: number; base: number; bars: number } | null = null
      for (const entry of entries) {
        if (!entry || typeof entry !== 'object' || Array.isArray(entry)) continue
        const base = num(entry.value)
        const bars = domainCount(entry.bars)
        if (base == null || bars <= 0 || (lo - eps <= base && base <= hi + eps)) continue
        const dist = base < lo ? lo - base : base - hi
        if (worst == null || dist > worst.dist) worst = { dist, base, bars }
      }
      if (worst == null) continue
      const edge = worst.base < lo ? lo : hi
      sink.add(
        'bar-baseline-truncated',
        pf(dim === 'y' ? 'barBaselineTruncatedY' : 'barBaselineTruncatedX', {
          baseline: axisNum(worst.base),
          low: axisNum(lo),
          high: axisNum(hi),
          edge: axisNum(edge),
        }),
        {
          objectIds: [pid],
          gids: [el.gid],
          detail: { axis: dim, baseline: worst.base, lim_low: lo, lim_high: hi, bars: worst.bars },
          worse: worst.dist / span,
          prop: `${dim}lim`,
        },
      )
    }
  }
}

/**
 * `legend_style_mismatch` 的 `prop` → 问题文案 key（多于一种 → `legendStyleMismatchMany`）。
 * 与 `engine/preflight.py` 的 `LEGEND_STYLE_MESSAGE` 严格同源（golden `legend-style-*` 看护）。
 */
const LEGEND_STYLE_MESSAGE: Record<string, string> = {
  color: 'legendStyleMismatchColor',
  linestyle: 'legendStyleMismatchLinestyle',
  linewidth: 'legendStyleMismatchLinewidth',
  marker: 'legendStyleMismatchMarker',
  markerfacecolor: 'legendStyleMismatchMarkerColor',
  markeredgecolor: 'legendStyleMismatchMarkerColor',
  facecolor: 'legendStyleMismatchFill',
  edgecolor: 'legendStyleMismatchFill',
}

/** 代理图例句柄只比这两项（与 `engine/preflight.py` / `engine/legendmodel.PROXY_MISMATCH_PROPS` 同值） */
const PROXY_MISMATCH_PROPS: readonly string[] = ['color', 'linestyle']

/** 图例项此刻显示的文字（一行、至多 30 字）。与 `engine/preflight.py::legend_entry_text` 同源。 */
function legendEntryText(el: ManifestElement): string {
  const v = field(el, 'text')
  const text = typeof v === 'string' && v.trim() ? v : String(el.label ?? '')
  return [...text.split(/\s+/).filter(Boolean).join(' ')].slice(0, 30).join('')
}

/**
 * 图例项的示意与它代表的图中对象看得见的样式不一致。事实只读图例项元素的 `legend_style_mismatch`；
 * 画出来、有 `legend_style_source`（worker 确证的来源系列，ADR 0219）的项才判——`legend_entry.source_gid`
 * 是 0034 的编辑绑定、可能是猜的，不当来源证据。prop 不认得的略过、同 prop 去重；`worse` = 不一致的属性种数。
 * 与 `engine/preflight.py` 的 `_check_legend_style_mismatch` 同源。
 */
function checkLegendStyleMismatch(
  manifest: Manifest,
  pid: string,
  hidden: Set<string>,
  sink: Sink,
): void {
  for (const el of manifest.elements ?? []) {
    if (el.role !== 'legend_text' || !isDrawn(el, hidden)) continue
    const source: unknown = el.legend_style_source
    if (typeof source !== 'string' || !source) continue
    const raw: unknown = el.legend_style_mismatch
    if (!Array.isArray(raw)) continue
    const props: string[] = []
    for (const d of raw as unknown[]) {
      if (!d || typeof d !== 'object' || Array.isArray(d)) continue
      const prop = (d as { prop?: unknown }).prop
      if (typeof prop !== 'string' || !(prop in LEGEND_STYLE_MESSAGE) || props.includes(prop)) continue
      props.push(prop)
    }
    if (!props.length) continue
    const keys = new Set(props.map((p) => LEGEND_STYLE_MESSAGE[p]))
    const key = keys.size === 1 ? [...keys][0] : 'legendStyleMismatchMany'
    sink.add('legend-style-mismatch', pf(key, { label: legendEntryText(el) }), {
      objectIds: [pid],
      gids: [el.gid],
      detail: { props, source_gid: source },
      worse: props.length,
    })
  }
}

/**
 * 代理图例句柄（脚本自己画的 `plt.Line2D`，没确证来源）的颜色 / 线型与它按文字唯一对上的那条线不一致（ADR 0219 修订 2026-12-14）。
 * 事实读图例项元素的 `legend_proxy_source` 与 `legend_proxy_mismatch`（对不上 / 对上多条时 worker 不给，这里不报）；
 * 已有 `legend_style_source`（来源确证）的项归 `legend-style-mismatch`。与 `engine/preflight.py` 的
 * `_check_legend_handle_style_mismatch` 同源。
 */
function checkLegendHandleStyleMismatch(
  manifest: Manifest,
  pid: string,
  hidden: Set<string>,
  sink: Sink,
): void {
  for (const el of manifest.elements ?? []) {
    if (el.role !== 'legend_text' || !isDrawn(el, hidden)) continue
    const verified: unknown = el.legend_style_source
    if (typeof verified === 'string' && verified) continue
    const source: unknown = el.legend_proxy_source
    const raw: unknown = el.legend_proxy_mismatch
    if (typeof source !== 'string' || !source || !Array.isArray(raw)) continue
    const props: string[] = []
    for (const d of raw as unknown[]) {
      if (!d || typeof d !== 'object' || Array.isArray(d)) continue
      const prop = (d as { prop?: unknown }).prop
      if (typeof prop !== 'string' || !PROXY_MISMATCH_PROPS.includes(prop) || props.includes(prop)) continue
      props.push(prop)
    }
    if (!props.length) continue
    const keys = new Set(props.map((p) => LEGEND_STYLE_MESSAGE[p]))
    const key = keys.size === 1 ? [...keys][0] : 'legendStyleMismatchMany'
    sink.add('legend-handle-style-mismatch', pf(key, { label: legendEntryText(el) }), {
      objectIds: [pid],
      gids: [el.gid],
      detail: { props, source_gid: source },
      worse: props.length,
    })
  }
}

/**
 * ADR 0219 关系层里进问题面板的发现（与 `engine/preflight.py` 的 `RELATION_CHECKS`、`engine/figrelations.ISSUE_CHECKS` 同值）。
 * 图例 ↔ 系列不在这里：它只有一份，即上面的 `legend-style-mismatch`（只认 worker 确证的来源）。
 */
export const RELATION_CHECKS = [
  'errorbar-color-mismatch',
  'condition-style-mismatch',
  'colorbar-range-clipped',
  'twin-axis-color-mismatch',
  'annotation-target-outside',
] as const
/** 每条检查认的属性闭集（也是文案 key 的后缀；与 `preflight.py` 的 `RELATION_PROPS` 同值） */
export const RELATION_PROPS: Record<string, readonly string[]> = {
  'condition-style-mismatch': ['color', 'marker'],
  'colorbar-range-clipped': ['min', 'max'],
  'twin-axis-color-mismatch': ['label', 'ticks'],
  'annotation-target-outside': ['hidden', 'outside'],
}
// 跨子图同一条件的文案键写成字面量（不拼接）：i18n 死键检查要能看到发射点
const CONDITION_MISMATCH_KEY: Record<string, 'conditionStyleMismatchColor' | 'conditionStyleMismatchMarker'> = {
  color: 'conditionStyleMismatchColor',
  marker: 'conditionStyleMismatchMarker',
}

const isRecord = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v)

/** 关系层 `values[prop]` 的 `[这一方, 另一方]`：两个字符串才收（与 Python `_pair` 同源） */
function relationPair(v: unknown): [string, string] | null {
  return Array.isArray(v) && v.length === 2 && typeof v[0] === 'string' && typeof v[1] === 'string'
    ? [v[0], v[1]]
    : null
}

/**
 * ADR 0219：图的科研关系层的发现**只折叠、不重算**——判据在 worker（`engine/figrelations.py`），前端不移植认关系的逻辑。
 * 只收 `relations.status === 'ok'`、`check` 在 `RELATION_CHECKS` 里、`confidence === 'certain'` 的；主语必须是这张
 * manifest 里画出来的元素。**只认这张面板自己那份渲染**（ADR 0017）：面板过期、或文档里的 override 还没画进这份
 * manifest（`unapplied_overrides`），或 manifest 根本不是自己那份渲染（`manifest_borrowed`，显示回退借来的
 * 就是这样）时整段不判。与 `engine/preflight.py`
 * `_check_figure_relations` 同源（golden `relation-*`）。
 */
function checkFigureRelations(
  panel: PreflightPanelSpec,
  manifest: Manifest,
  pid: string,
  hidden: Set<string>,
  sink: Sink,
): void {
  const rel: unknown = manifest.relations
  if (!isRecord(rel) || rel.status !== 'ok') return
  if (panel.stale || panel.manifest_borrowed === true || (num(panel.unapplied_overrides) ?? 0) > 0) return
  const findings = rel.findings
  if (!Array.isArray(findings)) return
  const byGid = new Map<string, ManifestElement>()
  for (const el of manifest.elements ?? []) if (isRecord(el)) byGid.set(String(el.gid), el)
  for (const f of findings) {
    if (!isRecord(f) || f.confidence !== 'certain') continue
    const check = f.check
    if (typeof check !== 'string' || !(RELATION_CHECKS as readonly string[]).includes(check)) continue
    const subject = f.subject
    if (typeof subject !== 'string' || !subject) continue
    const el = byGid.get(subject)
    if (!el || !isDrawn(el, hidden)) continue
    const other = typeof f.other === 'string' ? f.other : null
    const rawDetail = isRecord(f.detail) ? f.detail : {}
    const rawValues = isRecord(rawDetail.values) ? rawDetail.values : {}
    if (check === 'errorbar-color-mismatch') {
      const bar = rawValues.errorbar
      const own = rawValues.series
      if (typeof bar !== 'string' || typeof own !== 'string') continue
      sink.add('errorbar-color-mismatch', pf('errorbarColorMismatch', { errorbar: bar, series: own }), {
        objectIds: [pid],
        gids: [subject],
        detail: { other, values: { errorbar: bar, series: own } },
        worse: 1,
      })
      continue
    }
    const allowed = RELATION_PROPS[check]
    const rawProps = Array.isArray(f.props) ? f.props : []
    if (check === 'colorbar-range-clipped') {
      const props = rawProps.filter((p): p is string => typeof p === 'string' && allowed.includes(p))
      const { vmin, vmax, data_min: dataMin, data_max: dataMax } = rawValues
      if (
        !props.length ||
        typeof vmin !== 'string' ||
        typeof vmax !== 'string' ||
        typeof dataMin !== 'string' ||
        typeof dataMax !== 'string'
      )
        continue
      // 文案按侧（字面量 key）：只说没画箭头的那一端
      const key =
        props.length === 2
          ? 'colorbarRangeClippedBoth'
          : props[0] === 'min'
            ? 'colorbarRangeClippedMin'
            : 'colorbarRangeClippedMax'
      sink.add(check, pf(key, { vmin, vmax, dataMin, dataMax }), {
        objectIds: [pid],
        gids: [subject],
        detail: { other, props, values: { vmin, vmax, data_min: dataMin, data_max: dataMax } },
        worse: props.length,
      })
      continue
    }
    if (check === 'twin-axis-color-mismatch') {
      const props = rawProps.filter((p): p is string => typeof p === 'string' && allowed.includes(p))
      const axis = rawValues.axis
      const own = rawValues.series
      if (!props.length || typeof axis !== 'string' || typeof own !== 'string') continue
      sink.add(check, pf('twinAxisColorMismatch', { axis, series: own }), {
        objectIds: [pid],
        gids: [subject],
        detail: { other, props, values: { axis, series: own } },
        worse: props.length,
      })
      continue
    }
    if (check === 'annotation-target-outside') {
      const props = rawProps.filter((p): p is string => typeof p === 'string' && allowed.includes(p))
      if (props.length !== 1) continue
      // hidden：matplotlib 按 annotation_clip 整条没画；outside：画了，箭头伸出坐标区
      const hidden = props[0] === 'hidden'
      const label = typeof rawDetail.text === 'string' ? rawDetail.text : ''
      sink.add(check, pf(hidden ? 'annotationTargetHidden' : 'annotationTargetOutside', {}), {
        objectIds: [pid],
        gids: [subject],
        detail: { other, props, text: label },
        // 同一面板两种都有时并成一条：没画出来的那种更严重，文案取它
        worse: hidden ? 2 : 1,
      })
      continue
    }
    const props = rawProps.filter(
      (p): p is string => typeof p === 'string' && allowed.includes(p) && relationPair(rawValues[p]) != null,
    )
    if (!props.length) continue
    const values: Record<string, [string, string]> = {}
    for (const p of props) values[p] = relationPair(rawValues[p])!
    const [thisV, otherV] = values[props[0]]
    const detail: Record<string, unknown> = { other, props, values }
    const message = pf(CONDITION_MISMATCH_KEY[props[0]], { here: thisV, there: otherV })
    sink.add(check, message, { objectIds: [pid], gids: [subject], detail, worse: props.length })
  }
}

function checkPanelAxes(panel: PreflightPanelSpec, profile: PublicationProfile, sink: Sink): void {
  const manifest = panel.manifest
  if (!manifest) return
  const pid = panel.id
  const scale = num(panel.scale) ?? 1
  const axis = profile.axis_policy
  const legend = profile.legend_policy
  const presets = profile.line_widths_pt ?? []
  const tol = profile.line_width_tolerance_pt ?? 0.08
  // 数据线宽下限：缺席 / 0 = 不判（旧快照、课题组规范都没有这个键）
  const minLw = num(profile.min_line_width_pt) ?? 0
  const wantDir = axis.tick_direction
  const enclosed = !!axis.enclosed_spines
  const maxLabels = axis.max_tick_labels | 0
  const labelRe = axis.label_format_regex ? new RegExp(axis.label_format_regex) : null
  const palette = profile.palette_policy
  const badCmaps = new Set((palette.discouraged_colormaps ?? []).map((c) => c.toLowerCase()))
  const goodCmaps = new Set(
    Object.values(palette.by_semantic ?? {})
      .flat()
      .map((c) => c.toLowerCase()),
  )

  const hidden = hiddenLegends(manifest)
  const legendSizes = legendEntrySizes(manifest, hidden)
  const barredSeries = new Set<string>()
  for (const el of manifest.elements ?? []) {
    if (el.role === 'bar') barredSeries.add(parentGid(el.gid))
  }

  const tickLabels = new Map<string, number>()
  const linesByAxes = new Map<string, ManifestElement[]>()
  const scattersByAxes = new Map<string, ManifestElement[]>()
  const rolesByAxes = new Map<string, Set<string>>()

  for (const el of manifest.elements ?? []) {
    const gid = el.gid
    const role = el.role
    const ax = axesOf(gid)
    if (!rolesByAxes.has(ax)) rolesByAxes.set(ax, new Set())
    rolesByAxes.get(ax)!.add(role)

    if (role === 'legend' && isDrawn(el, hidden)) {
      if (legend.frame === false && field(el, 'frameon') === true) {
        sink.add('legend-frame', pf('legendFrame'), { objectIds: [pid], gids: [gid], prop: 'frameon' })
      }
      // 量的是图例里**画出来的条目文字**，不是图例的 `fontsize` 设置器（它是创建时的
      // 值，逐条改完条目也不动）。多条出界取离区间最远的那条
      const lo = num(legend.min_font_size_pt)
      const hi = num(legend.max_font_size_pt)
      if (lo != null && hi != null) {
        let worst: { dist: number; eff: number } | null = null
        for (const size of legendSizes.get(gid) ?? []) {
          const eff = size * scale
          if (eff < lo - 1e-9 || eff > hi + 1e-9) {
            // 越出区间越远越糟（两边都可能出界，所以取到区间的距离）
            const dist = Math.max(lo - eff, eff - hi)
            if (worst == null || dist > worst.dist) worst = { dist, eff }
          }
        }
        if (worst) {
          sink.add(
            'legend-font-size',
            pf('legendFontSize', { effective: worst.eff.toFixed(2), min: g(lo), max: g(hi) }),
            { objectIds: [pid], gids: [gid], detail: { effective_pt: r2(worst.eff) },
              worse: worst.dist, prop: 'fontsize' },
          )
        }
      }
    }

    if (role === 'ticks') {
      const got = field(el, 'direction')
      if (wantDir && typeof got === 'string' && got !== wantDir) {
        sink.add('tick-direction', pf('tickDirection', { got, want: wantDir }), {
          objectIds: [pid],
          gids: [gid],
          detail: { direction: got, want: wantDir },
          prop: 'direction',
        })
      }
    }

    if (role === 'ticklabel' && isDrawn(el, hidden)) {
      const prefix = gid.slice(0, gid.lastIndexOf('_'))
      tickLabels.set(prefix, (tickLabels.get(prefix) ?? 0) + 1)
    }

    if (role === 'axes') {
      if (enclosed) {
        const off = (['top', 'right', 'bottom', 'left'] as const).filter(
          (s) => field(el, `spine_${s}`) === false,
        )
        if (off.length) {
          sink.add(
            'spines-not-enclosed',
            pf('spinesNotEnclosed', { sides: off.join(', ') }),
            { objectIds: [pid], gids: [gid], detail: { missing: off } },
          )
        }
      }
      const lw = num(field(el, 'spine_linewidth'))
      const frameLw = axis.frame_linewidth_pt ?? []
      if (lw != null && frameLw.length) {
        const eff = lw * scale
        if (frameLw.every((v) => Math.abs(eff - v) > tol)) {
          sink.add(
            'line-width-off-preset',
            pf('frameWidthOffPreset', { effective: eff.toFixed(2), presets: frameLw.map(g).join('/') }),
            { objectIds: [pid], gids: [gid], detail: { effective_pt: r2(eff) },
              worse: Math.min(...frameLw.map((v) => Math.abs(eff - v))), prop: 'spine_linewidth' },
          )
        }
      }
    }

    if (role === 'axis_label' && labelRe && isDrawn(el, hidden)) {
      const text = field(el, 'text')
      if (typeof text === 'string' && text.trim() && !labelRe.test(text.trim())) {
        sink.add(
          'axis-label-format',
          pf('axisLabelFormat', { label: text.trim().slice(0, 30), want: axis.label_format }),
          { objectIds: [pid], gids: [gid], detail: { text: text.trim().slice(0, 60) }, prop: 'text' },
        )
      }
    }

    // 柱形系列容器的 linewidth 是设置器（广播到每根柱）；柱已各自登记成 `bar` 元素、
    // 各报各的，再量容器是同一处墨迹报两遍。茎叶 / 误差棒的成员没有登记成元素，
    // 容器就是唯一的被量对象，照旧量
    if (
      ['line', 'scatter', 'fill', 'bar_series', 'bar', 'errorbar', 'arrow_patch'].includes(role) &&
      !(role === 'bar_series' && barredSeries.has(gid))
    ) {
      const lw = num(field(el, 'linewidth'))
      if (lw != null && presets.length && lw > 0) {
        const eff = lw * scale
        if (presets.every((v) => Math.abs(eff - v) > tol)) {
          sink.add(
            'line-width-off-preset',
            pf('lineWidthOffPreset', { effective: eff.toFixed(2), presets: presets.map(g).join('/') }),
            { objectIds: [pid], gids: [gid], detail: { effective_pt: r2(eff) },
              worse: Math.min(...presets.map((v) => Math.abs(eff - v))), prop: 'linewidth' },
          )
        }
      }
    }
    if (minLw > 0 && isDrawn(el, hidden) && isDataLine(el, role) && !(role === 'bar_series' && barredSeries.has(gid))) {
      const lw = num(field(el, 'linewidth'))
      if (lw != null && lw > 0) {
        const eff = lw * scale
        if (eff < minLw - 1e-9) {
          sink.add(
            'line-width-below-min',
            pf('lineWidthBelowMin', { effective: eff.toFixed(2), min: g(minLw) }),
            { objectIds: [pid], gids: [gid], detail: { effective_pt: r2(eff) },
              worse: minLw - eff, prop: 'linewidth' },
          )
        }
      }
    }
    if (role === 'legend_text' && isDrawn(el, hidden)) {
      // 图例项的示意线（ADR 0034）：自定义的那些自己是一份状态，宽度要过档位，
      // 定位到图例项本身；跟随源的由源那条规则管着（再报一次是同一件事报两遍）
      const lw = num(field(el, 'handle_linewidth'))
      if (lw != null && presets.length && lw > 0 && field(el, 'binding') !== 'follow_source') {
        const eff = lw * scale
        if (presets.every((v) => Math.abs(eff - v) > tol)) {
          sink.add(
            'line-width-off-preset',
            pf('lineWidthOffPreset', { effective: eff.toFixed(2), presets: presets.map(g).join('/') }),
            { objectIds: [pid], gids: [gid], detail: { effective_pt: r2(eff) },
              worse: Math.min(...presets.map((v) => Math.abs(eff - v))), prop: 'handle_linewidth' },
          )
        }
      }
    }
    if (role === 'line') {
      if (!linesByAxes.has(ax)) linesByAxes.set(ax, [])
      linesByAxes.get(ax)!.push(el)
    }
    if (role === 'scatter') {
      if (!scattersByAxes.has(ax)) scattersByAxes.set(ax, [])
      scattersByAxes.get(ax)!.push(el)
    }

    if (role === 'image' || role === 'colorbar') {
      const cmap = field(el, 'cmap')
      if (typeof cmap === 'string' && cmap) {
        const low = cmap.toLowerCase()
        if (badCmaps.has(low)) {
          sink.add(
            'discouraged-colormap',
            pf('discouragedColormap', { cmap, recommended: palette.recommended }),
            { objectIds: [pid], gids: [gid], detail: { cmap }, prop: 'cmap' },
          )
        } else if (goodCmaps.size && !goodCmaps.has(low)) {
          sink.add(
            'palette-semantic',
            pf('paletteSemantic', { cmap, url: palette.url }),
            { objectIds: [pid], gids: [gid], detail: { cmap }, prop: 'cmap' },
          )
        }
      }
    }
  }

  for (const prefix of [...tickLabels.keys()].sort()) {
    const count = tickLabels.get(prefix)!
    if (maxLabels && count > maxLabels) {
      sink.add(
        'tick-label-count',
        pf('tickLabelCount', { axis: prefix, count, max: maxLabels }),
        { objectIds: [pid], gids: [prefix], detail: { count }, worse: count },
      )
    }
  }

  // --- 数据与编码客观不一致（V-001）：数学上可判定，进 warn；不自动修（改 symlog / 删点是科学决策） ---
  checkLogAxisNonpositive(manifest, pid, hidden, sink)
  // V-002 线性轴上柱的共同基线被截掉：同属这一档，同样不自动修（从 0 起还是改点图由作者定）
  checkBarBaselineTruncated(manifest, pid, hidden, sink)
  // 图例示意与它代表的曲线 / 柱看得见的样式对不上：同属客观不一致，进 warn；不自动修
  checkLegendStyleMismatch(manifest, pid, hidden, sink)
  checkLegendHandleStyleMismatch(manifest, pid, hidden, sink)
  // ADR 0219 关系层：误差线 ↔ 系列与同一条件跨子图（suggestion）；结论在 worker，这里只折叠（图例那条是上面的 legend-style-mismatch）
  checkFigureRelations(panel, manifest, pid, hidden, sink)
  // V-018 画着数据、刻度是数字的坐标轴没有标题（G-032）：只给建议，不替用户起标题
  checkAxisLabelMissing(manifest, pid, hidden, sink)

  // --- 数据语义：只给建议，绝不替用户裁决 ---
  for (const ax of [...rolesByAxes.keys()].sort()) {
    const roles = rolesByAxes.get(ax)!
    if (roles.has('bar_series') && !roles.has('errorbar')) {
      sink.add(
        'bar-without-errorbar',
        pf('barWithoutErrorbar'),
        { objectIds: [pid], gids: [ax] },
      )
    }
    const lines = linesByAxes.get(ax) ?? []
    if (lines.some((l) => FIT_WORDS.test(String(field(l, 'label') ?? ''))) && !roles.has('fill')) {
      sink.add(
        'fit-without-ci',
        pf('fitWithoutCi'),
        { objectIds: [pid], gids: [ax] },
      )
    }
    // 没有 marker 又共用同一种线型的曲线才分不开：实线 + 虚线本来就是这条建议
    // 给出的解法之一，线型各不相同时不响（与 engine/preflight.py 同一条判据）
    // 点单独画成同色同数据的散点系列（数据出图的「点 + 折线」）也算这条线的 marker
    const scatters = scattersByAxes.get(ax) ?? []
    const noMarkers =
      lines.length >= 2 &&
      lines.every(
        (l) =>
          ['None', 'none', ''].includes(String(field(l, 'marker') ?? 'None')) &&
          !scatters.some((sc) => scatterMarksLine(l, sc)),
      )
    const styles = new Set(lines.map((l) => String(field(l, 'linestyle') ?? '-')))
    if (noMarkers && styles.size < lines.length) {
      sink.add(
        'palette-line-markers',
        pf('paletteLineMarkers', { count: lines.length }),
        { objectIds: [pid], gids: [ax], detail: { lines: lines.length }, worse: lines.length },
      )
    }
  }
}

function checkGeometry(spec: PreflightSpec, sink: Sink): void {
  const pw = num(spec.page.w_mm) ?? 0
  const ph = num(spec.page.h_mm) ?? 0
  const margin = num(spec.page.margin_mm) ?? 0
  const visible = spec.objects.filter((o) => !o.hidden)

  const out = visible
    .filter(
      (o) =>
        o.rect_mm[0] < -EPS_MM ||
        o.rect_mm[1] < -EPS_MM ||
        o.rect_mm[0] + o.rect_mm[2] > pw + EPS_MM ||
        o.rect_mm[1] + o.rect_mm[3] > ph + EPS_MM,
    )
    .map((o) => o.id)
  if (out.length) {
    sink.add('out-of-page', pf('outOfPage'), { objectIds: out })
  }
  if (margin > 0) {
    const outSet = new Set(out)
    const near = visible
      .filter(
        (o) =>
          !outSet.has(o.id) &&
          (o.rect_mm[0] < margin - EPS_MM ||
            o.rect_mm[1] < margin - EPS_MM ||
            o.rect_mm[0] + o.rect_mm[2] > pw - margin + EPS_MM ||
            o.rect_mm[1] + o.rect_mm[3] > ph - margin + EPS_MM),
      )
      .map((o) => o.id)
    if (near.length) {
      sink.add('outside-margin', pf('outsideMargin', { margin: g(margin) }), { objectIds: near })
    }
  }

  const panels = visible.filter((o) => o.type === 'panel')
  const hit: string[] = []
  for (let a = 0; a < panels.length; a++) {
    for (let b = a + 1; b < panels.length; b++) {
      const ra = panels[a].rect_mm
      const rb = panels[b].rect_mm
      const w = Math.min(ra[0] + ra[2], rb[0] + rb[2]) - Math.max(ra[0], rb[0])
      const h = Math.min(ra[1] + ra[3], rb[1] + rb[3]) - Math.max(ra[1], rb[1])
      if (w > 0 && h > 0 && w * h > 1) {
        for (const o of [panels[a], panels[b]]) if (!hit.includes(o.id)) hit.push(o.id)
      }
    }
  }
  if (hit.length) sink.add('overlap', pf('overlap'), { objectIds: hit })

  const hidden = spec.objects.filter((o) => o.hidden).map((o) => o.id)
  if (hidden.length) sink.add('hidden', pf('hidden'), { objectIds: hidden })
}

/**
 * 画布上判线宽下限的对象类型（ADR 0208 §四 第 7 条：所有画布上的箭头 / 形状 / 路径都管，包括用户自己画的）。
 * 严格同源对：`engine/preflight.py` 的 `CANVAS_STROKE_TYPES`。
 */
export const CANVAS_STROKE_TYPES = ['arrow', 'shape', 'path']

/**
 * 画布对象的描边 < 期刊线宽下限（`min_line_width_pt`）→ `line-width-below-min`。与数据线同一条检查，
 * 文案另一句；`stroke_pt` 已是页面上的绝对 pt，不乘缩放；缺席 = 没有描边，不判；等于下限不报。
 * 严格同源对：`engine/preflight.py` `_check_canvas_strokes`。
 */
function checkCanvasStrokes(spec: PreflightSpec, profile: PublicationProfile, sink: Sink): void {
  const minLw = num(profile.min_line_width_pt) ?? 0
  if (minLw <= 0) return
  for (const o of spec.objects) {
    if (o.hidden || !CANVAS_STROKE_TYPES.includes(o.type)) continue
    const lw = num(o.stroke_pt)
    if (lw == null || lw <= 0 || lw >= minLw - 1e-9) continue
    sink.add(
      'line-width-below-min',
      pf('canvasLineWidthBelowMin', { effective: lw.toFixed(2), min: g(minLw) }),
      { objectIds: [o.id], detail: { effective_pt: r2(lw) }, worse: minLw - lw, prop: 'strokePt' },
    )
  }
}

/** 画布对象画得出的描边宽度（pt）；没有描边（关掉 / 全透明 / 不是能描边的类型）回 undefined */
export function canvasStrokePt(o: CanvasObject): number | undefined {
  let on: boolean
  if (o.type === 'arrow') on = true
  else if (o.type === 'shape') on = shapeStrokeOn(o)
  else if (o.type === 'path') on = readPath(o).strokeOn
  else return undefined
  if (!on || strokeOpacityOf(o.strokeOpacity) === 0) return undefined
  // 描边渐变的色标全透明：画出来也是全透明（`canvas/gradientPaint.usePaints` 同一份读法），不算有描边（Codex #2195）
  if (o.type !== 'arrow') {
    const g = effectiveStrokeGradient(o, on)
    if (g && g.stops.every((st) => st.opacity === 0)) return undefined
  }
  return Number.isFinite(o.strokePt) && o.strokePt > 0 ? o.strokePt : undefined
}

function checkTexts(spec: PreflightSpec, profile: PublicationProfile, sink: Sink): void {
  const strict = num(profile.min_effective_font_size_pt) ?? FALLBACK_MIN_FONT_SIZE_PT
  const floor = num(profile.absolute_min_font_size_pt) ?? FALLBACK_MIN_FONT_SIZE_PT
  const cjk = profile.cjk_fallback
  const fam = profile.font_family
  const accepted = new Set((fam?.latin_accepted ?? []).map((s) => s.toLowerCase()))
  const flagged = new Set((fam?.latin_substitutes_flagged ?? []).map((s) => s.toLowerCase()))
  const sans = sansAdvice(profile)
  for (const t of spec.texts) {
    if (t.hidden) continue
    const size = num(t.size_pt) ?? 0
    // 画布标注的 size_pt 已经是页面上的绝对 pt：不再乘 scale
    if (size < floor - FONT_FLOOR_TOL_PT) {
      sink.add('font-below-absolute-floor', pf('textBelowFloor', { size: g(size), floor: g(floor) }), {
        objectIds: [t.id],
        detail: { effective_pt: r2(size), floor_pt: floor },
        worse: -size,
        prop: 'sizePt',
      })
    } else if (size < strict - FONT_FLOOR_TOL_PT) {
      sink.add('font-too-small', pf('textTooSmall', { size: g(size), min: g(strict) }), {
        objectIds: [t.id],
        detail: { effective_pt: r2(size), min_pt: strict },
        worse: -size,
        prop: 'sizePt',
      })
    }
    adviseFont(profile, size, sink, { objectIds: [t.id] }, 'sizePt')
    // 字体族：画布文字现在也能各设各的，规范里那条族约束必须看得见它们
    // ——**新增一条能违反规则的路，就要同时把检查的范围扩到那条路上**。
    const family = String(t.font_family ?? '')
    if (family && sans && isSerifFontName(family)) addSerifAdvice(sans, family, sink, { objectIds: [t.id] }, true, 'fontFamily')
    if (family && accepted.size && !accepted.has(family.toLowerCase())) {
      const known = flagged.has(family.toLowerCase())
      sink.add(
        'font-family-substituted',
        known
          ? pf('textFontFamilySubstitutedKnown', { family, want: fam.latin })
          : pf('textFontFamilySubstituted', { family, want: fam.latin }),
        { objectIds: [t.id], detail: { family }, prop: 'fontFamily' },
      )
    }
    // 字形覆盖：量的是**渲染表示**（标记拆掉、该合成的已合成），
    // 判据与 `engine/preflight.py` 同源，读同一张生成的覆盖表。
    const { missing, substituted } = t.source_font_in_use
      ? { missing: [], substituted: [] } // 用户脸的覆盖表在本机、不在批准集合里：不拿批准表冒充（ADR 0164）
      : textDiagnostics(t.text, t.interpretation, t.text_format)
    if (missing.length) {
      const chars = missing.join('')
      sink.add('glyph-missing', pf('textGlyphMissing', { chars, count: String(missing.length) }), {
        objectIds: [t.id],
        detail: { chars: missing, family },
        worse: missing.length,
      })
    }
    if (substituted.length) {
      const chars = substituted.join('')
      sink.add(
        'glyph-substituted',
        pf('textGlyphSubstituted', { chars, count: String(substituted.length) }),
        { objectIds: [t.id], detail: { chars: substituted, family } },
      )
    }
    if (hasCjk(t.text) && cjk.required && !(cjk.accepted ?? []).length) {
      sink.add('cjk-fallback-missing', pf('textCjkFallbackMissing'), {
        objectIds: [t.id],
      })
    }
    // 原图字体用不了（ADR 0164）：名字保留 + 回退，不把「画出来的不是它」藏起来
    if (t.source_font_missing?.family) {
      const { family: font, reason } = t.source_font_missing
      sink.add(
        'source-font-unavailable',
        pf(SOURCE_FONT_MESSAGES[reason] ?? 'textSourceFontUnreadable', { font, fallback: family || 'serif' }),
        { objectIds: [t.id], detail: { font, reason }, prop: 'fontFamily' },
      )
    }
    // 排不出来的公式：导出时按源码原样画（不吞字）并给 `math_unrenderable` 警告；这里让它
    // 进问题面板。事实（哪些公式失败）由 spec 带进来——求值器不起排版进程。
    const bad = (t.math_errors ?? []).filter((e) => e && typeof e.src === 'string')
    if (bad.length) {
      sink.add(
        'math-unrenderable',
        pf('textMathUnrenderable', {
          count: String(bad.length),
          src: mathShown(bad[0].src),
          why: mathWhy(bad[0].why),
        }),
        {
          objectIds: [t.id],
          detail: { formulas: bad.map((e) => ({ src: e.src, why: mathWhy(e.why) })) },
          worse: bad.length,
        },
      )
    }
  }
}

/** 公式源码在文案里的样子：`$…$`，过长截断（与 Python 侧 `_math_shown` 同源） */
const mathShown = (src: string): string => {
  const one = src.replace(/\s+/g, ' ').trim()
  return `$${one.length > 40 ? one.slice(0, 40) + '…' : one}$`
}

/** 排不出的原因：折成单行、截到 80 字（与 Python 侧 `_math_why` 同源） */
const mathWhy = (why: string): string => {
  const one = String(why ?? '').replace(/\s+/g, ' ').trim()
  return one.length > 80 ? one.slice(0, 80) + '…' : one
}

/**
 * 元素的裁剪框（figure 分数、top-origin）；没有 / 读不懂回 null = 不裁。
 * 产生者只有 `engine/manifest._clip_bbox()` 一处；与 Python 侧 `_clip_rect` 同源。
 */
function clipRect(el: ManifestElement): [number, number, number, number] | null {
  const rect = el.clip_bbox
  if (!rect || rect.length !== 4) return null
  const cx = num(rect[0])
  const cy = num(rect[1])
  const cw = num(rect[2])
  const ch = num(rect[3])
  if (cx == null || cy == null || cw == null || ch == null) return null
  return [cx, cy, cw, ch]
}

/**
 * 一个元素**真画出来的那部分**（相对图幅的分数 `[x, y, w, h]`，y 向下）；不查超出图幅的角色 / 隐藏 / 不成形 /
 * 整个被裁掉 = null。`checkPanelClipping`（预检「元素超出图幅」）与排版拖边缩小后的「文字放不下」
 * （`lib/edgeShrinkFit`）共用这一份，判据只有一个出处。
 *
 * **判据的主语是「真画出来的那部分」，不是「数据到哪儿」。** manifest 的
 * bbox 对曲线 / 散点 / 填充这类元素是**未裁剪的整个数据范围**（离群点、显式
 * 收窄的 xlim 都会撑大它），而 matplotlib 在 `clip_bbox` 处把它切掉，框外一笔
 * 都不画。不折进来的话，一个 x=1e3 而 xlim=(0,1) 的离群散点会报出几万毫米的
 * 阻断级「超出图幅」，可图幅边界处根本没有任何本该显示的内容被切掉。
 * `clip_bbox` 缺席 = 不裁——`clip_on=False` 的文字 / 标注 / 图例正是如此，
 * 它们真的会画到图幅外，照旧要报。
 */
export function drawnFigureRect(el: ManifestElement): [number, number, number, number] | null {
  if (CLIP_SKIP_ROLES.has(el.role)) return null
  if (field(el, 'visible') === false) return null
  const bbox = el.bbox
  if (!bbox || bbox.length !== 4) return null
  let x = num(bbox[0])
  let y = num(bbox[1])
  let w = num(bbox[2])
  let h = num(bbox[3])
  if (x == null || y == null || w == null || h == null) return null
  const clipped = clipRect(el)
  if (clipped) {
    const [cx, cy, cw, ch] = clipped
    const x0 = Math.max(x, cx)
    const y0 = Math.max(y, cy)
    const x1 = Math.min(x + w, cx + cw)
    const y1 = Math.min(y + h, cy + ch)
    if (x1 <= x0 || y1 <= y0) return null // 整个被裁掉了，一笔墨都没画出来
    x = x0
    y = y0
    w = x1 - x0
    h = y1 - y0
  }
  return [x, y, w, h]
}

/** 一个元素最糟的那一边探出图幅多少（图自身 mm）；没有探出 = null。与 `engine/preflight.py::element_overflow` 同源 */
export function elementOverflow(el: ManifestElement, manifest: Manifest): { side: string; over: number } | null {
  const wMm = num(manifest.size_mm?.[0]) ?? 0
  const hMm = num(manifest.size_mm?.[1]) ?? 0
  if (wMm <= 0 || hMm <= 0) return null
  const drawn = drawnFigureRect(el)
  if (!drawn) return null
  const [x, y, w, h] = drawn
  // 四边各自探出多少；取最糟的一边，并列时取先出现的
  let side = 'left'
  let over = -x * wMm
  for (const [cand, amount] of [
    ['top', -y * hMm],
    ['right', (x + w - 1.0) * wMm],
    ['bottom', (y + h - 1.0) * hMm],
  ] as const) {
    if (amount > over) {
      side = cand
      over = amount
    }
  }
  return over > FIGURE_CLIP_EPS_MM ? { side, over: r2(over)! } : null
}

/**
 * 图内元素超出图幅——导出时超出的部分会被**静默**裁掉（审计 T14）。
 * 与 `engine/preflight.py::_check_panel_clipping` 逐条同源：bbox **先折进
 * `clip_bbox`**（matplotlib 真会画出来的那部分），再看四边超出 [0, 1] 折成图自身
 * mm 后大于容差就报，一个元素只报最糟的那一边。
 */
function checkPanelClipping(panel: PreflightPanelSpec, sink: Sink): void {
  const manifest = panel.manifest
  if (!manifest) return
  const pid = panel.id
  for (const el of manifest.elements) {
    const hit = elementOverflow(el, manifest)
    if (!hit) continue
    const { side, over } = hit
    sink.add('element-outside-figure', pf('elementOutsideFigure', { mm: g(over) }), {
      objectIds: [pid],
      gids: [el.gid],
      detail: { overflow_mm: over, side },
      worse: over,
    })
  }
}

/**
 * V-011：真实渲染几何上的干涉接进常规预检。判据只有 `lib/interference.ts`（`engine/interference.py`
 * 的逐行移植）；这里只把逐对结果折进 `Sink`，与 `engine/preflight.py::_check_panel_interference`
 * 逐条同源（golden `interference-*`）：文字重叠两段文字都是主语；压到别的子图的主语是那段文字
 * （被压的子图进 `detail.against`）；图例压数据的主语是图例，「确定」恒排在「风险」前面。
 * 文案不带 gid——问题行的主语已经是那个元素。
 */
function checkPanelInterference(panel: PreflightPanelSpec, profile: PublicationProfile, sink: Sink): void {
  const manifest = panel.manifest
  if (!manifest) return
  const pid = panel.id
  // 只把**会改变结果**的那几对交给 Sink：带来新主语、让某个主语或这一面板更糟的。其余各对在 Sink 里本来就是
  // 空操作（主语已在、排名不更大），跳过它们结论逐字不变——几十段文字压成一团时每对一次 add 是大头。
  // 与 `engine/preflight.py::_check_panel_interference` 同一规则
  const seen = new Map<string, Map<string, number>>()
  const top = new Map<string, number>()
  // 主语 g 的排名第一次出现或更糟 → 记下并回 true
  const bump = (cid: string, g: string, worse: number): boolean => {
    let mine = seen.get(cid)
    if (!mine) seen.set(cid, (mine = new Map()))
    const prev = mine.get(g)
    if (prev != null && !(worse > prev)) return false
    mine.set(g, worse)
    return true
  }
  const bumpTop = (cid: string, worse: number): boolean => {
    const t = top.get(cid)
    if (t != null && !(worse > t)) return false
    top.set(cid, worse)
    return true
  }
  // 文字重叠两段文字都是主语；压到别的子图只有那段文字（b 是被压的子图）。三项都要记，不能短路
  const keep = (cid: string, a: string, b: string, area: number): boolean => {
    const ha = bump(cid, a, area)
    const hb = cid === CHECK_TEXT_OVERLAP ? bump(cid, b, area) : false
    const ht = bumpTop(cid, area)
    return ha || hb || ht
  }
  for (const it of detectInterference(manifest, profile, pid, keep)) {
    const certain = !!it.detail.certain
    const count = Array.isArray(it.detail.targets) ? it.detail.targets.length : 0
    const isLegend = it.id === CHECK_LEGEND_OVER_DATA
    const rank = isLegend ? count + (certain ? CERTAIN_RANK : 0) : (num(it.detail.overlap_mm2) ?? 0)
    // 文字两类已经在 detect 里经 keep 问过（再问一遍会因「不更大」被挡掉）；图例每个一条，这里问
    if (isLegend) {
      const hg = bump(it.id, it.gids[0], rank)
      const ht = bumpTop(it.id, rank)
      if (!hg && !ht) continue
    }
    const detail = { ...it.detail }
    const { w, h } = it.message.params
    if (it.id === CHECK_TEXT_OVERLAP) {
      sink.add('text-overlap', pf('interferenceTextOverlap', { w, h }), {
        objectIds: [pid],
        gids: it.gids,
        detail,
        worse: rank,
      })
    } else if (it.id === CHECK_TEXT_OVER_AXES) {
      detail.against = it.gids.length > 1 ? it.gids[1] : ''
      sink.add('text-over-axes', pf('interferenceTextOverAxes', { w, h }), {
        objectIds: [pid],
        gids: it.gids.slice(0, 1),
        detail,
        worse: rank,
      })
    } else if (it.id === CHECK_LEGEND_OVER_DATA) {
      sink.add(
        'legend-over-data',
        pf(certain ? 'interferenceLegendOverData' : 'interferenceLegendOverDataRisk', { count }),
        {
          objectIds: [pid],
          gids: it.gids.slice(0, 1),
          detail,
          worse: rank,
        },
      )
    }
  }
}

/**
 * 画布文字（含序号）压住图内文字（ux31 第 8 条）：主语是**画布上文字对象的框**与**面板内由精确 manifest 给出的文字元素
 * 在页面上的框**。两个方向上都至少咬进 `CANVAS_TEXT_MIN_OVERLAP_MM` 才算（吸收文字对象框比字形大一圈的余量）。
 * 只有精确 manifest 才判（矢量、不是借来的、没旋转翻转）；落在这张面板上却判不了的文字，报 `canvas-text-not-verifiable`，不是通过。
 * 严格同源对：`engine/preflight.py` 的 `CANVAS_TEXT_MIN_OVERLAP_MM` / `CANVAS_TEXT_OVER_ROLES` / `_check_canvas_text_over_figure`。
 */
export const CANVAS_TEXT_MIN_OVERLAP_MM = 0.5
export const CANVAS_TEXT_OVER_ROLES = ['ticklabel', 'axis_label', 'legend_text', 'title', 'text']

type Rect4 = [number, number, number, number]

function rect4(v: unknown): Rect4 | null {
  if (!Array.isArray(v) || v.length !== 4) return null
  const out = v.map((x) => (typeof x === 'number' && Number.isFinite(x) ? x : Number.NaN))
  return out.some(Number.isNaN) ? null : (out as Rect4)
}

function overlapMm(a: Rect4, b: Rect4): [number, number] {
  const w = Math.min(a[0] + a[2], b[0] + b[2]) - Math.max(a[0], b[0])
  const h = Math.min(a[1] + a[3], b[1] + b[3]) - Math.max(a[1], b[1])
  return w > 0 && h > 0 ? [w, h] : [0, 0]
}

function panelTextBoxes(panel: PreflightPanelSpec): { gid: string; box: Rect4 }[] | null {
  if (panel.kind === 'raster' || panel.transformed || panel.manifest_borrowed || !panel.manifest) return null
  const visible = rect4(panel.rect_mm)
  const full = rect4(panel.figure_rect_mm) ?? visible
  if (!visible || !full || full[2] <= 0 || full[3] <= 0) return null
  const hidden = hiddenLegends(panel.manifest)
  const out: { gid: string; box: Rect4 }[] = []
  for (const el of panel.manifest.elements ?? []) {
    if (!CANVAS_TEXT_OVER_ROLES.includes(el.role) || !isDrawn(el, hidden)) continue
    const b = rect4(el.bbox)
    if (!b) continue
    const page: Rect4 = [full[0] + b[0] * full[2], full[1] + b[1] * full[3], b[2] * full[2], b[3] * full[3]]
    const x0 = Math.max(page[0], visible[0])
    const y0 = Math.max(page[1], visible[1])
    const x1 = Math.min(page[0] + page[2], visible[0] + visible[2])
    const y1 = Math.min(page[1] + page[3], visible[1] + visible[3])
    if (x1 > x0 && y1 > y0) out.push({ gid: String(el.gid ?? ''), box: [x0, y0, x1 - x0, y1 - y0] })
  }
  return out
}

function checkCanvasTextOverFigure(spec: PreflightSpec, sink: Sink): void {
  const texts: { id: string; r: Rect4 }[] = []
  for (const t of spec.texts) {
    const r = rect4(t.rect_mm)
    if (!t.hidden && r) texts.push({ id: t.id, r })
  }
  if (!texts.length) return
  for (const panel of spec.panels) {
    if (panel.hidden) continue
    const visible = rect4(panel.rect_mm)
    if (!visible) continue
    const near = texts.filter((t) => overlapMm(t.r, visible)[0] > 0)
    if (!near.length) continue
    const boxes = panelTextBoxes(panel)
    if (!boxes) {
      sink.add('canvas-text-not-verifiable', pf('canvasTextNotVerifiable'), {
        objectIds: [...near.map((t) => t.id), panel.id],
      })
      continue
    }
    for (const t of near) {
      for (const { gid, box } of boxes) {
        const [w, h] = overlapMm(t.r, box)
        if (w < CANVAS_TEXT_MIN_OVERLAP_MM || h < CANVAS_TEXT_MIN_OVERLAP_MM) continue
        // `Sink.record` 把 gids 与 objectIds[0] 配对，所以图内文字（有 gid）必须与**面板**成一条命中、
        // 画布文字（没有 gid）另成一条：两条都能在问题面板里点开、分别定位到各自的那一段（Codex #2709 P2）
        const message = pf('canvasTextOverFigureText', { w: pyFixed(w, 1), h: pyFixed(h, 1) })
        sink.add('canvas-text-over-figure-text', message, {
          objectIds: [panel.id],
          gids: [gid],
          detail: { overlap_mm2: r2(w * h), against: panel.id },
          worse: w * h,
        })
        sink.add('canvas-text-over-figure-text', message, { objectIds: [t.id], worse: w * h })
      }
    }
  }
}

/**
 * 各图字体不一致（ADR 0224 修订，#2902）：同一份排版里每张可判的面板有一个「正文字体」，两张以上不同就提示。
 * 面板的正文字体 = 画出来的文字元素（`FONT_CONSISTENCY_ROLES`）里按元素数取多数的实际族；R 图取字体字段的
 * `drawn_family`，matplotlib 取元素的 `face`（引擎解析出的实际族，`serif` 之类通用族名按真字体比），都没有才退回 `fontfamily`。严格同源对：`engine/preflight.py` 的 `_check_figure_font_consistency`。
 */
export const FONT_CONSISTENCY_ROLES = ['title', 'axis_label', 'ticks', 'ticklabel', 'legend_text', 'text']

/** 族名折叠键：小写、只留字母数字、去掉 PostScript 的 `psmt` 后缀（TimesNewRomanPSMT == Times New Roman）。同源：`_family_key` */
export function familyKey(name: string): string {
  const key = Array.from(name.toLowerCase())
    .filter((c) => /[\p{L}\p{N}]/u.test(c))
    .join('')
  return key.endsWith('psmt') && key.length > 4 ? key.slice(0, -4) : key
}

function panelBodyFont(panel: PreflightPanelSpec): { key: string; name: string } | null {
  if (panel.hidden || panel.kind === 'raster' || panel.manifest_borrowed || !panel.manifest) return null
  const hidden = hiddenLegends(panel.manifest)
  const counts = new Map<string, number>()
  const shown = new Map<string, string>()
  for (const el of panel.manifest.elements ?? []) {
    if (!FONT_CONSISTENCY_ROLES.includes(el.role) || !isDrawn(el, hidden)) continue
    const f = (el.editable ?? []).find((x) => x.prop === 'fontfamily') as
      | { value?: unknown; drawn_family?: unknown }
      | undefined
    if (!f) continue
    // 实际族优先级：R 的 drawn_family > 引擎解析出的真脸 face（manifest.font_faces）> 请求的族名 value。同源：`_panel_body_font`
    const face = (el as { face?: unknown }).face
    const family =
      typeof f.drawn_family === 'string' && f.drawn_family
        ? f.drawn_family
        : typeof face === 'string' && face
          ? face
          : f.value
    if (typeof family !== 'string' || !family.trim()) continue
    const key = familyKey(family)
    if (!key) continue
    counts.set(key, (counts.get(key) ?? 0) + 1)
    if (!shown.has(key)) shown.set(key, family)
  }
  if (!counts.size) return null
  const best = [...counts.keys()].sort((a, b) => counts.get(b)! - counts.get(a)! || (a < b ? -1 : a > b ? 1 : 0))[0]!
  return { key: best, name: shown.get(best)! }
}

function checkFigureFontConsistency(spec: PreflightSpec, sink: Sink): void {
  const fonts: { id: string; key: string; name: string }[] = []
  for (const panel of spec.panels) {
    const body = panelBodyFont(panel)
    if (body) fonts.push({ id: panel.id, ...body })
  }
  if (new Set(fonts.map((f) => f.key)).size < 2) return
  const names = [...new Set(fonts.map((f) => f.name))].sort()
  sink.add('figure-font-inconsistent', pf('figureFontInconsistent', { families: names.join('、') }), {
    objectIds: fonts.map((f) => f.id),
    detail: { families: names },
  })
}

function checkMissingManifest(panel: PreflightPanelSpec, sink: Sink): void {
  sink.add(
    'panel-text-not-verifiable',
    pf('panelTextNotVerifiable'),
    { objectIds: [panel.id] },
  )
}

/** 跑一遍预检（规范化输入 → 问题清单）。与 Python 的 `preflight.run` 一一对应。 */
export function runSpec(spec: PreflightSpec, profile: PublicationProfile): PreflightIssue[] {
  const sink = new Sink(profile)
  checkPage(spec, profile, sink)
  for (const panel of spec.panels) {
    if (panel.hidden) continue
    checkPanelState(panel, sink)
    if (panel.kind === 'raster') checkPanelRaster(panel, profile, sink)
    else if (!panel.manifest) checkMissingManifest(panel, sink)
    else {
      checkPanelFonts(panel, profile, sink)
      checkPanelAxes(panel, profile, sink)
      checkPanelClipping(panel, sink)
      checkPanelInterference(panel, profile, sink)
    }
  }
  checkTexts(spec, profile, sink)
  checkPanelLabels(spec, profile, sink)
  checkCanvasStrokes(spec, profile, sink)
  checkCanvasTextOverFigure(spec, sink)
  checkFigureFontConsistency(spec, sink)
  checkGeometry(spec, sink)
  return sink.result()
}

export interface PreflightSummary {
  errors: PreflightIssue[]
  warnings: PreflightIssue[]
  notVerifiable: PreflightIssue[]
  suggestions: PreflightIssue[]
  counts: Record<Severity, number>
  /** error 非空 = 默认阻止导出（用户可显式确认后强制导出） */
  blocking: boolean
}

export function summarize(issues: PreflightIssue[]): PreflightSummary {
  const pick = (s: Severity) => issues.filter((i) => i.severity === s)
  const errors = pick('error')
  const warnings = pick('warn')
  const notVerifiable = pick('not_verifiable')
  const suggestions = pick('suggestion')
  return {
    errors,
    warnings,
    notVerifiable,
    suggestions,
    counts: {
      error: errors.length,
      warn: warnings.length,
      not_verifiable: notVerifiable.length,
      suggestion: suggestions.length,
    },
    blocking: errors.length > 0,
  }
}

/* ------------------- 画布文档 → 规范化输入（前端专用） --------------------- */

/**
 * 面板的最终缩放比 = 摆放宽度 / 原生宽度。字号与线宽都按它折算成读者量到的 pt。
 * 旧实现只用一个 9pt 的估计值（`effectivePt`），只能给出「大概偏小」；
 * 有 manifest 之后每个 artist 的真实字号都在手里，判据从估计变成事实。
 */
export function panelScale(o: PanelObject): number {
  const full = panelFullSize(o)
  if (!o.nativeW) return 1
  return full.w / o.nativeW
}

/**
 * 这张图里**画出来的**文字最小的脚本字号（pt，未乘缩放）；没有 manifest / 没有字号 = null。
 * 与字号三条规则同一个迭代器（`fontElements`：隐藏的、被整体藏起来的图例条目不算）。
 * 缩放手势的胶囊用它起手取一次，再经 `scaledFontPt` 折算——不另写第二份「哪些字算数」的判据。
 */
export function drawnMinFontPt(manifest: Manifest | null | undefined): number | null {
  if (!manifest) return null
  let min: number | null = null
  for (const [, size] of fontElements(manifest, hiddenLegends(manifest))) {
    if (min == null || size < min) min = size
  }
  return min
}

/** 脚本字号 → 这张面板此刻读者量到的 pt（与预检同一个 `panelScale`） */
export function scaledFontPt(scriptPt: number, panel: PanelObject): number {
  return scriptPt * panelScale(panel)
}

/**
 * 面板的图类事实（ADR 0227）：用户确认的优先（`basis: 'user'`），否则取后端素材条目上自动识别的三类结论
 * （`basis: 'auto'`）；`unknown` / 没算完（条目上没有 `raster_kind`）都不写这个键。
 */
function rasterKindFact(
  o: PanelObject,
  assets: Record<string, PanelInfo>,
): Pick<PreflightPanelSpec, 'raster_kind'> {
  if (isRasterKind(o.rasterKind)) return { raster_kind: { status: o.rasterKind, basis: 'user' } }
  const auto = assets[o.fileId]?.raster_kind?.status
  return isRasterKind(auto) ? { raster_kind: { status: auto, basis: 'auto' } } : {}
}

/**
 * 一张面板 → 求值器的面板输入。画布范围（`buildSpec`）与原图范围（`buildOriginalSpec`）
 * **共用这一份**：两者只在「落位」与「缩放」上不同，面板自己的状态（缺失 / 过期 /
 * 渲染失败 / 未应用的 override）是同一件事，不许各写一份。
 */
/** 整张图（未裁剪）在页面上的矩形；`rect_mm` 是可见框，裁剪过的面板两者不同（`lib/elementGeom.panelFullRect`） */
function figureRectOnPage(o: PanelObject): [number, number, number, number] {
  const f = panelFullRect(o)
  return [f.x, f.y, f.w, f.h]
}

function panelSpec(
  o: PanelObject,
  assets: Record<string, PanelInfo>,
  render: { byKey: Record<string, PanelRender>; latest: Record<string, string> },
  rect_mm: [number, number, number, number],
  scale: number,
  scope: ExportRouteScope,
  formats: readonly string[],
  route?: ExportRoute | null,
  sources?: PanelSourceEvidence,
): PreflightPanelSpec {
  const r = panelRender(render, o)
  const verifiedChartSource = o.chart && o.chartSource !== undefined && exactPanelRender(render, o)
  const archived = needsFigureArchiveSource(o)
  const archiveKey = archived ? figureSnapshotSourceKey(o) : null
  const verifiedArchive = archiveKey !== null && sources?.figureSnapshots[archiveKey] === true
  const snapshotProvesOverrides = verifiedArchive && o.figureOrigin === undefined && hasFigureSnapshotPreview(o)
  const verifiedDisk = !o.chart && o.chartSource === undefined && sources?.originalSources[o.fileId]?.id === o.fileId
  // manifest 是借来的：自己那份还没画出（或没有 manifest），显示回退给了别的变体 / 面板的那份。
  // 与 unapplied_overrides 互补——后者在面板没有 override 时恒为 0（ADR 0017）
  const manifest_borrowed = !!r?.manifest && r.manifest !== render.byKey[renderKeyOf(o)]?.manifest
  return {
    id: o.id,
    name: o.name ?? o.fileId,
    // 预检的 kind 只区分「矢量 / 位图」，主语是**本次导出嵌入的产物**，不是文件后缀：
    // 带 override 且有脚本的 PNG 会被脚本重画成矢量，按 pdf 档判；runtime 面板由引擎
    // 出矢量 SVG，同样按 pdf 档（golden vectors 的枚举不为它扩张）。判据只在 exportRoute.ts
    kind: embedsDiskBitmap(o, assets, scope, formats, route) ? ('raster' as const) : ('pdf' as const),
    rect_mm,
    scale,
    manifest: r?.manifest ?? null,
    px_w: o.pxW ?? null,
    ...rasterKindFact(o, assets),
    // runtime 素材不在磁盘素材表里，这不是「缺失」——它的可用性由
    // stale/rerun 那套状态表达
    missing: archived ? !verifiedArchive
      : o.fileKind === 'runtime' ? false : !assets[o.fileId] && !verifiedChartSource && !verifiedDisk,
    stale: !!r?.stale,
    render_error: o.overrides.length > 0 && r?.status === 'error'
      ? (formatMessage(r.error) || 'error')
      : null,
    // 有 override 但引擎那边还没画出这一版：成图会与画布不一致。
    // 比的是完整请求身份（matchesRequestIdentity）：chart / chartSource / figureOrigin /
    // renderProfile 都参与，裸比 overrides 会把已画好的 chart 面板永远报成未应用
    //
    // 例外：存档配对**已被后端验证**且证明的正是面板此刻的整张 overrides（1.0.0 真机：全部添加 + 一键排版
    // 后退出重开，渲染态是空的，`lastPatches` 缺席，5 条「修改还没应用」不消）。存档预览端点要求
    // 引用的 patchHash == hash(面板当前 overrides)，对不上就 422；`verifiedArchive` 的键又含 overrides 内容，
    // 改一下就换键、证据落空、回到照报。所以「画布显示的存档图」本来就是带这些修改画的，
    // 重开不自动执行脚本（ADR 0013 §6），也就不存在要等的渲染。figureOrigin 面板不适用：它验的是
    // 历史执行输入（origin.patches），不是当前整张 overrides。
    unapplied_overrides:
      o.overrides.length > 0 && !matchesRequestIdentity(o, r?.lastPatches) && !snapshotProvesOverrides
        ? o.overrides.length
        : 0,
    // 只在为真时写键：旧输入 / golden 形状不变
    ...(manifest_borrowed ? { manifest_borrowed } : {}),
    // 裁剪过才写整图矩形（缺席 = 与 rect_mm 相同，既有 golden 形状不变）；旋转 / 翻转写 transformed
    ...(o.crop ? { figure_rect_mm: figureRectOnPage(o) } : {}),
    ...(panelRotation(o) !== 0 || o.flipH || o.flipV ? { transformed: true as const } : {}),
    hidden: !!o.hidden,
  }
}

/**
 * 一段标注文字里**已知排不出来**的公式（缓存里 `ok: false`）。还在排 / 没问过的不算——
 * 「还不知道」与「排不出」是两个答案。读缓存会顺手把没问过的排进下一次请求，
 * 结果回来时 `subscribeMath` 通知问题面板重算（`validationStore.startValidation`）。
 * 键与 `MathFormula` 画公式时用的同一个：(生效族, 源码)。
 */
export function mathErrorsOf(
  o: TextObject,
): { src: string; why: string }[] | undefined {
  if (o.textFormat !== 'latex' || o.hidden) return undefined
  const family = effectiveCanvasFamily(o)
  const seen = new Set<string>()
  const out: { src: string; why: string }[] = []
  for (const run of parseRuns(o.text, o.textFormat)) {
    if (!run.math || seen.has(run.text)) continue
    seen.add(run.text)
    const box = mathBoxOf(run.text, family)
    if (box && !box.ok) out.push({ src: run.text, why: box.error ?? '' })
  }
  return out.length ? out : undefined
}

/** 原图字体用不了的原因 → 文案 key（↔ `engine/preflight.py` 的 `_SOURCE_FONT_MESSAGES`，逐项相同） */
export const SOURCE_FONT_MESSAGES: Record<string, string> = {
  not_found: 'textSourceFontNotFound',
  embedding_restricted: 'textSourceFontEmbeddingRestricted',
  too_large: 'textSourceFontTooLarge',
  unsupported_format: 'textSourceFontUnsupportedFormat',
  unreadable: 'textSourceFontUnreadable',
  invalid: 'textSourceFontInvalid',
  unsupported: 'textSourceFontUnsupported',
}

/**
 * 一段标注文字的原图字体此刻在本机用不了吗（ADR 0164）。`ok` 与「还没问到」都不算——「还不知道」与
 * 「用不了」是两个答案；状态到达时 `subscribeSourceFonts` 通知问题面板重算。
 */
export function sourceFontMissingOf(o: TextObject): { family: string; reason: string } | undefined {
  if (o.hidden || !isSourceFont(o.sourceFont)) return undefined
  const state = sourceFontState(o.sourceFont, o.sourceFont)
  return state === 'ok' || state === 'unknown'
    ? undefined
    : { family: o.sourceFont.family, reason: state }
}

/** 原图字体此刻可用（状态 `ok`）：这段文字实际由本机用户脸排。 */
export function sourceFontInUse(o: TextObject): true | undefined {
  return isSourceFont(o.sourceFont) && sourceFontState(o.sourceFont, o.sourceFont) === 'ok'
    ? true
    : undefined
}

export function buildSpec(
  doc: FigureDocument,
  assets: Record<string, PanelInfo>,
  render: { byKey: Record<string, PanelRender>; latest: Record<string, string> },
  sources?: PanelSourceEvidence,
): PreflightSpec {
  /**
   * 对象在页面上**真正占的**轴对齐包围盒。
   *
   * `x/y/w/h` 是**未旋转**的框；文字/箭头/形状可以带任意角度 `rotationDeg`
   * （绕包围盒中心，与导出时 RenderCore `Group.transform` 的旋转同一约定）。
   * 直接拿未旋转的框去判出血、页边距与重叠，一条细长标注贴着页边旋转 45°
   * 时会「通过」预检，导出的几何却已经被裁掉；重叠也会同时出现漏报与误报。
   * 面板不带 `rotationDeg`（它用的是 90° 档的 `rotation`，w/h 已经互换过），
   * 所以这里只对有这个字段的对象生效。
   */
  const rect = (o: CanvasObject): [number, number, number, number] => {
    const deg = (o as { rotationDeg?: number }).rotationDeg ?? 0
    if (!deg) return [o.x, o.y, o.w, o.h]
    const rad = (deg * Math.PI) / 180
    const c = Math.abs(Math.cos(rad))
    const sn = Math.abs(Math.sin(rad))
    const w = o.w * c + o.h * sn
    const h = o.w * sn + o.h * c
    return [o.x + (o.w - w) / 2, o.y + (o.h - h) / 2, w, h]
  }
  const panels: PreflightPanelSpec[] = doc.objects
    .filter((o): o is PanelObject => o.type === 'panel')
    .map((o) => panelSpec(o, assets, render, rect(o), panelScale(o), 'canvas', [], undefined, sources))
  return {
    page: { w_mm: doc.page.w, h_mm: doc.page.h, margin_mm: doc.page.margin ?? 0 },
    panels,
    texts: doc.objects
      .filter((o) => o.type === 'text')
      .map((o) => ({
        id: o.id,
        text: o.type === 'text' ? o.text : '',
        size_pt: o.type === 'text' ? o.sizePt : 0,
        bold: o.type === 'text' ? o.bold : false,
        // 生效族，不是文档里存的那个（没设过时存的是 undefined）。缺省值
        // 只有 `lib/typography` 一处，这里不写第二个。
        font_family: o.type === 'text' ? effectiveCanvasFamily(o) : '',
        interpretation: o.type === 'text' ? o.interpretation : undefined,
        text_format: o.type === 'text' ? o.textFormat : undefined,
        math_errors: o.type === 'text' ? mathErrorsOf(o) : undefined,
        source_font_missing: o.type === 'text' ? sourceFontMissingOf(o) : undefined,
        source_font_in_use: o.type === 'text' ? sourceFontInUse(o) : undefined,
        rect_mm: rect(o),
        hidden: !!o.hidden,
      })),
    objects: doc.objects.map((o) => {
      const strokePt = canvasStrokePt(o)
      return {
        id: o.id,
        type: o.type,
        rect_mm: rect(o),
        hidden: !!o.hidden,
        ...(strokePt != null ? { stroke_pt: strokePt } : {}),
      }
    }),
  }
}

/**
 * **按原图导出**时那份产物的 spec：页面 = 这张图的图幅、margin 0、面板铺满、**scale = 1**。
 *
 * 原图导出不带画布上的缩放（ADR 0028：只进 `spec.ignored`；裁剪 / 旋转 / 翻转 / 透明度自 §6 起套用），
 * 读者量到的就是脚本里写的那个字号。拿画布那份 spec（`scale = panelScale()`）去判原图，
 * 160 mm 的图在画布上缩到 80 mm 时，8 pt 的刻度会被报成 4 pt 的阻断——而导出的文件里
 * 它仍是 8 pt。位图 PPI 同理：按图幅算，不按画布上的摆放宽度。
 *
 * 与后端 MCP 那条入口 `engine/preflight.py` 的 `spec_from_manifest()`（页面 = figure 自己、
 * scale 1）同一口径；求值器仍是同一个 `runSpec()`，这里只换输入。
 */
export function buildOriginalSpec(
  panel: PanelObject,
  assets: Record<string, PanelInfo>,
  render: { byKey: Record<string, PanelRender>; latest: Record<string, string> },
  size: { widthMm: number; heightMm: number },
  /** 本次所选格式用于匹配后端 route。勾选 EPS 仍须按用户选择的原位图预检。 */
  formats: readonly string[],
  route?: ExportRoute | null,
  /** 单图画布留白（ADR 0161，导出 mm）：页面 = 图幅 + 留白、图落在 (左, 上)——栏宽等页面规则按导出的页面判 */
  pad?: FramePad | null,
  sources?: PanelSourceEvidence,
): PreflightSpec {
  const p = pad ?? { l: 0, t: 0, r: 0, b: 0 }
  // 图在导出页面上的框 = 图幅 × 裁剪（转 90° 对调），裁剪 / 旋转 / 翻转随图一起套用（所见即所得，ADR 0028 §6）；
  // 判的是交付的那一页：面板按导出页坐标摆（scale 1），整图矩形 / transformed 由 panelSpec 照画布那样算
  const box = originalExportBox(panel, size)
  const rect_mm: [number, number, number, number] = [p.l, p.t, box.w, box.h]
  const placed: PanelObject = { ...panel, x: p.l, y: p.t, w: box.w, h: box.h }
  return {
    page: {
      w_mm: box.w + p.l + p.r,
      h_mm: box.h + p.t + p.b,
      margin_mm: 0,
      figure: { id: panel.id, w_mm: box.w + p.l + p.r, h_mm: box.h + p.t + p.b },
    },
    panels: [panelSpec(placed, assets, render, rect_mm, 1, 'original', formats, route, sources)],
    texts: [],
    objects: [{ id: panel.id, type: panel.type, rect_mm, hidden: !!panel.hidden }],
  }
}

/**
 * 导出前检查：把「导出去了才发现」的问题在点导出前列出来。
 * 全部纯计算——doc + 素材表 + 渲染状态 + profile 进，问题清单出；
 * 每条带 objectIds，配合 revealObjects 一键定位。
 */
export function runPreflight(
  doc: FigureDocument,
  assets: Record<string, PanelInfo>,
  /** 渲染态按「文件 + 变体」分键：取某个面板的那一份必须带上面板本身 */
  render: { byKey: Record<string, PanelRender>; latest: Record<string, string> },
  profile: PublicationProfile,
): PreflightIssue[] {
  return runSpec(buildSpec(doc, assets, render), profile)
}

/** proof report 的载荷（随导出落盘，作为投稿留档） */
export function buildProofPayload(
  doc: FigureDocument,
  assets: Record<string, PanelInfo>,
  issues: PreflightIssue[],
  settings: {
    dpi: number
    formats: string[]
    stem: string
    /**
     * 按原图导出时的那张图与它的图幅（mm）。给了就不写画布：`page_mm` 是
     * 产物的页面（= 图幅，margin 0，与 MCP 那条入口 `_proof_bytes` 同一口径），
     * `objects` 只有这张图、铺满那一页——画布的页面与 x/y/w/h 不进原图导出
     * （ADR 0031 §original，QA FLAG-B1）。交的是**那张图本身**而不是 id：
     * 它可能不在 `doc`（当前画布）上（Codex 评审 #596 P2）。
     */
    original?: { panel: PanelObject; widthMm: number; heightMm: number }
  },
  profile: PublicationProfile,
  /**
   * 用户按下的那次显式确认。
   *
   * `checkFailed` / `acknowledgedCheckFailed` 是**独立的一档**：检查根本没跑成
   * 而用户确认了继续，与"干干净净跑过一遍"在报告里必须分得出来——只看
   * `forced`（有 error 才为真）与 `acknowledged`（要有规则码才非空）的话，
   * 那两种情形长得一模一样，而确认框上写着这次确认会被记进报告
   * （PR #214 第三轮评审）。
   */
  forced?: {
    forced: boolean
    acknowledged: string[]
    checkFailed?: boolean
    acknowledgedCheckFailed?: boolean
  },
) {
  const sum = summarize(issues)
  const orig = settings.original
  const round2 = (v: number) => Math.round(v * 100) / 100
  const pageMm = orig
    ? { w: orig.widthMm, h: orig.heightMm, margin: 0 }
    : { w: doc.page.w, h: doc.page.h, margin: doc.page.margin ?? 0 }
  const rectOf = (o: FigureDocument['objects'][number]) =>
    (orig ? [0, 0, orig.widthMm, orig.heightMm] : [o.x, o.y, o.w, o.h]).map(round2)
  const reported = orig
    ? [orig.panel]
    : doc.objects.filter((o) => !o.hidden)
  return {
    kind: PROOF_KIND,
    version: 2,
    stem: settings.stem,
    profile: profileStamp(profile),
    page_mm: pageMm,
    dpi: settings.dpi,
    formats: settings.formats,
    checks: issues.map((i) => ({
      id: i.id,
      severity: i.severity,
      // 留档写的是**当前语言的成文**（人要读），机器可读的身份是 id。
      text: issueText(i),
      count: i.objectIds.length,
      object_ids: i.objectIds,
      gids: i.gids,
      detail: i.detail,
    })),
    check_counts: sum.counts,
    // not_verifiable 单独留档：那是「我们查不了，人得自己看」，不能和 warn 混在一起
    not_verifiable: sum.notVerifiable.map((i) => ({
      id: i.id,
      text: issueText(i),
      object_ids: i.objectIds,
    })),
    forced: forced?.forced ?? false,
    acknowledged: forced?.acknowledged ?? [],
    // 「查不了」与「没问题」是两个答案，留档里同样不许压扁（T-54）
    check_failed: forced?.checkFailed ?? false,
    acknowledged_check_failed: forced?.acknowledgedCheckFailed ?? false,
    objects: reported.map((o) =>
        o.type === 'panel'
          ? {
              type: o.type,
              name: o.name ?? o.fileId,
              file: o.fileId,
              mtime: assets[o.fileId]?.mtime ?? null,
              script: o.script ?? null,
              overrides: o.overrides.length,
              rect_mm: rectOf(o),
            }
          : {
              type: o.type,
              name: undefined,
              rect_mm: rectOf(o),
            },
    ),
  }
}
