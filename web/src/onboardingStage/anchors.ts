/**
 * 舞台认真组件用的锚点（指示圈落点、像用户那样点的几颗真按钮、进度判据）：**一律是产品组件上的 `data-*` 属性**，
 * 不认界面文字——舞台跟外层同一门语言（`StageCommand.locale`），英文界面下按中文原文找按钮会全部落空。
 *
 * 只放选择器与按选择器找元素的小函数（不 import 应用模块、不改任何状态），`StageApp` 与测试共用这一份。
 * 每个锚点都由 `selectors.test.ts` 对着产品源码核一遍（改名就红），由 `anchors.test.tsx` 在中英两种语言下对着真组件各找一遍。
 */
import type { StageTarget } from './protocol'

/** 指示落点 → 选择器（每一个都是单例：那一刻界面上只有一个匹配） */
export const TARGET_SELECTOR: Record<Exclude<StageTarget, null>, string> = {
  'rail-data': '[data-rail="data"]',
  'rail-assets': '[data-rail="assets"]',
  'drawer-file': '[data-left-drawer] [data-stage-file]',
  candidate: '[data-candidate-switch] [aria-checked="true"]',
  create: '[data-candidate-create]',
  content: '[data-inspector-panel] [contenteditable="true"]',
  // 准备卡的主按钮「打开并运行」（`PreparationCard` 的 start 那一档）
  'prep-run': '[data-prep-card] [data-prep-primary="start"]',
  // 图例位置器的两格（`LegendPositionPicker`：`data-option` 是 matplotlib 的 loc 名，不随语言变）
  'legend-0': '[data-inspector-panel] button[data-option="lower right"]',
  'legend-1': '[data-inspector-panel] button[data-option="lower center"]',
  // 方案卡上的「改这 N 项」
  'card-apply': '[data-inspector-panel] [data-suggestion-apply]',
  // 导出对话框的「开始导出」
  'export-run': '[data-export-start]',
  'tool-text': '[data-canvas-toolbar] [data-tool="text"]',
  'tool-select': '[data-canvas-toolbar] [data-tool="select"]',
  'export-button': '[data-onboarding-anchor="export"]',
  figure: '[data-canvas-stage] [data-object-id]',
  'text-field': '[data-inspector-panel] [data-text-content]',
  ylabel: '[data-canvas-stage] g[id="axes_0.ylabel"]',
  legend: '[data-canvas-stage] g[id="axes_0.legend"]',
  // 助手站演示：输入框
  'ai-input': '[data-ai-input]',
  // 两条坐标轴标题各一个圈：主圈在纵轴标题，第二个圈（FollowRing）跟着横轴标题——合成一个大框会把整张图都圈进去
  'axis-titles': '[data-canvas-stage] g[id="axes_0.ylabel"]',
}

export type Measurable = { getBoundingClientRect(): DOMRect }

export function findTarget(t: Exclude<StageTarget, null>, root: ParentNode = document): Measurable | null {
  return root.querySelector(TARGET_SELECTOR[t])
}

/** 方案卡上可点的「改这 N 项」（一项没勾时按钮仍在、只是禁用且换了文案，那时不算找到） */
export const CARD_APPLY = TARGET_SELECTOR['card-apply']
export function findApplyButton(root: ParentNode = document): HTMLButtonElement | null {
  const btn = root.querySelector<HTMLButtonElement>(CARD_APPLY)
  return btn && !btn.disabled ? btn : null
}

/** 已改好的那张卡上的「撤销」 */
export const CARD_UNDO = '[data-change-plan-card="suggestion-done"] [data-change-plan-undo]'
export function findUndoButton(root: ParentNode = document): HTMLButtonElement | null {
  return root.querySelector<HTMLButtonElement>(CARD_UNDO)
}

/**
 * 上一遍演示留下的卡上「收起 / 先不改」这一类按钮（与原来按「收起」「先不改」两句文字点到的是同一组），分两组依次点：
 * 1. 直接收起这张卡的（店里的 `dismiss`）：失败卡旁边的收起（`data-change-plan-dismiss`）、失败卡主动作就是收起时
 *    （`data-change-plan-failed-action="dismiss"`）、Agent 卡上的收起 / 先不改（`data-suggestion-dismiss`，过期时文字是「收起」，平时是「先不改」）；
 * 2. 两种确认问句里答「先不改」的（`data-change-plan-confirm-log="no"` / `data-change-plan-confirm-data="no"`）。
 */
export const LEFTOVER_DISMISS: readonly string[] = [
  '[data-change-plan-card] [data-change-plan-dismiss], [data-change-plan-card] [data-change-plan-failed-action="dismiss"], [data-change-plan-card] [data-suggestion-dismiss]',
  '[data-change-plan-card] [data-change-plan-confirm-log="no"], [data-change-plan-card] [data-change-plan-confirm-data="no"]',
]
export function leftoverDismissButtons(root: ParentNode = document): HTMLButtonElement[][] {
  return LEFTOVER_DISMISS.map((sel) => [...root.querySelectorAll<HTMLButtonElement>(sel)])
}
/** 按组依次点（每一组点之前重新找一遍：前一组点完，界面可能已经变了） */
export function dismissLeftoverCards(root: ParentNode = document): void {
  for (const sel of LEFTOVER_DISMISS) root.querySelectorAll<HTMLButtonElement>(sel).forEach((b) => b.click())
}

/** 卡上真点过之后右栏出现的「已按建议改了 N 项」那一行（改图助手的卡已落定） */
export const APPLIED = '[data-inspector-panel] [data-change-plan-card="suggestion-done"] [data-suggestion-done]'
export function isApplied(root: ParentNode = document): boolean {
  return root.querySelector(APPLIED) != null
}

/** 导出对话框 */
export const EXPORT_START = '[data-export-start]'
export const EXPORT_RESULT = '[data-export-result]'
/** 预览框上方那组切换（`data-export-preview-mode` 是此刻的档位） */
export const PREVIEW_MODE = '[data-export-preview-mode]'
/** 「版面预览」那一档（Segmented 的每一格带自己的取值 `data-value`） */
export const LAYOUT_PREVIEW = `${PREVIEW_MODE} [data-value="manuscript"]`
export function findLayoutPreviewButton(root: ParentNode = document): HTMLButtonElement | null {
  return root.querySelector<HTMLButtonElement>(LAYOUT_PREVIEW)
}
export function isLayoutPreviewOn(root: ParentNode = document): boolean {
  return root.querySelector(PREVIEW_MODE)?.getAttribute('data-export-preview-mode') === 'manuscript'
}

/** 示例方案里卡上那一条待办改的是不是坐标轴标题（按方案里改动的目标元素判，不按待办标签的文字） */
interface PlanLike {
  todos?: { group_key?: string }[]
  groups?: { key: string; changes?: { target_gid: string; auto?: string }[] }[]
}
const AXIS_TITLE_GID = /^axes_\d+\.[xy]label$/
export function editsAxisTitles(plan: PlanLike | null | undefined): boolean {
  const key = plan?.todos?.[0]?.group_key
  // 后端自动补的改动（`auto`，如腾边距）不算这一条改的是什么
  const changes = (key ? plan?.groups?.find((g) => g.key === key)?.changes : undefined)?.filter((c) => !c.auto)
  // 认不出来（没有待办 / 没有那一组）时与原来一样按「改的是坐标轴标题」圈
  if (!changes?.length) return true
  return changes.every((c) => AXIS_TITLE_GID.test(c.target_gid))
}
