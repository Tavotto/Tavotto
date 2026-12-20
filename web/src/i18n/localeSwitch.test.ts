/**
 * 二档语言的切换时序：加载期间又切走，只认最后一次；某个命名空间加载失败，下次切换要能补上。
 * 单独一个文件：要求九门都还没装进实例，`resources.test.ts` 会把它们全装上。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

const frErrors = vi.hoisted(() => ({ attempts: 0 }))
vi.mock('./locales/fr-FR/errors.json', async (importOriginal) => {
  frErrors.attempts += 1
  if (frErrors.attempts === 1) throw new Error('分块加载失败')
  return await importOriginal()
})

import { NAMESPACES, currentLocale, ensureLocaleLoaded, i18n, setLocale } from './index'

afterEach(async () => {
  await setLocale('zh-CN')
})

describe('切换二档语言的时序', () => {
  it('加载期间改选一档语言：装完之后不把界面换走', async () => {
    expect(i18n.hasResourceBundle('ja-JP', 'common')).toBe(false)
    const first = setLocale('ja-JP')
    await setLocale('en-US')
    await first
    expect(currentLocale()).toBe('en-US')
    expect(document.documentElement.lang).toBe('en-US')
    // 装好的资源留着，再选就直接换
    expect(i18n.hasResourceBundle('ja-JP', 'common')).toBe(true)
  })

  it('连选两门都没装过的：停在后选的那门', async () => {
    const first = setLocale('de-DE')
    const second = setLocale('ko-KR')
    await Promise.all([first, second])
    expect(currentLocale()).toBe('ko-KR')
    expect(document.documentElement.lang).toBe('ko-KR')
  })

  it('一个命名空间加载失败：其余照装，再切一次只补缺的那块', async () => {
    await setLocale('fr-FR')
    expect(currentLocale()).toBe('fr-FR')
    expect(NAMESPACES.filter((ns) => !i18n.hasResourceBundle('fr-FR', ns))).toEqual(['errors'])
    await ensureLocaleLoaded('fr-FR')
    expect(frErrors.attempts).toBe(2)
    expect(NAMESPACES.filter((ns) => !i18n.hasResourceBundle('fr-FR', ns))).toEqual([])
  })
})
