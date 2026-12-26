/**
 * 纯文字显示的组合键（菜单右侧、Tip、按钮说明）：Mac 连写（`⌘C`），Windows / Linux 用 + 连接（`Ctrl+C`）。
 * 此前 `lib/keymap` 直接拼 `${MOD}C`，Windows 上的右键菜单与导出提示显示成「CtrlC」「CtrlE」。
 *
 * 主语：`keyOf(id)` 在某个平台上给出的那一串。平台在模块求值时读 navigator.platform，换平台要 resetModules。
 */
import { afterAll, describe, expect, it, vi } from 'vitest'

const realPlatform = Object.getOwnPropertyDescriptor(navigator, 'platform')

async function on(platform: string) {
  Object.defineProperty(navigator, 'platform', { value: platform, configurable: true })
  vi.resetModules()
  const [keymap, caps] = await Promise.all([import('@/lib/keymap'), import('@/lib/keyCaps')])
  return { ...keymap, ...caps }
}

afterAll(() => {
  if (realPlatform) Object.defineProperty(navigator, 'platform', realPlatform)
  else Reflect.deleteProperty(navigator as object, 'platform')
})

describe('键位显示串的分隔', () => {
  it.each(['Win32', 'Linux x86_64'])('%s：修饰键与后面的键之间有 +', async (platform) => {
    const { KEYMAP, keyOf } = await on(platform)
    expect(keyOf('copy')).toBe('Ctrl+C')
    expect(keyOf('paste')).toBe('Ctrl+V')
    expect(keyOf('duplicate')).toBe('Ctrl+D')
    expect(keyOf('export')).toBe('Ctrl+E')
    expect(keyOf('saveAs')).toBe('⇧+Ctrl+S')
    expect(keyOf('releaseCompound')).toBe('Alt+⇧+Ctrl+8')
    expect(keyOf('zoomIn')).toBe('Ctrl++')
    expect(keyOf('shapeBuilder')).toBe('⇧+M')
    const glued = Object.values(KEYMAP)
      .map((b) => b.keys)
      .filter((keys) => /(Ctrl|Alt|⇧)(?!\+)/.test(keys))
    expect(glued).toEqual([])
  })

  it('Mac 上仍是连写', async () => {
    const { keyOf } = await on('MacIntel')
    expect(keyOf('copy')).toBe('⌘C')
    expect(keyOf('export')).toBe('⌘E')
    expect(keyOf('saveAs')).toBe('⇧⌘S')
    expect(keyOf('releaseCompound')).toBe('⌥⇧⌘8')
    expect(keyOf('pathTextGap')).toBe('⌥⇧↑ / ⌥⇧↓')
    expect(keyOf('zoomIn')).toBe('⌘+')
  })

  it('带 + 的串拆出的键帽与连写时一样', async () => {
    const { keyOf, keyCaps } = await on('Win32')
    expect(keyCaps(keyOf('copy'))).toEqual([['Ctrl', 'C']])
    expect(keyCaps(keyOf('releaseCompound'))).toEqual([['Alt', '⇧', 'Ctrl', '8']])
    expect(keyCaps(keyOf('zoomIn'))).toEqual([['Ctrl', '+']])
    expect(keyCaps(keyOf('pathTextGap'))).toEqual([
      ['Alt', '⇧', '↑'],
      ['Alt', '⇧', '↓'],
    ])
  })
})

describe('不绕过 combo 手拼组合键', () => {
  const sources = import.meta.glob<string>(
    ['../**/*.ts', '../**/*.tsx', '../i18n/locales/**/*.json', '!../**/*.test.ts', '!../**/*.test.tsx'],
    { query: '?raw', import: 'default', eager: true },
  )
  const stripComments = (src: string) =>
    src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[\s;{}()])\/\/.*$/gm, '$1')

  it('源码与译文里没有「修饰键紧挨着字母键」的拼法', () => {
    expect(Object.keys(sources).some((p) => p.endsWith('zh-CN/workspace.json'))).toBe(true)
    const offenders = Object.entries(sources)
      .filter(([, src]) => /\$\{(MOD|ALT)\}|\{\{(mod|alt)\}\}[A-Z0-9]|['"`]⇧[A-Z0-9]/.test(stripComments(src)))
      .map(([path]) => path)
    expect(offenders).toEqual([])
  })
})
