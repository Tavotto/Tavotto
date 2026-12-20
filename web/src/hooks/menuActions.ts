import { recordDiagnosticEvent } from '@/diagnostics'
import { msg } from '@/i18n'
import { isCanvasCovered } from '@/store/canvasCover'
import type { MenuAction } from '@/lib/desktop'
import type { AlignMode } from '@/lib/geometry'
import { alignSelectedTo, duplicateSelection, runManualSave } from '@/store/actions'
import { alignSelectedPanelElements, type AlignBlocked } from '@/store/alignAction'
import { groupBlockedMessage, type GroupBlockReason } from '@/lib/elementGeom'
import { alignRefFor } from '@/store/arrangeStore'
import { finishFocusedRichText, runDiscreteAction, type DiscreteScope } from '@/store/gestureCoordinator'
import { useContactStore } from '@/store/contactStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useProjectStore } from '@/store/projectStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { useUpdateStore } from '@/store/updateStore'
import { deleteSelection, runUndoRedo, runZoomCommand } from './useKeyboard'

const ALIGN_PREFIX = 'menu-align-'

/**
 * 图内对齐被拒时说什么。前三条与属性页对齐工具条（`ElementInspector` 的 `AlignSection`）
 * 同一句；工具条在选得不够时把按钮置灰，菜单没法置灰，只能说出口。
 */
function reportElementAlignBlocked(
  reason: AlignBlocked,
  mode: AlignMode,
  group?: GroupBlockReason,
) {
  const ui = useUiStore.getState()
  if (reason === 'group-blocked' && group) ui.setStatus(groupBlockedMessage(group), 'info')
  else if (reason === 'syncing') ui.setStatus(msg('element.alignSyncing', undefined, 'inspector'), 'progress')
  else if (reason === 'noop') ui.setStatus(msg('element.alignNoop', undefined, 'inspector'), 'info')
  else if (reason === 'invalid') {
    ui.setStatus(msg('element.alignInvalid', undefined, 'inspector'), 'error')
  } else if (reason === 'too-few') {
    const count = mode === 'hdist' || mode === 'vdist' ? 3 : 2
    ui.setStatus(msg('quickEdit.needObjects', { count }, 'workspace'), 'error')
  }
}

/**
 * 每个菜单项的作用域（`runDiscreteAction` 的让位规则）。`Record` 逼每个 action id 都有一格：
 * 新加的菜单项不填这里编译不过，也就绕不开闸门。
 *
 * `canvas` 与 keydown 在输入框 / 对话框里 return 的那几条一一对应：挂了加速键的 ⌘D、⌘0、⌘±、
 * ⌘Z / ⇧⌘Z，以及「删除」（没挂加速键，但文本框里它的意思是删选中的字）。其余是应用级动作，
 * 焦点在哪都照做（⌘S 在输入框里也存——keydown 在那里也拦 ⌘S）。
 */
const MENU_SCOPE: Record<MenuAction, DiscreteScope> = {
  'menu-settings': 'app',
  'menu-check-updates': 'app',
  'menu-open-project': 'app',
  'menu-save': 'app',
  'menu-save-layout': 'app',
  'menu-export': 'app',
  'menu-undo': 'canvas',
  'menu-redo': 'canvas',
  'menu-duplicate': 'canvas',
  'menu-delete': 'canvas',
  'menu-align-left': 'app',
  'menu-align-hcenter': 'app',
  'menu-align-right': 'app',
  'menu-align-top': 'app',
  'menu-align-vcenter': 'app',
  'menu-align-bottom': 'app',
  'menu-align-hdist': 'app',
  'menu-align-vdist': 'app',
  'menu-zoom-in': 'canvas',
  'menu-zoom-out': 'canvas',
  'menu-zoom-actual': 'canvas',
  'menu-zoom-fit': 'canvas',
  'menu-toggle-left': 'app',
  'menu-toggle-right': 'app',
  'menu-shortcut-help': 'app',
  'menu-diagnostics': 'app',
  'menu-contact-author': 'app',
}

/** Project Picker 上也认的几条（那里的输入框也要能 ⌘Z） */
// 「报告问题…」（menu-contact-author）在主页上也要能用：以前它由壳直接开链接、不需要项目；
// 主页那一层同样挂着「联系作者」与「发送问题反馈」两个对话框（App.tsx 的 phase === 'none' 分支）。
// 设置 / 检查更新 / 诊断三条开的是设置对话框，主页那一层也挂着它（只摆不依赖项目的分区，来信 TVM-3W7D）
const PICKER_ACTIONS: ReadonlySet<MenuAction> = new Set([
  'menu-open-project',
  'menu-undo',
  'menu-redo',
  'menu-contact-author',
  'menu-settings',
  'menu-check-updates',
  'menu-diagnostics',
  'menu-shortcut-help',
])

/**
 * 系统菜单（Tauri 壳，`tavotto:menu`）→ 现有 action 的转发。**这里没有第二套行为**：
 * 每一条都落到键盘、顶栏、命令面板、属性页已经在调的那个函数上。
 *
 * 菜单加速键可能先于 webview 的 keydown 截获按键（Windows 上一定如此），keydown 顶部的
 * 「先落定方向键微调」与输入框让位这里都收不到。所以**每一条**都经 `runDiscreteAction`
 * 闸门（作用域见 `MENU_SCOPE`）：让位时不收手势、不执行（文本框里的撤销 / 删除交给原生），
 * 不让位才先收掉开着的连续编辑再执行（Codex #671）。菜单是用鼠标点的还是按键触发的分不
 * 出来，只能按同一条判据走。
 *
 * 画布动作只在项目打开着时有意义（`useKeyboard` 与这些对话框都挂在 Workspace 里）；
 * Project Picker 上只认 `PICKER_ACTIONS`。
 */
export function runMenuAction(action: MenuAction) {
  const phase = useProjectStore.getState().phase
  if (!PICKER_ACTIONS.has(action) && phase !== 'open') {
    // 点了必须有回应（来信 TVM-3W7D：主页上「设置…」点了毫无反应）：主页上说一句为什么不行；
    // 启动探测那一瞬（loading）界面还没出来，不说。两种都在本机诊断轨迹里记一笔，用户发诊断包时看得见
    recordDiagnosticEvent({ type: 'menu.ignored', operation: action, project_phase: phase })
    if (phase === 'none') useUiStore.getState().setStatus(msg('menu.needProject', undefined, 'workspace'), 'info')
    return
  }
  // 对齐是「应用级」（焦点在输入框里也照做），但它改的是画布上选中的对象：画布被「数据」临时标签盖住时不许碰看不见的文档
  if (isCanvasCovered() && action.startsWith('menu-align-')) return
  if (action === 'menu-save' || action === 'menu-save-layout') finishFocusedRichText()
  runDiscreteAction(
    MENU_SCOPE[action],
    document.activeElement,
    () => performMenuAction(action),
    () => yieldMenuAction(action),
  )
}

/** 让位时交给原生的那一份：文本框里撤销 / 重做 / 删掉选中的字；其余什么都不做 */
function yieldMenuAction(action: MenuAction) {
  if (isCanvasCovered()) return // 画布被盖住时让位只是「什么都不做」，不去碰原生撤销栈
  if (action === 'menu-undo') document.execCommand('undo')
  else if (action === 'menu-redo') document.execCommand('redo')
  else if (action === 'menu-delete') document.execCommand('delete')
}

/** 闸门放行之后的动作本身（手势已经收掉） */
function performMenuAction(action: MenuAction) {
  const ui = useUiStore.getState()

  if (action === 'menu-open-project') {
    useProjectStore.getState().showPicker()
    return
  }
  // 撤销/重做必须走带 undoRedoBlocked 守卫的入口：菜单加速键在拖动进行中也会触发，
  // 直接 undo 会把进行中的事务当场结算掉，后续位移绕过历史（数据损坏）
  if (action === 'menu-undo' || action === 'menu-redo') {
    runUndoRedo(action === 'menu-redo')
    return
  }

  if (action.startsWith(ALIGN_PREFIX)) {
    const mode = action.slice(ALIGN_PREFIX.length) as AlignMode
    // 图内编辑态选着图内元素：对齐的是这些元素（与属性页对齐工具条同一个动作、同一道
    // 几何权威闸），不是把面板在版面上挪走。判据与 Delete 的 `deleteSelection` 同一条；
    // 写的是 override，快速编辑这一屏看得见，所以排在快速编辑闸前面。
    if (ui.elementPanelId && ui.selectedGids.length) {
      const res = alignSelectedPanelElements(ui.elementPanelId, mode)
      if (!res.ok) reportElementAlignBlocked(res.reason, mode, res.group)
      return
    }
    // 菜单看不见选区：没选东西时说出口，而不是点了没反应
    const count = useSelectionStore.getState().ids.length
    if (!count) {
      ui.setStatus(msg('quickEdit.needObjects', { count: 1 }, 'workspace'), 'error')
      return
    }
    // id 后缀就是 AlignMode；参照与属性页 / 多选浮动栏同一条规则：单选对画布，多选用 arrangeStore
    alignSelectedTo(mode, alignRefFor(count))
    return
  }

  switch (action) {
    case 'menu-settings':
      ui.setSettingsOpen(true)
      break
    case 'menu-check-updates':
      // 与设置页「检查更新」按钮同一个 action；它自己挡并发
      ui.setSettingsOpen(true, 'about')
      void useUpdateStore.getState().checkDesktop({ retry: true })
      break
    case 'menu-diagnostics':
      ui.setSettingsOpen(true, 'diagnostics')
      break
    case 'menu-contact-author': {
      // 帮助 →「报告问题…」（1.0 清单 S14）：开应用内「联系作者」，与顶栏那颗胶囊同一个入口——有未读回信先看来信。
      // 引擎关了联系作者（`TAVOTTO_NO_CONTACT=1`）时退到「发送问题反馈」：项目开着去设置页「诊断」；
      // 还在主页就直接开「发送问题反馈」的确认框（少点一层）
      const contact = useContactStore.getState()
      const diag = useDiagSendStore.getState()
      if (contact.capability !== null) contact.setOpen(true, contact.unread > 0 ? 'letters' : 'write')
      else if (useProjectStore.getState().phase === 'open') ui.setSettingsOpen(true, 'diagnostics')
      else if (diag.capability !== null) diag.setOpen(true)
      break
    }
    case 'menu-save':
      void runManualSave()
      break
    case 'menu-save-layout':
      ui.setLayoutOpen(true, 'save')
      break
    case 'menu-export':
      ui.setExportOpen(true)
      break
    case 'menu-duplicate':
      // 与 ⌘D 同一个出口：图内编辑里选着图内元素 = 原地建图内副本（ADR 0207）
      duplicateSelection()
      break
    case 'menu-delete':
      deleteSelection()
      break
    case 'menu-zoom-in':
    case 'menu-zoom-out':
    case 'menu-zoom-actual':
    case 'menu-zoom-fit':
      runZoomCommand(ZOOM[action])
      break
    case 'menu-toggle-left':
      ui.toggleLeft()
      break
    case 'menu-toggle-right':
      ui.toggleRight()
      break
    case 'menu-shortcut-help':
      ui.setShortcutHelpOpen(true)
      break
  }
}

const ZOOM = {
  'menu-zoom-in': 'in',
  'menu-zoom-out': 'out',
  'menu-zoom-actual': 'actual',
  'menu-zoom-fit': 'fit',
} as const
