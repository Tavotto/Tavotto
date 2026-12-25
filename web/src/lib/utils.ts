import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export const isMac =
  typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)

export const MOD = isMac ? '⌘' : 'Ctrl'
export const ALT = isMac ? '⌥' : 'Alt'

/**
 * 组合键的显示串：Mac 连写（`⌘Z`、`⇧⌘S`），其余平台用 + 连接（`Ctrl+Z`、`⇧+Ctrl+S`）——
 * 「CtrlZ」读不通。句子、Tip、菜单右侧的键位一律经这里，不要直接把 MOD / ALT 拼在键名前面；
 * 拆成键帽的地方（`lib/keyCaps`）认得这个 +。
 * 提示文案里**不要再手写 ⌘/⌥**：Windows 用户的键盘上没有这两个键。
 *
 * 起名叫 combo 而不是 altKey()，是为了不和事件对象的 `ev.altKey` 撞
 * ——那个名字一 grep 就混。
 */
export function combo(...keys: string[]): string {
  return keys.join(isMac ? '' : '+')
}

/** `combo(MOD, key)` 的简写，绝大多数提示用的都是它 */
export function modKey(key: string): string {
  return combo(MOD, key)
}

/** 时间戳 → HH:MM，用于「已自动保存在本机」「最近文档」这类时点提示 */
export function formatClock(ts: number): string {
  const d = new Date(ts)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
