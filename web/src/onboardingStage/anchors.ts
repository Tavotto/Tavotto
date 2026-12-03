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
  // 导出对话框的「开始导出」
  'export-run': '[data-export-start]',
  'tool-text': '[data-canvas-toolbar] [data-tool="text"]',
  'tool-select': '[data-canvas-toolbar] [data-tool="select"]',
  'export-button': '[data-onboarding-anchor="export"]',
  figure: '[data-canvas-stage] [data-object-id]',
  'text-field': '[data-inspector-panel] [data-text-content]',
  ylabel: '[data-canvas-stage] g[id="axes_0.ylabel"]',
  legend: '[data-canvas-stage] g[id="axes_0.legend"]',
}

export type Measurable = { getBoundingClientRect(): DOMRect }

export function findTarget(t: Exclude<StageTarget, null>, root: ParentNode = document): Measurable | null {
  return root.querySelector(TARGET_SELECTOR[t])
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
