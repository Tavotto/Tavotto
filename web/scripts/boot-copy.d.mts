/** `boot-copy.mjs` 的类型声明（`tsconfig.app.json` 没开 allowJs）。改了导出记得同步这里。 */
import type { Plugin } from 'vite'

export const BOOT_COPY_PLACEHOLDER: string
export const BOOT_LOCALES: readonly string[]
export function bootCopy(): Record<string, { text: string; reload: string }>
export function bootCopyLiteral(): string
export function injectBootCopy(html: string): string
export function bootCopyPlugin(): Plugin
