import { cn } from '@/lib/utils'

/**
 * 可编辑框的「框」——全站只有这一份（2026-09-14 审计 S8，用户拍板「甲」）。
 *
 * 此前有两套语法并存：文字框白底 + hairline；数字框 / 下拉 / 搜索框 / 各种样张
 * 选择器是 surface-2 灰底、无边、hover 才浮出边框——同一列里「名称」白框、「线宽」
 * 灰框、「线型」又是白框。灰底对白面板只有 1.07:1，静态时分不出谁能改、谁只是只读值。
 * 现在：**有框 = 能改**；只读摘要继续无框。
 *
 * 「框」是一块比面板深一级的底（`field`，对白 1.14:1），静态无边线（2026-09-15 参考 Codex 设置页的
 * 输入框，用户拍板「普通输入框稍微换一个颜色就可以了」）；hover 底再深一档；**聚焦 / 打开才是不透明
 * accent 边**——3:1 由它承担。边线常驻透明 1px，聚焦不改盒子尺寸。同一天先试过再加一层内阴影的
 * 「凹面」，用户看过对比后取消，只留颜色；2026-12-23 随按钮材质改回一线极淡的微凹（`field-well`，用户看过前后对比后批准），
 * 力度只在 index.css 的 `--field-well`。TextInput / TextArea / NumberField / Select / SearchInput /
 * PickerTrigger 都从这里取，不各写一遍；改图助手的输入框是浮在对话流上的玻璃，另一副（AiPanel）。
 */
export const FIELD_BOX = cn(
  // 框里的值是「要读的字」：12px（正文档），标签 / caption / meta 留 11px（2026-09-14 审计分歧 1，用户拍板试 12）。
  // 圆角默认 sm（6px，28px 高输入框的精密仪器比例，避免半胶囊发泡感）；坐在胶囊（单行浮动条，祖先带 `data-capsule`）里换成全圆
  'rounded-sm in-data-capsule:rounded-full border border-border/65 bg-field field-well text-sm text-ink transition-colors duration-fast',
  'hover:border-border hover:bg-field-hover',
)
/**
 * 灰桌面（`bg-bg`）上的侧栏 / 抽屉子树里框的两个 token 改写（桌面子树唯一出处，LeftPanel 与 `DESK_DRAWER` 都从这里取）：
 * field 比桌面还浅，放在灰上就看不出是个框，所以静态底换成白面（surface）、hover 底换成 `field-hover-desk`
 * （surface 混 ink 2%，对桌面 ≥1.1:1，见 index.css）。`fieldBox` 原语不动。
 * tokenContrast.test 渲染这些组件、断言它实际挂到 DOM 根上。
 */
export const DESK_FIELD_SCOPE =
  '[--color-field:var(--color-surface)] [--color-field-hover:var(--color-field-hover-desk)]'
/** 框本身就是 `<input>` 时的聚焦态 */
export const FIELD_FOCUS = 'focus:border-accent'
/** 框是外壳、里面才是 `<input>` 时的聚焦态 */
export const FIELD_FOCUS_WITHIN = 'focus-within:border-accent'
/** 弹层触发器（Select / picker）打开时与聚焦同一副样子 */
export const FIELD_OPEN = 'data-[state=open]:border-accent'
export const FIELD_INVALID = 'border-danger hover:border-danger'
/** 禁用态与 Button / Checkbox 同一档；hover 不再变色 */
export const FIELD_DISABLED = 'cursor-not-allowed opacity-40 hover:bg-field'

/** 套在 `Button` 上、长得和同列的下拉一样的触发器（选择器等不是 `Select` 却要和下拉并排的控件用）：同一个框、同高、同内边距，铺满剩余宽度 */
export const fieldBoxTrigger = cn(FIELD_BOX, FIELD_OPEN, 'w-full rounded-sm px-2 active:bg-field data-[state=open]:bg-field')

/**
 * 框右侧一整截就是按钮（2026-12-16 用户：「不要输入框内部套按钮」）：外壳加 `FIELD_WITH_ACTION`，
 * 按钮（`Button variant="secondary"`）加 `FIELD_ACTION`——贴满框的右端、上下顶格，左侧一根与框同色的分隔线，
 * 圆角由外壳裁掉。框里不再浮着一颗小胶囊钮。多颗并排时各自带分隔线。
 */
export const FIELD_WITH_ACTION = 'flex items-stretch overflow-hidden'
export const FIELD_ACTION =
  'h-auto shrink-0 self-stretch rounded-none border-l border-border/65 px-3 focus-visible:focus-ring-inset'
