import { ALT, combo, MOD } from '@/lib/utils'

/**
 * 快捷键的**唯一出处**（2026-10-07 设计审计 §10.1 P2）：键位显示串与「这条绑定认哪些按键」都在这里。
 *
 * 此前同一条键位在五处手写（快捷键帮助、顶栏 Tip、菜单项右侧、命令面板、右键菜单），改一处漏四处。
 * 现在：
 *   - 显示：`keyOf(id)` —— `Tip shortcut` / `MenuItem shortcut` / 命令面板 / 快捷键帮助都从这里取；
 *   - 判定：`match` 是这条绑定在 `hooks/useKeyboard` 里认的按键。`lib/keymap.test.ts` 把一整张按键表
 *     逐个派发给挂着的 `useKeyboard`，**凡是被它消费（preventDefault）的按键都必须落在某条 `match` 上**——
 *     useKeyboard 加了一条新绑定而这里没登记，用例当场红（判的是行为，不是源码里的字串）。
 *
 * 不在 keydown 层的绑定（原生剪贴板事件、文字编辑框里的组合、指针手势）只登记显示串，`native: true`。
 */

export interface KeyMatch {
  /** `KeyboardEvent.key`，小写比较 */
  key?: string
  /** `KeyboardEvent.code`（⌥ / ⇧ 会改写 key 的那几条按 code 认） */
  code?: string
  /** ⌘ / Ctrl；不写 = 必须没按 */
  mod?: boolean
  /** 不写 = 不论 */
  shift?: boolean
  /** 不写 = 不论 */
  alt?: boolean
}

export interface KeyBinding {
  /** 显示串（键帽按字拆，见 `ui/Kbd`） */
  keys: string
  /** useKeyboard 认的按键；空 = 不经 keydown（原生事件 / 别处的控件自己处理） */
  match: KeyMatch[]
  /** 原生剪贴板事件、文字框内组合等：keydown 层不消费它 */
  native?: true
}

const k = (keys: string, ...match: KeyMatch[]): KeyBinding => ({ keys, match })
const native = (keys: string): KeyBinding => ({ keys, match: [], native: true })

/**
 * 全部绑定。id 是稳定标识（命令面板 / 菜单 / 帮助都按它取），不随文案变。
 * 加一条：先在这里登记，再在 useKeyboard 里接；快捷键帮助要列它就在 `HELP_ROWS` 里引用。
 */
export const KEYMAP = {
  // 文件
  save: k(combo(MOD, 'S'), { key: 's', mod: true, shift: false, alt: false }),
  saveAs: k(combo('⇧', MOD, 'S'), { key: 's', mod: true, shift: true, alt: false }),
  timeline: k(combo('⇧', MOD, 'H'), { code: 'KeyH', mod: true, shift: true, alt: false }),
  saveNamed: k(combo(ALT, MOD, 'S'), { code: 'KeyS', mod: true, shift: false, alt: true }),
  export: k(combo(MOD, 'E'), { key: 'e', mod: true }),
  palette: k(combo(MOD, 'K'), { key: 'k', mod: true }),
  help: k('?', { key: '?' }),
  // 选择
  selectAll: k(combo(MOD, 'A'), { key: 'a', mod: true }),
  enter: k('Enter', { key: 'enter' }),
  escape: k('Esc', { key: 'escape' }),
  // 编辑
  undo: k(combo(MOD, 'Z'), { key: 'z', mod: true, shift: false }),
  redo: k(combo('⇧', MOD, 'Z'), { key: 'z', mod: true, shift: true }, { key: 'y', mod: true }),
  copy: native(combo(MOD, 'C')),
  paste: native(combo(MOD, 'V')),
  duplicate: k(combo(MOD, 'D'), { key: 'd', mod: true, alt: false }),
  // 再次变换 ⌥⌘D（ADR 0185 M4 第二批）：⌥ 会改写 key，按 code 认；有上一次变换、有选区时才消费
  transformAgain: k(combo(ALT, MOD, 'D'), { code: 'KeyD', mod: true, shift: false, alt: true }),
  delete: k('Delete', { key: 'delete' }, { key: 'backspace' }),
  // 路径文字的离线（字与线的间隙，ADR 0190）：选区全是路径文字时 ⌥⇧↑ / ⌥⇧↓ 每次 0.5 pt（Illustrator 调基线偏移同一组键）。
  // ⌥↑ / ⌥↓ 已是细微调（0.1 mm），不占；排在 nudge 前面，`bindingFor` 才认得出它
  pathTextGap: k(`${combo(ALT, '⇧', '↑')} / ${combo(ALT, '⇧', '↓')}`, { key: 'arrowup', alt: true, shift: true }, { key: 'arrowdown', alt: true, shift: true }),
  nudge: k(
    '↑ ↓ ← →',
    { key: 'arrowup' },
    { key: 'arrowdown' },
    { key: 'arrowleft' },
    { key: 'arrowright' },
  ),
  // 排列
  // 浏览器报 ⇧ 改写后的 key：美式布局 ⇧] = `}`、⇧[ = `{`（useKeyboard 两种写法都认，按 shiftKey 分上下）
  zTop: k(combo('⇧', MOD, ']'), { key: '}', mod: true, shift: true }, { key: ']', mod: true, shift: true }),
  zUp: k(combo(MOD, ']'), { key: ']', mod: true, shift: false }),
  zDown: k(combo(MOD, '['), { key: '[', mod: true, shift: false }),
  zBottom: k(combo('⇧', MOD, '['), { key: '{', mod: true, shift: true }, { key: '[', mod: true, shift: true }),
  // 视图
  zoomIn: k(combo(MOD, '+'), { key: '=', mod: true }, { key: '+', mod: true }),
  zoomOut: k(combo(MOD, '−'), { key: '-', mod: true }),
  zoomActual: k(combo(MOD, '0'), { key: '0', mod: true }),
  zoomFit: k(combo(MOD, '1'), { key: '1', mod: true }),
  // ⇧2 = 缩放到选区（Figma / Sketch 的同一个键）。按 code 认：⇧ 把 key 改成 @ / " 因布局而异
  zoomSelection: k(combo('⇧', '2'), { code: 'Digit2', shift: true, alt: false }),
  // 空格在 keydown 最前面就被认领（带不带 ⌘ 都按住平移），所以两种都登记
  pan: k('Space', { code: 'Space' }, { code: 'Space', mod: true }),
  // 工具
  toolSelect: k('V', { key: 'v' }),
  toolText: k('T', { key: 't' }),
  toolArrow: k('A', { key: 'a' }),
  toolRect: k('R', { key: 'r' }),
  toolEllipse: k('O', { key: 'o' }),
  toolLine: k('L', { key: 'l' }),
  // 自由路径（ADR 0185 M1，Illustrator 习惯）：P 钢笔；锚点编辑里 + / − 加删锚点、⇧C 转换锚点。
  // 直接选择 A 与既有的箭头工具 A 冲突，没有单键（双击路径 / Enter / 右键「编辑锚点」进入）
  toolPen: k('P', { key: 'p' }),
  // 铅笔（ADR 0185 M8）：Illustrator 的 N
  toolPencil: k('N', { key: 'n' }),
  addAnchor: k('+', { key: '+' }, { key: '=', shift: false }),
  deleteAnchor: k('−', { key: '-', shift: false }),
  convertAnchor: k(combo('⇧', 'C'), { key: 'c', shift: true }),
  // 连接 ⌘J、平均 ⌥⌘J（Illustrator 的键位）：选着两个端点 / 两条开放路径、选着几个锚点时才消费。⌥ 会改写 key，按 code 认
  joinPaths: k(combo(MOD, 'J'), { code: 'KeyJ', mod: true, shift: false, alt: false }),
  averageAnchors: k(combo(ALT, MOD, 'J'), { code: 'KeyJ', mod: true, shift: false, alt: true }),
  // 复合路径 ⌘8 / 释放 ⌥⇧⌘8（Illustrator 的键位，ADR 0185 M2）：选着两个以上能参与的对象 / 一个多子路径的路径时才消费。按 code 认
  makeCompound: k(combo(MOD, '8'), { code: 'Digit8', mod: true, shift: false, alt: false }),
  releaseCompound: k(combo(ALT, '⇧', MOD, '8'), { code: 'Digit8', mod: true, shift: true, alt: true }),
  // 成组 ⌘G / 取消成组 ⇧⌘G、剪切蒙版 ⌘7 / 释放 ⌥⌘7（Illustrator 的键位，ADR 0191）：选区够条件时才消费。按 code 认
  groupObjects: k(combo(MOD, 'G'), { code: 'KeyG', mod: true, shift: false, alt: false }),
  ungroupObjects: k(combo('⇧', MOD, 'G'), { code: 'KeyG', mod: true, shift: true, alt: false }),
  makeClipMask: k(combo(MOD, '7'), { code: 'Digit7', mod: true, shift: false, alt: false }),
  releaseClipMask: k(combo(ALT, MOD, '7'), { code: 'Digit7', mod: true, shift: false, alt: true }),
  // 文字转轮廓 ⇧⌘O（Illustrator 的键位，ADR 0189）：选着文字时才消费。按 code 认
  outlineText: k(combo('⇧', MOD, 'O'), { code: 'KeyO', mod: true, shift: true, alt: false }),
  // 形状生成器 ⇧M（Illustrator 的键位，ADR 0185 M3）：选着两个以上能参与的对象时才消费
  shapeBuilder: k(combo('⇧', 'M'), { key: 'm', shift: true, mod: false, alt: false }),
  // 外观（Illustrator 习惯）：D 默认填色描边、⇧X 互换填色和描边、/ 无填充、I 吸管。选着能上色的标注时才消费（I 一直可用）
  defaultAppearance: k('D', { key: 'd', shift: false }),
  swapFillStroke: k(combo('⇧', 'X'), { key: 'x', shift: true }),
  clearFill: k('/', { key: '/', shift: false }),
  toolEyedropper: k('I', { key: 'i', shift: false }),
  // 画布标签（焦点在标签上时；`CanvasTabs` 自己处理，不经全局 keydown）
  tabRename: native('F2'),
  tabClose: native(combo(MOD, 'W')),
  tabReorder: native(`${combo(ALT, '←')} / ${combo(ALT, '→')}`),
} satisfies Record<string, KeyBinding>

export type KeyId = keyof typeof KEYMAP

/** 一条绑定的显示串（Tip / MenuItem / 命令面板 / 帮助都用它） */
export function keyOf(id: KeyId): string {
  return KEYMAP[id].keys
}

/** 几条绑定合成一格：「⌘Z / ⇧⌘Z」 */
export function keysOf(...ids: KeyId[]): string {
  return ids.map(keyOf).join(' / ')
}

/** 这个按键事件落在哪条绑定上（给 keymap 用例与诊断用；useKeyboard 自己的分支不经它） */
export function bindingFor(e: {
  key: string
  code: string
  metaKey?: boolean
  ctrlKey?: boolean
  shiftKey?: boolean
  altKey?: boolean
}): KeyId | null {
  const mod = !!(e.metaKey || e.ctrlKey)
  for (const [id, b] of Object.entries(KEYMAP) as [KeyId, KeyBinding][]) {
    for (const m of b.match) {
      if (m.key !== undefined && e.key.toLowerCase() !== m.key) continue
      if (m.code !== undefined && e.code !== m.code) continue
      if ((m.mod ?? false) !== mod) continue
      if (m.shift !== undefined && m.shift !== !!e.shiftKey) continue
      if (m.alt !== undefined && m.alt !== !!e.altKey) continue
      return id
    }
  }
  return null
}
