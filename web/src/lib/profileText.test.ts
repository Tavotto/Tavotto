/** `profileName()`：后端不再写死「未命名」，空名由这里按界面语言给默认名。 */
import { afterEach, describe, expect, it } from 'vitest'

import { setLocale } from '@/i18n'
import { profileName } from './profileText'

afterEach(async () => {
  await setLocale('zh-CN')
})

describe('profileName', () => {
  it('用户起的名字原样返回', () => {
    expect(profileName({ display_name: '投稿用' })).toBe('投稿用')
  })

  it('空名按界面语言给默认名', async () => {
    await setLocale('zh-CN')
    expect(profileName({ display_name: '' })).toBe('未命名')
    await setLocale('en-US')
    expect(profileName({ display_name: '' })).toBe('Untitled')
  })
})
