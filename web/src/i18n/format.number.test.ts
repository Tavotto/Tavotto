/**
 * 数字读数的小数点跟界面语言走（`formatFixed` / `localizeDecimal` / `formatBytes`）：
 * zh-CN / en-US 与 `toFixed` 逐字节相同（既有读数与用例一个字节不变），德法西意葡俄用小数逗号。
 * 只测格式，不依赖二档语言的译文资源。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { applyLocale } from '@/i18n'
import { decimalSeparator, formatBytes, formatFixed, formatNumber, listJoin, localizeDecimal } from './format'

afterEach(async () => {
  vi.unstubAllGlobals()
  await applyLocale('zh-CN')
})

describe('小数点', () => {
  it('中英日韩与繁体是「.」，与 toFixed 逐字节相同', async () => {
    for (const l of ['zh-CN', 'en-US', 'zh-TW', 'ja-JP', 'ko-KR'] as const) {
      await applyLocale(l)
      expect(decimalSeparator()).toBe('.')
      expect(formatFixed(1234.25, 1)).toBe((1234.25).toFixed(1))
      expect(formatFixed(3.14159, 2)).toBe('3.14')
      expect(localizeDecimal('12.5')).toBe('12.5')
    }
  })

  it('德法西意葡俄用小数逗号；位数与舍入同 toFixed，不加千分位', async () => {
    for (const l of ['de-DE', 'fr-FR', 'es-ES', 'it-IT', 'pt-BR', 'ru-RU'] as const) {
      await applyLocale(l)
      expect(decimalSeparator()).toBe(',')
      expect(formatFixed(3.14159, 2)).toBe('3,14')
      expect(formatFixed(1234.25, 1)).toBe((1234.25).toFixed(1).replace('.', ','))
      expect(formatFixed(7, 0)).toBe('7')
      expect(localizeDecimal('-0.5')).toBe('-0,5')
      expect(localizeDecimal('89')).toBe('89')
    }
  })

  it('formatNumber 在德语界面同样是小数逗号（与 formatFixed 口径一致）', async () => {
    await applyLocale('de-DE')
    expect(formatNumber(1.5)).toBe('1,5')
  })
})

describe('formatBytes', () => {
  it('中英文界面与原写法逐字节相同', async () => {
    for (const l of ['zh-CN', 'en-US'] as const) {
      await applyLocale(l)
      expect(formatBytes(512)).toBe('512 B')
      expect(formatBytes(1024)).toBe('1 KiB')
      expect(formatBytes(1500)).toBe('1 KiB')
      expect(formatBytes(300 * 1024)).toBe('300 KiB')
      expect(formatBytes(2.5 * 1024 * 1024)).toBe('2.5 MiB')
      expect(formatBytes(10 * 1024 * 1024)).toBe('10.0 MiB')
    }
  })

  it('德语界面 MiB 的小数用逗号，单位符号不变', async () => {
    await applyLocale('de-DE')
    expect(formatBytes(2.5 * 1024 * 1024)).toBe('2,5 MiB')
    expect(formatBytes(300 * 1024)).toBe('300 KiB')
  })
})

describe('listJoin 的兜底（没有 Intl.ListFormat 时）', () => {
  const noListFormat = () =>
    vi.stubGlobal('Intl', {
      ...Intl,
      ListFormat: class {
        constructor() {
          throw new Error('no ListFormat')
        }
      },
    })

  it('中文（简繁）与日文用顿号，其余逗号加空格', async () => {
    noListFormat()
    for (const l of ['zh-CN', 'zh-TW', 'ja-JP'] as const) {
      await applyLocale(l)
      expect(listJoin(['a', 'b', 'c'])).toBe('a、b、c')
    }
    for (const l of ['en-US', 'ko-KR', 'de-DE'] as const) {
      await applyLocale(l)
      expect(listJoin(['a', 'b', 'c'])).toBe('a, b, c')
    }
  })
})
