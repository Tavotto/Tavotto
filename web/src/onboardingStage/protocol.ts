/**
 * 新手引导舞台的消息协议（ADR 0229 §2）：外层引导（`StoryOnboarding` 的舞台画框）与舞台 iframe（`/?stage=1`）之间
 * 只经 `postMessage` 说话，两侧共用这一个模块里的类型与校验——一侧加字段另一侧当场类型报错，不会各写一份对不上。
 *
 * 方向与种类：
 * - 外层 → 舞台：`StageCommand`（这一刻是哪个时刻、预览哪一张、压淡哪块、指示落在哪……，每次整份发）；
 * - 舞台 → 外层：`ready`（第一帧画好）、`settled`（这一刻已放好）、`rects`（镜头要用的几块的真实矩形）、`progress`（用户亲手
 *   操作 / 导出的进展）。
 *
 * 收消息一律先验来源再验形状：来源必须与本页**同源**、且是预期的那一扇窗（外层只认自己那个 iframe，舞台只认自己的上级窗口）；
 * 形状不对的消息直接丢掉，不抛、不半截使用。本模块不 import 任何应用模块（舞台入口在隔离层装好之前就会用到它）。
 */

export const STAGE_COMMAND = 'tavotto-stage'
export const STAGE_READY = 'tavotto-stage-ready'
export const STAGE_SETTLED = 'tavotto-stage-settled'
export const STAGE_RECTS = 'tavotto-stage-rects'
export const STAGE_PROGRESS = 'tavotto-stage-progress'
export const STAGE_COPIES = 'tavotto-stage-copies'

/** 舞台的时刻：快照里抓下的真工作台某一刻（`0` 空项目、`A` 读数据、`B` 备选图、`C`–`E` 数据路精修、`S0`–`S3` 脚本路、`G` / `I` / `J` 导出） */
export type Moment = '0' | 'A' | 'B' | 'C' | 'D' | 'E' | 'G' | 'I' | 'J' | 'S0' | 'S1' | 'S2' | 'S3'
export const MOMENTS: readonly Moment[] = ['0', 'A', 'B', 'C', 'D', 'E', 'G', 'I', 'J', 'S0', 'S1', 'S2', 'S3']

export type StageFocus = 'none' | 'rail-data' | 'rail-assets' | 'main' | 'canvas' | 'dialog'
export const STAGE_FOCI: readonly StageFocus[] = ['none', 'rail-data', 'rail-assets', 'main', 'canvas', 'dialog']

export type StageTarget =
  | 'rail-data'
  | 'rail-assets'
  | 'drawer-file'
  | 'candidate'
  | 'create'
  | 'content'
  | 'prep-run'
  | 'legend-0'
  | 'legend-1'
  | 'export-run'
  | 'tool-text'
  | 'tool-select'
  | 'export-button'
  | 'figure'
  | 'text-field'
  | 'ylabel'
  | 'legend'
  | null
export const STAGE_TARGETS: readonly Exclude<StageTarget, null>[] = [
  'rail-data',
  'rail-assets',
  'drawer-file',
  'candidate',
  'create',
  'content',
  'prep-run',
  'legend-0',
  'legend-1',
  'export-run',
  'tool-text',
  'tool-select',
  'export-button',
  'figure',
  'text-field',
  'ylabel',
  'legend',
]

/** 随包示例模板（与后端 `engine/onboardingstage.TEMPLATES` 同一个闭集） */
export type StageTemplate = 'line_band' | 'scatter_fit' | 'points_mean' | 'box_points' | 'script'
export const STAGE_TEMPLATES: readonly StageTemplate[] = ['line_band', 'scatter_fit', 'points_mean', 'box_points', 'script']

/**
 * 界面语言（与 `@/i18n` 的 `SUPPORTED_LOCALES` 同一个闭集，`protocol.test.ts` 核两边一致；本模块不 import 应用模块，所以在这里写一份）
 */
export type StageLocale =
  | 'zh-CN'
  | 'en-US'
  | 'ja-JP'
  | 'ko-KR'
  | 'zh-TW'
  | 'es-ES'
  | 'fr-FR'
  | 'de-DE'
  | 'pt-BR'
  | 'ru-RU'
  | 'it-IT'
export const STAGE_LOCALES: readonly StageLocale[] = [
  'zh-CN',
  'en-US',
  'ja-JP',
  'ko-KR',
  'zh-TW',
  'es-ES',
  'fr-FR',
  'de-DE',
  'pt-BR',
  'ru-RU',
  'it-IT',
]

/**
 * 舞台一开始用哪种语言：外层把它放进 iframe 地址（`/?stage=1&locale=en-US`），舞台在挂任何界面之前就定下，
 * 首条命令（带 `locale`）到达之前也不会先画一帧别的语言。不认识 / 没给 → 命令里的缺省值（之后的命令照常可以再换）。
 * 只读地址，不读存储里的语言偏好（隔离层下那是内存副本）。
 */
const IDLE_LOCALE: StageLocale = 'zh-CN'
export function initialLocaleOf(search: string): StageLocale {
  const v = new URLSearchParams(search).get('locale')
  return (STAGE_LOCALES as readonly string[]).includes(v ?? '') ? (v as StageLocale) : IDLE_LOCALE
}

export interface StageCommand {
  type: typeof STAGE_COMMAND
  moment: Moment
  /** 预览哪一种画法（title_code）；null = 产品默认（推荐的第一张） */
  preview: string | null
  /** 出图之后各站取哪一份快照：`<画法>-<精修写法>` 或 `script-<精修写法>` */
  story: string | null
  focus: StageFocus
  target: StageTarget
  pressing: boolean
  /** 精修那一站镜头左边落在哪（虚拟坐标）：画布上那张图要平移进这条线右边 */
  refineLeft: number | null
  /** 这一刻用户能不能亲手在舞台里操作（只有精修那一站） */
  interactive: boolean
  /** 「重来」：数字一变，就把这一刻的快照重新放回去 */
  reset: number
  /** 接引擎：随包示例的哪一份模板；null = 不接，只放快照 */
  live: StageTemplate | null
  /**
   * 提前备好：下一站（精修）多半要接引擎的那份模板。舞台在后台先把副本开好、后端顺手预热（不换画面、不接引擎出口），
   * 真到 `live` 是同一份模板时直接用它，进精修站时已经就绪。null = 不备
   */
  warm: StageTemplate | null
  /** 外层连接状态的指纹：一变就重读能力表 */
  capsRev: string
  /** 助手那一站起：右栏按用户此刻真的 AI 连接状态显示（只读） */
  realCaps: boolean
  /** 收尾 */
  finale: boolean
  /**
   * 外层此刻的界面语言：舞台按它切语言（不写偏好），与外层始终同一门语言。舞台不自己读语言偏好——隔离层下它读到的是开局复制的
   * 内存副本，外层的语言若来自桌面壳的 `?lang=` / 系统语言、或引导途中被换过，两边会对不上
   */
  locale: StageLocale
}

export type StageLiveState = 'off' | 'opening' | 'ready' | 'failed'

export interface Box {
  x: number
  y: number
  w: number
  h: number
}
export const RECT_KEYS = [
  'railData',
  'drawerFile',
  'candidates',
  'create',
  'main',
  'work',
  'panel',
  'inspector',
  'content',
  'toolbar',
  'crumbs',
  'dialog',
  'dialogSide',
  'prep',
  'preview',
  // 指示圈此刻圈着的那个真控件（圈露出来之后才报）：外面在画框上盖一块同位置的透明按钮，点它 = 点左边主按钮
  'target',
] as const
export type RectKey = (typeof RECT_KEYS)[number]
/** 镜头要用到的几块在舞台视口里的位置（虚拟坐标，未缩放） */
export type StageRects = Partial<Record<RectKey, Box>>

export interface StageReady {
  type: typeof STAGE_READY
}
export interface StageSettled {
  type: typeof STAGE_SETTLED
  moment: Moment
  /**
   * `false` = 收回这一刻的落定：舞台刚换图源（钉住那一帧刚建好），外层此前收到的「放好了」不再算数，等舞台摆好之后再报一次。
   * 外层在遮着舞台等落定时据此多等；没有这个字段 / 为 `true` 就是普通的落定
   */
  settled?: boolean
}
export interface StageRectsMessage {
  type: typeof STAGE_RECTS
  rects: StageRects
}
/** 舞台报给外面的进展（变了才报）：外面据此换左边那句话、决定主按钮能不能按 */
export interface StageProgress {
  type: typeof STAGE_PROGRESS
  tool: string
  /** 画布上每段文字此刻的内容（用户看到的那串字） */
  texts: { id: string; text: string }[]
  live: StageLiveState
  /** 舞台此刻用着的那份示例副本的短 id（后端开副本时给的；没接引擎 = null）：外层离开引导 / 换了新副本时据此关掉旧的 */
  copy: string | null
  render: { status: string; error: boolean; rev: number } | null
  selected: string[]
  issues: { rule: string; gid: string | null }[]
  /** 图上纵轴标题此刻的覆盖值（没改过 = null） */
  ylabel: string | null
  legendMoved: boolean
  exported: boolean
  elementEdit: boolean
  /** 真检查是不是已经对最新一次画好的图跑过了 */
  checked: boolean
}
/**
 * 舞台此刻开着的全部示例副本（短 id）：提前备好的（出图 / 打开站）与正接着引擎的都算，开好一份、关掉一份都重报一次。
 * 外层离开引导 / 页面卸载时据此关掉它们——提前备好、还没进精修站的那份也不漏（#2556 Codex P2）
 */
export interface StageCopies {
  type: typeof STAGE_COPIES
  copies: string[]
}
/** 一次最多报这么多份（后端同时开着的上限是 4，留余量） */
export const STAGE_COPIES_MAX = 8
export type StageMessage = StageReady | StageSettled | StageRectsMessage | StageProgress | StageCopies

// ------------------------------------------------------------------ 形状校验
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)
const isStr = (v: unknown): v is string => typeof v === 'string'
const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)
const isBool = (v: unknown): v is boolean => typeof v === 'boolean'
const oneOf = <T>(list: readonly T[], v: unknown): v is T => list.includes(v as T)
const strOrNull = (v: unknown): v is string | null => v === null || isStr(v)

export function isStageCommand(d: unknown): d is StageCommand {
  return (
    isObj(d) &&
    d.type === STAGE_COMMAND &&
    oneOf(MOMENTS, d.moment) &&
    strOrNull(d.preview) &&
    strOrNull(d.story) &&
    oneOf(STAGE_FOCI, d.focus) &&
    (d.target === null || oneOf(STAGE_TARGETS, d.target)) &&
    isBool(d.pressing) &&
    (d.refineLeft === null || isNum(d.refineLeft)) &&
    isBool(d.interactive) &&
    isNum(d.reset) &&
    (d.live === null || oneOf(STAGE_TEMPLATES, d.live)) &&
    (d.warm === null || oneOf(STAGE_TEMPLATES, d.warm)) &&
    isStr(d.capsRev) &&
    isBool(d.realCaps) &&
    isBool(d.finale) &&
    oneOf(STAGE_LOCALES, d.locale)
  )
}

const isBox = (v: unknown): v is Box => isObj(v) && isNum(v.x) && isNum(v.y) && isNum(v.w) && isNum(v.h)

export function isStageMessage(d: unknown): d is StageMessage {
  if (!isObj(d)) return false
  switch (d.type) {
    case STAGE_READY:
      return true
    case STAGE_SETTLED:
      return oneOf(MOMENTS, d.moment) && (d.settled === undefined || typeof d.settled === 'boolean')
    case STAGE_RECTS:
      return isObj(d.rects) && Object.entries(d.rects).every(([k, v]) => oneOf(RECT_KEYS, k) && isBox(v))
    case STAGE_COPIES:
      return Array.isArray(d.copies) && d.copies.length <= STAGE_COPIES_MAX && d.copies.every(isStr)
    case STAGE_PROGRESS:
      return (
        isStr(d.tool) &&
        Array.isArray(d.texts) &&
        oneOf(['off', 'opening', 'ready', 'failed'], d.live) &&
        (d.render === null || isObj(d.render)) &&
        Array.isArray(d.selected) &&
        Array.isArray(d.issues) &&
        strOrNull(d.ylabel) &&
        strOrNull(d.copy) &&
        isBool(d.legendMoved) &&
        isBool(d.exported) &&
        isBool(d.elementEdit) &&
        isBool(d.checked)
      )
    default:
      return false
  }
}

// ------------------------------------------------------------------ 收发
/** 舞台收外层的命令：同源、且来自本页的上级窗口，形状对才收 */
export function commandFrom(ev: MessageEvent, origin = window.location.origin, parent: Window = window.parent): StageCommand | null {
  if (ev.origin !== origin || ev.source !== parent || parent === window) return null
  return isStageCommand(ev.data) ? ev.data : null
}

/** 外层收舞台的消息：同源、且来自自己那一扇 iframe，形状对才收 */
export function messageFrom(ev: MessageEvent, frame: Window | null | undefined, origin = window.location.origin): StageMessage | null {
  if (!frame || ev.origin !== origin || ev.source !== frame) return null
  return isStageMessage(ev.data) ? ev.data : null
}

/** 舞台向外层报：只发给同源的上级窗口（顶层打开时没有上级，什么都不发） */
export function postToParent(msg: StageMessage): void {
  if (window.parent === window) return
  window.parent.postMessage(msg, window.location.origin)
}

/** 外层向舞台发命令：只发给同源 */
export function postToStage(frame: Window | null | undefined, cmd: StageCommand): void {
  frame?.postMessage(cmd, window.location.origin)
}

/** 舞台第一帧之前用的空命令（等外层的第一条命令才开始放快照） */
export const IDLE_COMMAND: StageCommand = {
  type: STAGE_COMMAND,
  moment: '0',
  preview: null,
  story: null,
  focus: 'none',
  target: null,
  pressing: false,
  refineLeft: null,
  interactive: false,
  reset: 0,
  live: null,
  warm: null,
  capsRev: '',
  realCaps: false,
  finale: false,
  // 第一条真命令到来之前的占位：舞台启动时按它初始化（与 i18n 的默认语言相同），外层的第一条命令随即换成外层的语言
  locale: IDLE_LOCALE,
}
