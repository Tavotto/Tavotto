/**
 * `pickLabel`：数据自带「中 / 英两份」名字（期刊栏位 label）时，只有简体中文界面取 `zh`，
 * 其余语言（繁体、日韩、欧洲各语）一律取 `en`——二档语言回退 en-US，不回退简体中文。
 */
import { afterEach, describe, expect, it } from 'vitest'
import { applyLocale } from '@/i18n'
import { columnName, pickLabel } from './pageColumns'

afterEach(async () => {
  await applyLocale('zh-CN')
})

const LABEL = { zh: '三栏', en: 'Three columns' }

describe('pickLabel', () => {
  it('简体中文取 zh', async () => {
    await applyLocale('zh-CN')
    expect(pickLabel(LABEL)).toBe('三栏')
  })

  it('英文与全部二档语言（含繁体）取 en', async () => {
    for (const l of ['en-US', 'zh-TW', 'ja-JP', 'ko-KR', 'de-DE', 'fr-FR', 'es-ES', 'it-IT', 'pt-BR', 'ru-RU'] as const) {
      await applyLocale(l)
      expect(pickLabel(LABEL)).toBe('Three columns')
    }
  })

  it('期刊自有栏位的显示名走同一个判据', async () => {
    const col = { id: 'col3', w: 183, label: LABEL }
    expect(columnName(col)).toBe('三栏')
    await applyLocale('de-DE')
    expect(columnName(col)).toBe('Three columns')
  })
})
