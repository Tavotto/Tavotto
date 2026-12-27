/**
 * 一键排版的两个选项（ADR 0199 §一）：目标宽度、子图间距、「同时按规范修文字和线条」、排列（列数）与画布（保持 / 跟着内容）。记在本机（每个人手感不同），**不进 .tavotto 文档**。
 * 工具条的小下拉与命令面板共用这一处：两个入口跑出来的是同一份选择。读写都包 try/catch（隐私窗口 / 存储被禁时
 * 退回默认值，功能照常）。
 */
/** auto = 由引擎按规范、原图和读图所需空间选宽。独立的简单图优先试单栏。 */
export const QUICK_LAYOUT_TARGETS = ['auto', 'single', 'double', 'page'] as const
export type QuickLayoutTarget = (typeof QUICK_LAYOUT_TARGETS)[number]

export const QUICK_LAYOUT_GAPS = [2, 3, 4] as const

export const DEFAULT_QUICK_LAYOUT_TARGET: QuickLayoutTarget = 'auto'
export const DEFAULT_QUICK_LAYOUT_GAP = 3

/** 排列：按图的位置认阅读顺序，再按可见细节分配空间（null），或固定列数 */
export const QUICK_LAYOUT_COLUMNS = [null, 1, 2, 3] as const
export type QuickLayoutColumns = (typeof QUICK_LAYOUT_COLUMNS)[number]

/** 画布：自动 = 用户定过画布大小就保持、否则跟着内容 */
export const QUICK_LAYOUT_CANVAS_CHOICES = ['auto', 'keep', 'fit'] as const
export type QuickLayoutCanvasChoice = (typeof QUICK_LAYOUT_CANVAS_CHOICES)[number]
export type QuickLayoutCanvasMode = 'keep' | 'fit'

/**
 * 「自动」落到哪一档：用户自己定过这张画布的大小（`page.userSized`）= 保持；没定过（含老文档没有这个字段）= 跟着内容。
 * 显式选了保持 / 跟着内容就照选的。
 */
export function resolveCanvasMode(choice: QuickLayoutCanvasChoice, userSized: boolean | undefined): QuickLayoutCanvasMode {
  if (choice === 'keep' || choice === 'fit') return choice
  return userSized ? 'keep' : 'fit'
}

const KEY = 'tavotto.quickLayout'
/** 2：宽度多了「自动」。没有版本号的旧记录里 `double` 只是当时的默认值，不算用户选过 */
const VERSION = 2

export interface QuickLayoutPrefs {
  target: QuickLayoutTarget
  gapMm: number
  /** 排版时顺手把文字和线条按当前规范修好（默认开；缺 / 坏 = 开） */
  fixSpec: boolean
  /** 多图按规范修正时，缩小明显偏大的坐标字号。关闭规范修正不清除偏好。 */
  matchAxisText: boolean
  /** 排列：null = 按内容和位置 */
  columns: QuickLayoutColumns
  canvas: QuickLayoutCanvasChoice
}

export function readQuickLayoutPrefs(): QuickLayoutPrefs {
  const out: QuickLayoutPrefs = { target: DEFAULT_QUICK_LAYOUT_TARGET, gapMm: DEFAULT_QUICK_LAYOUT_GAP, fixSpec: true, matchAxisText: true, columns: null, canvas: 'auto' }
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) ?? 'null') as (Partial<QuickLayoutPrefs> & { v?: number }) | null
    if (raw && raw.v === undefined && raw.target === 'double') delete raw.target
    if (raw && (QUICK_LAYOUT_TARGETS as readonly unknown[]).includes(raw.target)) out.target = raw.target as QuickLayoutTarget
    if (raw && (QUICK_LAYOUT_GAPS as readonly unknown[]).includes(raw.gapMm)) out.gapMm = raw.gapMm as number
    if (raw && typeof raw.fixSpec === 'boolean') out.fixSpec = raw.fixSpec
    if (raw && typeof raw.matchAxisText === 'boolean') out.matchAxisText = raw.matchAxisText
    if (raw && (QUICK_LAYOUT_COLUMNS as readonly unknown[]).includes(raw.columns)) out.columns = raw.columns as QuickLayoutColumns
    if (raw && (QUICK_LAYOUT_CANVAS_CHOICES as readonly unknown[]).includes(raw.canvas)) out.canvas = raw.canvas as QuickLayoutCanvasChoice
  } catch {
    /* 没有存储 / 内容坏了：用默认值 */
  }
  return out
}

export function writeQuickLayoutPrefs(prefs: QuickLayoutPrefs): void {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...prefs, v: VERSION }))
  } catch {
    /* 写不进去也不影响这一次排版 */
  }
}
